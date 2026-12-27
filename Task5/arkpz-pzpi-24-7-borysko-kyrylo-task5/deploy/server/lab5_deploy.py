"""Локальний контейнерний запуск із прив’язкою до окремого сервісу PostgreSQL."""
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid5, NAMESPACE_URL
import io
import os
import sys

DATABASE = "postgresql+psycopg://pasture_app:{password}@db:5432/pasture_lab3"
ALEMBIC = "/opt/source/Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/alembic.ini"
UID = 10001
OPERATOR = "operator@example.invalid"


def secret(name):
    value = Path("/run/secrets", name).read_text(encoding="ascii").strip()
    if len(value) < 24 or any(c not in "0123456789abcdef" for c in value):
        raise RuntimeError("Некоректний файл секрету Task5.")
    return value


def configure():
    os.environ["DATABASE_URL"] = DATABASE.format(password=secret("db_password"))
    os.environ["MIGRATION_DATABASE_URL"] = os.environ["DATABASE_URL"]
    os.environ["API_SECRET_KEY"] = secret("api_key")


def prepare_tls(root):
    if all((root / name).is_file() for name in ("ca.pem", "server.pem", "server.key")):
        return
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    root.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    ca = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Pasture Monitor Task5 local CA")])
    server_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])

    def common(subject, public_key):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name).public_key(public_key)
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=365)))

    authority = (common(ca_name, ca.public_key()).add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
                 .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca.public_key()), False)
                 .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                                encipher_only=False, decipher_only=False), True).sign(ca, hashes.SHA256()))
    leaf = (common(server_name, key.public_key()).add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ip_address("127.0.0.1")),
                                                       x509.IPAddress(ip_address("10.0.2.2"))]), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()), False)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                           data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
                           encipher_only=False, decipher_only=False), True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False).sign(ca, hashes.SHA256()))
    for name, data, mode in (
        ("ca.pem", authority.public_bytes(serialization.Encoding.PEM), 0o644),
        ("server.pem", leaf.public_bytes(serialization.Encoding.PEM), 0o644),
        ("server.key", key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()), 0o600),
    ):
        path = root / name
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_bytes(data)
        temporary.chmod(mode)
        temporary.replace(path)


def unprivileged():
    os.setgroups([])
    os.setgid(UID)
    os.setuid(UID)
    os.umask(0o077)


def migrate():
    from alembic import command
    from alembic.config import Config
    for variable in ("PHOTO_STORAGE_ROOT", "OPS_ROOT"):
        location = Path(os.environ[variable])
        location.mkdir(parents=True, exist_ok=True)
        os.chown(location, UID, UID)
        location.chmod(0o700)
    prepare_tls(Path("/srv/tls"))
    command.upgrade(Config(ALEMBIC), "head")


def demo(passwords):
    from sqlalchemy import select
    from PIL import Image, ImageDraw
    from pasture_db.database import Database
    from pasture_db.field_services import FieldService
    from pasture_db.field_schemas import PhotoCreate
    from pasture_db.models import User
    from pasture_db.photo_storage import LocalPhotoStore
    from pasture_db.services import IdentityService
    from pasture_db.web_config import WebSettings
    from pasture_lab3.config import configured_url
    from pasture_lab3.demo_seed import EMAILS, FARM_ID, demo_id, run_seed
    from pasture_lab3.services import bootstrap_operator, require_operator

    settings = WebSettings.from_env()
    with Database(configured_url()) as db:
        with db.transaction() as session:
            user = session.scalar(select(User).where(User.email == OPERATOR))
            if user is None:
                bootstrap_operator(session, email=OPERATOR, display_name="Оператор Task5", password=passwords["operator"])
            else:
                require_operator(session, user.id)
        result = run_seed(db, settings, OPERATOR, {key: passwords[key] for key in EMAILS},
                          private_root=Path(os.environ["OPS_ROOT"]) / "demo")
        # Окремий явно синтетичний файл для перевірки приватної видачі фото.
        picture = Image.new("RGB", (480, 270), "#eaf4ed")
        draw = ImageDraw.Draw(picture)
        draw.rectangle((40, 45, 440, 230), fill="#185f51")
        draw.rectangle((60, 112, 420, 208), fill="#9dd7df")
        draw.text((75, 70), "Pasture Monitor - DEMO", fill="white")
        encoded = io.BytesIO()
        picture.save(encoded, format="PNG")
        body = encoded.getvalue()
        import hashlib
        current_id = uuid5(NAMESPACE_URL, "pasture-lab5:demo-photo")
        with db.transaction() as session:
            author = session.scalar(select(User.id).where(User.email == EMAILS["worker"]))
            access = IdentityService(session, settings).membership(FARM_ID, author, write=True)
            fields = FieldService(session, access, settings=settings, storage=LocalPhotoStore(settings.photo_storage_root))
            fields.create_photo(demo_id("inspection-0"), PhotoCreate(id=current_id, mime_type="image/png",
                                size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest()))
            fields.upload(current_id, body, "image/png")
        print(f"Господарство {result['farm']}. Облікові записи: {OPERATOR}, {EMAILS['admin']}, {EMAILS['worker']}.")


def app():
    from fastapi.responses import Response
    from sqlalchemy import text
    from pasture_lab3.app import create_app
    from lab5_web import install
    application = create_app()
    install(application)

    @application.get("/_ready", include_in_schema=False)
    def ready():
        with application.state.database.sessions() as session:
            session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        return Response("ok\n", media_type="text/plain")

    return application


def main():
    mode = sys.argv[1]
    if mode == "health":
        with urlopen("http://127.0.0.1:8000/_ready", timeout=2) as response:
            if response.status != 200:
                raise SystemExit(1)
        return
    configure()
    if mode == "migrate":
        migrate()
    elif mode == "demo":
        passwords = {key: secret("demo_" + key) for key in ("admin", "worker", "operator")}
        unprivileged()
        demo(passwords)
    elif mode == "serve":
        unprivileged()
        import uvicorn
        uvicorn.run("lab5_deploy:app", factory=True, host="127.0.0.1", port=8000,
                    access_log=False, proxy_headers=True, forwarded_allow_ips="127.0.0.1")
    else:
        raise SystemExit("Невідома команда Task5.")


if __name__ == "__main__":
    main()

