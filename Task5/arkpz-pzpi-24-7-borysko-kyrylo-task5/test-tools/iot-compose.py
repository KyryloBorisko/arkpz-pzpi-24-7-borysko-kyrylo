"""Зразок A23 через вже зібране C++ ядро Task4 та HTTPS локального Compose."""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
TASK4 = ROOT.parents[1] / "Task4/arkpz-pzpi-24-7-borysko-kyrylo-task4"
sys.dont_write_bytecode = True
sys.path.insert(0, str(TASK4 / "scripts"))
from local_client import post


def main(project, port):
    if not re.fullmatch(r"pasture-lab5(?:-[a-z0-9]+)*", project):
        raise ValueError("Потрібен локальний проєкт Task5.")
    executable = TASK4 / ".pio/build/integration" / ("program.exe" if os.name == "nt" else "program")
    if not executable.is_file():
        raise SystemExit("Спочатку зберіть штатний C++ env integration за README Task4.")
    profile = ROOT / "deploy/.local" / project
    password = (profile / "secrets/demo_admin").read_text("ascii").strip()
    ca = profile / "local-ca.pem"
    origin = f"https://127.0.0.1:{port}"
    context = ssl.create_default_context(cafile=str(ca))
    run_id = uuid4().hex
    queue = ".local/" + project + "/iot-" + run_id
    (ROOT / "deploy" / queue).mkdir()
    station, deployment = (str(uuid4()) for _ in range(2))
    key = Ed25519PrivateKey.generate()

    with httpx.Client(base_url=origin + "/api/v1/", verify=context, trust_env=False, timeout=10) as client:
        bearer = client.post("auth/token", data={"username": "admin@example.invalid",
                                               "password": password}).raise_for_status().json()["access_token"]
        headers = {"Authorization": "Bearer " + bearer}
        farm = client.get("farms", headers=headers).raise_for_status().json()["items"][0]["id"]
        prefix = f"farms/{farm}/"
        water = client.get(prefix + "water-points", headers=headers).raise_for_status().json()["items"][0]
        device = client.post(prefix + "stations", headers=headers, json={
            "id": station, "hardware_uid": "lab5-compose-" + run_id, "code": "IOT-" + run_id[:8],
            "name": "Локальна IoT-демонстрація", "public_key": base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii"),
        }).raise_for_status().json()
        admin = prefix + f"admin/stations/{station}/"
        credential = client.post(admin + "token", headers=headers,
                                 json={"expected_version": device["version"]}).raise_for_status().json()
        client.put(admin + "state", headers=headers, json={"expected_version": credential["version"],
                                                           "is_active": True}).raise_for_status()
        client.post(prefix + f"stations/{station}/deployments", headers=headers, json={
            "id": deployment, "pasture_id": water["pasture_id"], "water_point_id": water["id"],
            "starts_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        }).raise_for_status()
        identity = {"farm_id": farm, "station_id": station, "deployment_id": deployment,
                    "seed": key.private_bytes_raw().hex()}

        def core(action, **values):
            request = {"root": queue, "action": action, **identity, **values}
            result = subprocess.run([str(executable)], input=json.dumps(request).encode("ascii"),
                                    cwd=ROOT / "deploy", capture_output=True, timeout=30, check=False)
            if result.returncode:
                raise RuntimeError("Локальне C++ ядро відхилило дію.")
            return json.loads(result.stdout)

        identifiers = [str(uuid4()) for _ in range(3)]
        core("sample", boot_id=str(uuid4()), ids=identifiers, values=[18.125, 43.25, 76.5],
             utc=int(datetime.now(timezone.utc).timestamp()))
        batch = core("prepare")["batch"]
        status, reply = post(origin, batch, credential["token"], ca)
        if status != 200 or not reply or reply["accepted"] != 3:
            raise RuntimeError(f"A23 не прийняв три виміри. HTTP: {status}")
        replay_status, replay = post(origin, batch, credential["token"], ca)
        if replay_status != 200 or not replay or replay["duplicates"] != 3:
            raise RuntimeError("Повтор A23 не підтвердив три дублікати.")
        summary = core("confirm", sent=batch, status=replay_status, response=replay)
        if not summary["valid"] or summary["removed"] != 3 or summary["queued"]:
            raise RuntimeError("Ядро не підтвердило три UUID.")
        history = client.get(prefix + f"stations/{station}/latest-measurements",
                             headers=headers).raise_for_status().json()["items"]
        if {item["id"] for item in history} != set(identifiers):
            raise RuntimeError("Історія не містить трьох надісланих UUID.")
    print(f"A23 HTTPS accepted=3, duplicates=3, latest=3. Станція {station}")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--project", default="pasture-lab5")
    args.add_argument("--https-port", default=8445, type=int)
    options = args.parse_args()
    main(options.project, options.https_port)

