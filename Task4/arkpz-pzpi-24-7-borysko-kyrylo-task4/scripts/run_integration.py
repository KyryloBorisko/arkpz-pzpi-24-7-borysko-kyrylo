"""Відтворювана локальна інтеграція Task4 → HTTPS FastAPI Task3 → тимчасова PostgreSQL.

Використовує Python .venv Task3. Не читає .env, не використовує робочі БД/контейнери,
не викликає LLM, не публікує сервер. --hold лишає стенд до Enter для ручного огляду.
"""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

sys.dont_write_bytecode = True
PROJECT = Path(__file__).resolve().parents[1]
REPOSITORY = PROJECT.parents[1]
TASK3 = REPOSITORY / "Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3"
sys.path[:0] = [str(TASK3 / "src"), str(REPOSITORY / "Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src")]

from local_client import core, post, send
from alembic import command
from alembic.config import Config
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import httpx
from sqlalchemy import func, inspect, select
from sqlalchemy.engine import URL
import uvicorn
from pasture_db.database import Database
from pasture_db.demo import prepare_identity, provision_station
from pasture_db.models import Measurement
from pasture_db.web_config import WebSettings
from pasture_lab3.app import create_app
from pasture_lab3.llm.config import LLMSettings


def docker(*arguments, **kwargs):
    result = subprocess.run(["docker", *arguments], capture_output=True, timeout=60, shell=False, **kwargs)
    if result.returncode:
        raise RuntimeError("Docker operation failed; start Docker Desktop and check postgres:16 image.")
    return result.stdout.decode("utf-8").strip()


def tls_files(directory):
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Pasture Task4 isolated test CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
          .not_valid_after(now + timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
          .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)
          .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
              data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
              encipher_only=False, decipher_only=False), True)
          .sign(ca_key, hashes.SHA256()))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(ca_name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
                   .not_valid_after(now + timedelta(days=1)).add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)
                   .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                       data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                       encipher_only=False, decipher_only=False), True)
                   .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False).sign(ca_key, hashes.SHA256()))
    ca_file, cert_file, key_file = (directory / n for n in ("ca.pem", "server.pem", "server.key"))
    ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    key_file.chmod(0o600)
    return ca_file, cert_file, key_file


def run(hold=False):
    container, database, server, server_thread, listener = None, None, None, None, None
    checks = 0
    def check(condition, name):
        nonlocal checks
        if not condition: raise AssertionError(name)
        checks += 1; print(f"PASS {checks}: {name}", flush=True)
    # До створення стенда перевіряємо executable. Дані тільки в новому власному каталозі .local.
    run_id = uuid4().hex
    root = ".local/integration-" + run_id + "/queue"
    (PROJECT / root).mkdir(parents=True)
    core(root, "status")
    with tempfile.TemporaryDirectory(prefix="pasture-task4-") as temporary:
        directory = Path(temporary)
        try:
            environment = os.environ.copy(); environment["POSTGRES_PASSWORD"] = secrets.token_urlsafe(32)
            container = docker("run", "--rm", "-d", "--name", "pasture-task4-test-" + run_id,
                "--tmpfs", "/var/lib/postgresql/data:rw,size=256m", "-p", "127.0.0.1::5432",
                "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_DB=pasture_lab3_test", "postgres:16", env=environment)
            if not re.fullmatch(r"[0-9a-f]{64}", container): raise RuntimeError("Unexpected owned container ID")
            port = int(docker("inspect", "--format", '{{(index (index .NetworkSettings.Ports "5432/tcp") 0).HostPort}}', container))
            url = URL.create("postgresql+psycopg", username="postgres", password=environment.pop("POSTGRES_PASSWORD"),
                             host="127.0.0.1", port=port, database="pasture_lab3_test")
            database = Database(url)
            for attempt in range(60):
                try:
                    with database.engine.connect() as connection:
                        if inspect(connection).get_table_names(): raise AssertionError("Temporary DB must be empty")
                    break
                except AssertionError: raise
                except Exception:
                    if attempt == 59: raise RuntimeError("Temporary PostgreSQL not ready") from None
                    time.sleep(0.25)
            config = Config(str(TASK3 / "alembic.ini"))
            with database.engine.begin() as connection:
                config.attributes["connection"] = connection; command.upgrade(config, "head")
            check(True, "Fresh isolated PostgreSQL migrated; permanent databases unused")
            password = getpass.getpass("Пароль НОВОГО тимчасового iot-admin@example.invalid (12+ символів): ") if hold else secrets.token_urlsafe(24)
            if len(password) < 12: raise ValueError("Temporary account password too short")
            identity = prepare_identity(database, email="iot-admin@example.invalid", password=password)
            ca, certificate, key = tls_files(directory)
            app = create_app(settings=WebSettings(secrets.token_urlsafe(48), photo_storage_root=directory / "photos"),
                             database=database, llm_settings=LLMSettings(provider="disabled"), ops_config=None)
            listener = socket.socket(); listener.bind(("127.0.0.1", 0)); listener.listen(128)
            https_port = listener.getsockname()[1]; base = f"https://localhost:{https_port}"
            server = uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False,
                ssl_certfile=str(certificate), ssl_keyfile=str(key), proxy_headers=False))
            server_thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True); server_thread.start()
            for _ in range(100):
                if server.started: break
                time.sleep(0.1)
            if not server.started: raise RuntimeError("Local HTTPS server not ready")
            context = ssl.create_default_context(cafile=str(ca))
            with httpx.Client(base_url=base, verify=context, trust_env=False, timeout=10, follow_redirects=False) as client:
                def request(method, path, expected=200, **kwargs):
                    response = client.request(method, "/api/v1/" + path, **kwargs)
                    if response.status_code != expected: raise AssertionError(f"Setup HTTP {method} {path.split('/')[0]} status {response.status_code}")
                    return response.json()
                login = request("POST", "auth/token", data={"username": identity.email, "password": password})
                headers = {"Authorization": "Bearer " + login["access_token"]}
                farm_path = "farms/" + str(identity.farm_id) + "/"
                pasture, water, station, deployment = (uuid4() for _ in range(4))
                request("POST", farm_path + "pastures", 201, headers=headers,
                        json={"id": str(pasture), "code": "IOT-P", "name": "Пасовище IoT", "area_m2": "25000.00"})
                request("POST", farm_path + "water-points", 201, headers=headers,
                        json={"id": str(water), "pasture_id": str(pasture), "code": "IOT-W", "name": "Поїлка IoT", "latitude": "49.000000", "longitude": "36.000000"})
                private = ed25519.Ed25519PrivateKey.generate()
                request("POST", farm_path + "stations", 201, headers=headers, json={"id": str(station), "code": "IOT-S",
                    "hardware_uid": "task4-" + run_id, "name": "ESP32 інтеграційна станція",
                    "public_key": base64.b64encode(private.public_key().public_bytes_raw()).decode("ascii")})
                token = provision_station(database, identity, station)
                request("POST", farm_path + f"stations/{station}/deployments", 201, headers=headers,
                    json={"id": str(deployment), "pasture_id": str(pasture), "water_point_id": str(water),
                          "starts_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()})
                device = {"farm_id": str(identity.farm_id), "station_id": str(station), "deployment_id": str(deployment),
                          "seed": private.private_bytes_raw().hex()}
                last_sample_time = 0
                def sample(values):
                    nonlocal last_sample_time
                    while int(time.time()) <= last_sample_time: time.sleep(0.01)
                    last_sample_time = int(time.time())
                    return core(root, "sample", device, boot_id=str(uuid4()), ids=[str(uuid4()) for _ in range(3)],
                                values=values, utc=last_sample_time)
                def snapshot(): return {p.name: p.read_bytes() for p in (PROJECT / root).glob("r*.json")}
                sample([18.125, 43.25, 76.5]); batch = core(root, "prepare", device)["batch"]; original = snapshot()
                check(len(batch["items"]) == 3 and all(r["time_quality"] == "synced" for r in batch["items"]), "C++ forms signed UTC batch and persists three records")
                status, response = post(base, batch, token, ca)
                check(status == 200 and response["accepted"] == 3 and snapshot() == original,
                      "HTTPS accepted=3; lost receipt simulation keeps original local records")
                with database.transaction() as session:
                    count = session.scalar(select(func.count()).select_from(Measurement).where(Measurement.farm_id == identity.farm_id))
                check(count == 3, "Accepted measurements committed in PostgreSQL")
                # Імітуємо зникле/непридатне підтвердження після commit сервера.
                invalid = dict(response, items=response["items"][:2])
                rejected = core(root, "confirm", device, sent=batch, status=200, response=invalid)
                check(not rejected["valid"] and snapshot() == original, "Incomplete receipt does not delete any record")
                status, result = send(root, device, base, token, ca)
                check(status == 200 and result["duplicates"] == 3 and result["removed"] == 3 and result["queued"] == 0,
                      "Reconnection/replay: duplicates=3, C++ acknowledgement drains queue")
                sample([19.5, 44, 77.125]); original = snapshot()
                with socket.socket() as unavailable:
                    unavailable.bind(("127.0.0.1", 0)); unavailable_port = unavailable.getsockname()[1]
                    status, result = send(root, device, f"https://localhost:{unavailable_port}", token, ca)
                check(status == -1 and result["queued"] == 3 and snapshot() == original,
                      "Unavailable network endpoint retains byte-identical records")
                status, result = send(root, device, base, "wrong-synthetic-token-only", ca)
                check(status == 401 and not result["valid"] and snapshot() == original, "Server authentication refusal preserves buffer")
                status, result = send(root, device, f"https://127.0.0.1:{https_port}", token, ca)
                check(status == -2 and snapshot() == original, "TLS hostname mismatch rejected without insecure fallback")
                wrong_directory = directory / "wrong-ca"; wrong_directory.mkdir()
                wrong_ca, _, _ = tls_files(wrong_directory)
                status, result = send(root, device, base, token, wrong_ca)
                check(status == -2 and snapshot() == original, "Untrusted TLS CA rejected; buffer retained")
                status, result = send(root, device, base, token, ca)
                check(status == 200 and result["accepted"] == 3 and result["queued"] == 0,
                      "Connection restored: valid HTTPS acknowledgement removes three records")
                history = request("GET", farm_path + "measurements", headers=headers, params={"station_id": str(station),
                    "from": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(), "to": datetime.now(timezone.utc).isoformat()})
                with database.transaction() as session:
                    stored = session.scalars(select(Measurement).where(Measurement.farm_id == identity.farm_id)).all()
                    count = len(stored)
                    values = {str(row.value) for row in stored}
                check(count == 6 and len(history["items"]) == 6 and "77.125" in values,
                      "PostgreSQL and history contain exactly six measurements, no replay duplicates")
                page = client.get("/login"); csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
                web_login = client.post("/login", data={"email": identity.email, "password": password, "csrf_token": csrf}, headers={"Origin": base})
                overview = client.get("/", params={"farm_id": str(identity.farm_id)})
                details = client.get(f"/stations/{station}", params={"farm_id": str(identity.farm_id)})
                check(web_login.status_code == 303 and overview.status_code == 200 and details.status_code == 200 and
                      "ESP32 інтеграційна станція" in overview.text and "19,50 °C" in overview.text and "77,13 %" in overview.text,
                      "Authenticated Pasture Monitor HTML overview and station page show received values")
                if hold:
                    print(f"Тимчасовий стенд: {base}/ ; користувач iot-admin@example.invalid; пароль введений вами.")
                    print(f"Лише локальний тестовий CA: {ca}. Браузер потребує явного довірення цьому тимчасовому сертифікату.")
                    input("Enter — завершити лише цей тимчасовий сервер і контейнер: ")
            print(f"SUCCESS: {checks} integration checks; C++ host mode, not virtual ESP32 networking.", flush=True)
        finally:
            if server:
                server.should_exit = True
                if server_thread: server_thread.join(timeout=10)
            if listener: listener.close()
            if database: database.close()
            if container and re.fullmatch(r"[0-9a-f]{64}", container): docker("rm", "-f", container)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument("--hold", action="store_true")
    arguments = parser.parse_args()
    try:
        run(arguments.hold)
    except AssertionError as error:
        print("FAILED:", error, file=sys.stderr); raise SystemExit(1)
    except Exception as error:
        # Не друкуємо SQL parameters, URL credentials, приватні seed чи request bodies.
        codes, cause = [], error
        while cause:
            if isinstance(cause, ssl.SSLCertVerificationError): codes.append(str(cause.verify_code))
            cause = cause.__cause__
        print("FAILED:", type(error).__name__, "TLS verification codes=" + ','.join(codes),
              "(sensitive details suppressed)", file=sys.stderr); raise SystemExit(1)
