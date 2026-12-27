"""Перевірка тестового BLE-транспорту і WorkManager на окремому AVD та PostgreSQL."""
import argparse
import base64
from dataclasses import replace
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from uuid import UUID, uuid4

sys.dont_write_bytecode = True
PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
TASK4 = ROOT / "Task4/arkpz-pzpi-24-7-borysko-kyrylo-task4"
sys.path.insert(0, str(TASK4 / "scripts"))
import run_integration as support
import httpx
from alembic import command
from alembic.config import Config
from pasture_db.repositories import FarmRepository, UserRepository
from sqlalchemy import text
from sqlalchemy.engine import URL
import uvicorn


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def ready(action):
    for _ in range(100):
        try:
            if action():
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError("Тестовий стенд не запустився.")


def run(adb, serial):
    def phone(*args):
        return subprocess.run([adb, "-s", serial, *map(str, args)], capture_output=True,
                              timeout=150, encoding="utf-8", errors="replace", check=True).stdout

    require("Offline_Task5" in phone("emu", "avd", "name").splitlines(),
            "Потрібен окремий AVD Offline_Task5. Робочий профіль не використовується.")
    require(phone("shell", "getprop", "sys.boot_completed").strip() == "1", "Дочекайтеся завантаження AVD.")
    vectors = json.loads((PROJECT / "app/src/test/resources/task4-ble-frames.json").read_text("utf-8"))
    page = json.loads(b"".join(bytes.fromhex(frame)[12:] for frame in vectors[0]["page"]))
    farm, station = UUID(page["farm_id"]), page["station_id"]
    fixture_key = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    deployment = page["items"][0]["deployment_id"]
    container = "pasture-task5-relay-" + uuid4().hex
    env = {**os.environ, "POSTGRES_PASSWORD": secrets.token_hex(24)}
    password = secrets.token_hex(20)
    email = "ble-test@example.invalid"
    db = server = thread = listener = None
    seen = []

    with tempfile.TemporaryDirectory(prefix="pasture-task5-relay-") as tmp:
        try:
            support.docker("run", "--rm", "-d", "--name", container, "--tmpfs",
                           "/var/lib/postgresql/data:rw,size=256m", "-p", "127.0.0.1::5432",
                           "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_DB=pasture_lab3_test", "postgres:16", env=env)
            port = int(support.docker("inspect", "--format",
                       '{{(index (index .NetworkSettings.Ports "5432/tcp") 0).HostPort}}', container))
            db = support.Database(URL.create("postgresql+psycopg", username="postgres", password=env["POSTGRES_PASSWORD"],
                                             host="127.0.0.1", port=port, database="pasture_lab3_test"))

            def pg_ready():
                with db.engine.connect() as connection:
                    return connection.scalar(text("SELECT 1")) == 1

            ready(pg_ready)
            cfg = Config(str(support.TASK3 / "alembic.ini"))
            with db.engine.begin() as connection:
                cfg.attributes["connection"] = connection
                command.upgrade(cfg, "head")
            identity = support.prepare_identity(db, email=email, password=password)
            with db.transaction() as session:
                FarmRepository(session).create(name="Тест C++ BLE", id=farm)
                UserRepository(session).add_membership(farm, identity.user_id, "admin")
            app = support.create_app(settings=support.WebSettings(secrets.token_hex(32), allow_insecure_http=True,
                                     photo_storage_root=Path(tmp) / "photos"), database=db,
                                     llm_settings=support.LLMSettings(provider="disabled"), ops_config=None)

            @app.middleware("http")
            async def trace_a24(request, call_next):
                response = await call_next(request)
                if "Dalvik" in request.headers.get("user-agent", "") and request.url.path.endswith("/measurements:batch"):
                    from fastapi.responses import Response
                    data = b"".join([chunk async for chunk in response.body_iterator])
                    if response.status_code == 200:
                        result = json.loads(data)
                        seen.append((result["accepted"], result["duplicates"]))
                    return Response(data, status_code=response.status_code, headers=dict(response.headers))
                return response

            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            listener.listen(64)
            api_port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False, proxy_headers=False))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            ready(lambda: server.started)
            with httpx.Client(base_url=f"http://127.0.0.1:{api_port}/api/v1/", trust_env=False, timeout=12) as client:
                auth = client.post("auth/token", data={"username": email, "password": password})
                require(auth.status_code == 200, "Тестовий вхід відхилено.")
                headers = {"Authorization": "Bearer " + auth.json()["access_token"]}
                prefix = f"farms/{farm}/"

                def create(path, payload):
                    response = client.post(prefix + path, headers=headers, json=payload)
                    require(response.status_code == 201, f"Підготовка {path}: HTTP {response.status_code}.")

                pasture = str(uuid4())
                create("pastures", {"id": pasture, "code": "BLE-P", "name": "Тестове пасовище"})
                create("stations", {"id": station, "code": "BLE-S", "name": "Тестова станція", "hardware_uid": "cpp-fixture",
                                   "public_key": base64.b64encode(fixture_key).decode("ascii")})
                support.provision_station(db, replace(identity, farm_id=farm), UUID(station))
                create(f"stations/{station}/deployments", {"id": deployment, "pasture_id": pasture,
                                                           "starts_at": "2026-12-15T08:00:00Z"})
                first = client.post(prefix + "measurements:batch", headers=headers,
                                    json={"station_id": station, "items": page["items"][:1], "recovery_mode": False})
                require(first.status_code == 200 and first.json()["accepted"] == 1, f"A24 відхилив вихідний вектор: HTTP {first.status_code}.")
            print("PostgreSQL migrated, one C++ measurement seeded through real A24.", flush=True)
            output = PROJECT / "app/build/outputs/apk"
            phone("install", "-r", output / "debug/app-debug.apk")
            phone("install", "-r", output / "androidTest/debug/app-debug-androidTest.apk")
            result = phone("shell", "am", "instrument", "-w", "-r",
                           "-e", "class", "ua.edu.nure.pasture.RelayDeviceTest",
                           "-e", "relayOrigin", f"http://10.0.2.2:{api_port}",
                           "-e", "relayEmail", email, "-e", "relayPassword", password,
                           "ua.edu.nure.pasture.debug.test/androidx.test.runner.AndroidJUnitRunner")
            print(result.replace(password, "[hidden]"), flush=True)
            require("OK (3 tests)" in result and "FAILURES" not in result, "Android-тести не завершилися.")
            require(seen == [(1, 1)], f"A24: очікували один accepted та один duplicate, отримали {seen}.")
            with db.engine.connect() as connection:
                count = connection.scalar(text("SELECT count(*) FROM measurements WHERE farm_id=:farm"), {"farm": farm})
                require(count == 2, "Після Android relay у PostgreSQL має бути рівно два виміри.")
            print("Android WorkManager → A24 accepted=1 duplicate=1; PostgreSQL count=2.", flush=True)
        finally:
            if server is not None:
                server.should_exit = True
            if thread is not None:
                thread.join(5)
            if listener is not None:
                listener.close()
            if db is not None:
                db.close()
            try:
                support.docker("rm", "-f", container)
            except RuntimeError:
                pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True)
    parser.add_argument("--serial", default="emulator-5580")
    args = parser.parse_args()
    try:
        run(args.adb, args.serial)
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Помилка ADB (код {error.returncode}).") from None

