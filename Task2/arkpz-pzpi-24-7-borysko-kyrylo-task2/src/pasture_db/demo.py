"""Локальне B0 та приклад HTTP-сценарію, не публічне адміністрування."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4
import argparse
import base64
import getpass
import json
import os
import secrets
import ssl
from urllib.parse import urlparse

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .database import Database
from .models import Station
from .repositories import FarmRepository, UserRepository, lock_farm, record_change, RecordNotFound
from .http_repositories import IdentityRepository
from .security import hash_password, new_station_token, station_token_digest
from .telemetry import canonical_measurement


@dataclass(repr=False)
class DemoIdentity:
    farm_id: UUID
    user_id: UUID
    email: str
    password: str = field(repr=False)


def prepare_identity(database, *, email=None, password=None):
    """Тільки довірений локальний оператор/тест із прямим доступом до БД."""
    email = email or "demo-"+uuid4().hex+"@example.invalid"
    password = password or secrets.token_urlsafe(24)
    if not email.endswith(".invalid"):
        raise ValueError("Для B0 використовуйте синтетичну адресу .invalid.")
    encoded = hash_password(password)
    with database.transaction() as session:
        farm = FarmRepository(session).create(name="Навчальне господарство "+uuid4().hex[:8])
        user = UserRepository(session).create(email=email, display_name="Демонстраційний адміністратор", password_hash=encoded)
        UserRepository(session).add_membership(farm.id, user.id, "admin")
        return DemoIdentity(farm.id, user.id, email, password)


def provision_station(database, identity, station_id):
    token = new_station_token()
    with database.transaction() as session:
        farm = lock_farm(session, identity.farm_id)
        member = IdentityRepository(session).membership(identity.farm_id, identity.user_id)
        if member is None or member.role != "admin" or IdentityRepository(session).active_user(identity.user_id) is None:
            raise PermissionError("Для локального provision потрібен чинний admin.")
        station = session.get(Station, station_id)
        if station is None or station.farm_id != identity.farm_id:
            raise RecordNotFound("Станцію не знайдено.")
        if station.is_active or station.token_digest is not None or station.deactivated_at is not None or station.key_revoked_at is not None or station.archived_at is not None:
            raise ValueError("B0 не перевидає облікові дані вже налаштованої станції.")
        station.token_digest, station.is_active = station_token_digest(token), True
        station.version += 1
        station.updated_at = datetime.now(timezone.utc)
        session.flush()
        record_change(session, farm, "station", station, identity.user_id)
    return token  # Повертається лише оператору/симулятору, не пишеться до Git або логів.


def run_scenario(base_url, database, *, identity=None, ca_file=None):
    """Реальний мережевий сценарій; секрети зберігаються лише в пам'яті."""
    import httpx
    url = urlparse(base_url)
    if url.hostname not in {"127.0.0.1", "localhost", "::1"} or url.scheme not in {"http", "https"} or url.username or url.password:
        raise ValueError("Демонстрація дозволена лише на локальному навчальному сервері.")
    identity = identity or prepare_identity(database)
    private = Ed25519PrivateKey.generate()
    verify = ssl.create_default_context(cafile=ca_file) if ca_file else True
    with httpx.Client(base_url=base_url.rstrip("/")+"/api/v1/", verify=verify, timeout=20) as client:
        def request(method, path, *, expected=200, **kwargs):
            response = client.request(method, path, **kwargs)
            if response.status_code != expected:
                raise RuntimeError(f"HTTP-сценарій: {method} {path} повернув {response.status_code} замість {expected}.")
            return response.json()
        auth = request("POST", "auth/token", data={"username": identity.email, "password": identity.password})
        headers = {"Authorization": "Bearer "+auth["access_token"]}
        farms = request("GET", "farms", headers=headers)
        assert str(identity.farm_id) in {r["id"] for r in farms["items"]}
        prefix = "farms/"+str(identity.farm_id)+"/"
        p, w, station, deployment = (uuid4() for _ in range(4))
        request("POST", prefix+"pastures", headers=headers, expected=201,
            json={"id": str(p), "code": "P-01", "name": "Північне поле", "area_m2": "25000.00"})
        request("POST", prefix+"water-points", headers=headers, expected=201,
            json={"id": str(w), "pasture_id": str(p), "code": "W-01", "name": "Поїлка", "latitude": "49.000000", "longitude": "36.000000"})
        request("POST", prefix+"stations", headers=headers, expected=201,
            json={"id": str(station), "hardware_uid": "demo-"+uuid4().hex, "code": "S-01", "name": "Польова станція",
                  "public_key": base64.b64encode(private.public_key().public_bytes_raw()).decode("ascii")})
        device_token = provision_station(database, identity, station)
        start = datetime.now(timezone.utc)-timedelta(minutes=2)
        request("POST", prefix+f"stations/{station}/deployments", headers=headers, expected=201,
            json={"id": str(deployment), "pasture_id": str(p), "water_point_id": str(w), "starts_at": start.isoformat()})
        boot, items = uuid4(), []
        for metric, value in (("water_level_pct", "52.300"), ("soil_moisture_pct", "30.000"), ("air_temperature_c", "18.125")):
            row = dict(id=uuid4(), deployment_id=deployment, boot_id=boot, sample_seq=1, metric_code=metric,
                value=Decimal(value), measured_at=start+timedelta(minutes=1), quality="valid", time_quality="synced")
            signature = private.sign(canonical_measurement(identity.farm_id, station, row))
            items.append({**{k: str(v) if isinstance(v, (UUID, Decimal)) else v.isoformat() if isinstance(v, datetime) else v for k,v in row.items()},
                "sample_seq": "1", "signature": base64.b64encode(signature).decode("ascii")})
        device_headers = {"Authorization": "Bearer "+device_token}
        body = {"station_id": str(station), "items": items}
        accepted = request("POST", "iot/measurements:batch", headers=device_headers, json=body)
        replay = request("POST", "iot/measurements:batch", headers=device_headers, json=body)
        history = request("GET", prefix+"measurements", headers=headers,
            params={"station_id": str(station), "from": start.isoformat(), "to": datetime.now(timezone.utc).isoformat()})
        document = client.get(base_url.rstrip("/")+"/openapi.json")
        assert document.status_code == 200
        return {"farm_id": str(identity.farm_id), "user_id": str(identity.user_id), "pasture_id": str(p),
            "station_id": str(station), "accepted": accepted["accepted"], "replay_duplicates": replay["duplicates"],
            "history": [{"metric_code": r["metric_code"], "value": r["value"], "unit": r["unit"]} for r in history["items"]],
            "openapi": document.status_code}


def main():
    parser = argparse.ArgumentParser(description="Локальна навчальна B0-підготовка; не HTTP endpoint")
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("seed")
    seed.add_argument("--email", required=True)
    scenario = sub.add_parser("scenario")
    scenario.add_argument("--base-url", default="http://127.0.0.1:8000")
    scenario.add_argument("--ca-file")
    args = parser.parse_args()
    if os.environ.get("ENABLE_DEMO_BOOTSTRAP") != "1":
        parser.error("Потрібен явний ENABLE_DEMO_BOOTSTRAP=1 для локальної навчальної БД.")
    with Database() as database:
        if args.command == "seed":
            identity = prepare_identity(database, email=args.email, password=getpass.getpass("Пароль тестового користувача (12+ символів): "))
            result = {"farm_id": str(identity.farm_id), "user_id": str(identity.user_id), "email": identity.email}
        else:
            result = run_scenario(args.base_url, database, ca_file=args.ca_file)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
