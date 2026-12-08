"""Окремий Uvicorn-процес + TLS + PostgreSQL, не лише ASGI TestClient."""
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_address
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
import httpx
import pytest
from sqlalchemy import delete

from pasture_db.database import Database
from pasture_db.demo import prepare_identity, run_scenario
from pasture_db.field_demo import run_field_scenario
from pasture_db.sync_demo import run_sync_scenario
from sync_http_checks import assert_sync_http_races,assert_independent_commits
from pasture_db.models import Base, Farm, User

pytestmark = pytest.mark.postgres


def test_real_https_scenario(pg_engine, tmp_path):
    ca_key = ec.generate_private_key(ec.SECP256R1())
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Тимчасовий тестовий CA")])
    now = datetime.now(timezone.utc)
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256()))
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(ca_name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
        .not_valid_after(now+timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ip_address("127.0.0.1"))]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256()))
    cert_file, key_file, ca_file = tmp_path/"certificate.pem", tmp_path/"private.pem", tmp_path/"ca.pem"
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        port = available.getsockname()[1]
    env = {**os.environ, "DATABASE_URL": pg_engine.url.render_as_string(hide_password=False),
           "API_SECRET_KEY": secrets.token_urlsafe(48), "ALLOW_INSECURE_HTTP": "0", "PYTHONUTF8": "1",
           "PHOTO_STORAGE_ROOT": str(tmp_path/"private-photos")}
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "pasture_db.app:create_app", "--factory",
        "--host", "127.0.0.1", "--port", str(port), "--no-proxy-headers", "--ssl-certfile", str(cert_file),
        "--ssl-keyfile", str(key_file)], cwd=Path(__file__).resolve().parents[1], env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    identity = None
    try:
        base = f"https://127.0.0.1:{port}"
        with httpx.Client(verify=ssl.create_default_context(cafile=str(ca_file)), timeout=1) as client:
            for _ in range(100):
                if process.poll() is not None:
                    pytest.fail("Uvicorn завершився до готовності HTTPS.")
                try:
                    if client.get(base+"/openapi.json").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("HTTPS-сервер не готовий.")
        with Database(pg_engine.url) as database:
            identity = prepare_identity(database)
            result = run_scenario(base, database, identity=identity, ca_file=str(ca_file))
            assert result["accepted"] == result["replay_duplicates"] == len(result["history"]) == 3
            assert result["openapi"] == 200
            field = run_field_scenario(base, database, identity=identity, registry=result, ca_file=str(ca_file))
            assert field["photo_state"] == "ready" and field["download_matches"]
            assert field["photo_replay_version"] == 2 and field["issue_status"] == "resolved"
            assert field["event_kinds"] == ["created", "status_changed", "commented"]
            sync=run_sync_scenario(base,database,identity=identity,registry=result,ca_file=str(ca_file))
            assert sync["accepted_operations"]==sync["replayed_operations"]==4
            assert sync["objects_completed_revision"]==sync["telemetry_completed_revision"] and sync["telemetry_rows"]==3
            assert_independent_commits(database,identity,result["pasture_id"])
            # Дві справжні HTTP-транзакції: повтор upload і DELETE серіалізуються
            # блокуванням farms та не можуть відновити tombstone.
            with httpx.Client(verify=ssl.create_default_context(cafile=str(ca_file)),timeout=15) as client:
                token=client.post(base+"/api/v1/auth/token",data={"username":identity.email,"password":identity.password}).json()["access_token"]
                headers={"Authorization":"Bearer "+token}
                assert_sync_http_races(client,base,headers,identity.farm_id,result["pasture_id"])
                photo_url=base+f'/api/v1/farms/{identity.farm_id}/photos/{field["photo_id"]}'
                body=client.get(photo_url+"/content",headers=headers).content
                with ThreadPoolExecutor(max_workers=2) as pool:
                    uploaded=pool.submit(client.put,photo_url+"/content",content=body,headers={**headers,"Content-Type":"image/png"})
                    deleted=pool.submit(client.delete,photo_url,headers={**headers,"If-Match":'"2"'})
                    assert uploaded.result().status_code in {200,409}
                    assert deleted.result().status_code==204
                assert client.get(photo_url+"/content",headers=headers).status_code==404
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        if identity is not None:
            # Прибираються лише власні записи ізольованого тестового господарства.
            with pg_engine.begin() as connection:
                for table in reversed(Base.metadata.sorted_tables):
                    if "farm_id" in table.c:
                        connection.execute(delete(table).where(table.c.farm_id == identity.farm_id))
                connection.execute(delete(Farm).where(Farm.id == identity.farm_id))
                connection.execute(delete(User).where(User.id == identity.user_id))
