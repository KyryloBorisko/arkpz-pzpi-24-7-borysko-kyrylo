"""Інтеграція FastAPI + справжній PostgreSQL: права, HTTP та ізоляція."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4
import base64
import hashlib
import secrets
import jwt

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import select, func
from sqlalchemy.orm import Session, sessionmaker

from pasture_db.app import create_app
from pasture_db.models import (Farm, User, FarmMembership, Pasture, WaterPoint, Station, StationDeployment, Measurement, FarmChange)
from pasture_db.repositories import (FarmRepository, UserRepository, Repository, DeploymentRepository, lock_farm, record_change)
from pasture_db.security import hash_password, new_station_token, station_token_digest
from pasture_db.telemetry import canonical_measurement
from pasture_db.web_config import WebSettings

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def credentials():
    result = {}
    for role in ("admin", "worker", "other"):
        password = secrets.token_urlsafe(24)
        result[role] = {"username": role+"@example.invalid", "password": password, "hash": hash_password(password)}
    return result


@pytest.fixture
def api(pg_engine, credentials):
    with pg_engine.connect() as connection:
        outer = connection.begin()
        factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
        private = Ed25519PrivateKey.generate()
        other_private = Ed25519PrivateKey.generate()
        device_token, other_token = new_station_token(), new_station_token()
        start = datetime.now(timezone.utc)-timedelta(days=2)
        with factory.begin() as session:
            farm = FarmRepository(session).create(name="Тестове господарство A")
            other_farm = FarmRepository(session).create(name="Тестове господарство B")
            users = {}
            for role, credential in credentials.items():
                users[role] = UserRepository(session).create(email=credential["username"], display_name="Тестовий "+role,
                    password_hash=credential["hash"])
                UserRepository(session).add_membership(other_farm.id if role == "other" else farm.id,
                    users[role].id, "admin" if role != "worker" else "worker")
            pasture = Repository(session, Pasture, farm.id, users["admin"].id).create(code="P-01", name="Поле A")
            other_pasture = Repository(session, Pasture, other_farm.id, users["other"].id).create(code="P-B", name="Поле B")
            water = Repository(session, WaterPoint, farm.id, users["admin"].id).create(pasture_id=pasture.id,
                code="W-01", name="Поїлка", latitude=Decimal("49"), longitude=Decimal("36"))
            station = Repository(session, Station, farm.id, users["admin"].id).create(code="S-01", name="Станція A",
                hardware_uid="test-a", public_key=private.public_key().public_bytes_raw())
            other_station = Repository(session, Station, other_farm.id, users["other"].id).create(code="S-B", name="Станція B",
                hardware_uid="test-b", public_key=other_private.public_key().public_bytes_raw())
            station.token_digest, station.is_active = station_token_digest(device_token), True
            other_station.token_digest, other_station.is_active = station_token_digest(other_token), True
            deployment = DeploymentRepository(session, farm.id, users["admin"].id).create(
                station_id=station.id, pasture_id=pasture.id, water_point_id=water.id, starts_at=start)
        config = WebSettings(secrets.token_urlsafe(48))
        app = create_app(config, SimpleNamespace(sessions=factory))
        with TestClient(app, base_url="https://testserver") as client:
            def headers(role="admin"):
                result = client.post("/api/v1/auth/token", data={k:v for k,v in credentials[role].items() if k != "hash"})
                assert result.status_code == 200
                return {"Authorization": "Bearer "+result.json()["access_token"]}
            yield SimpleNamespace(client=client, app=app, factory=factory, config=config, credentials=credentials,
                farm=farm, other_farm=other_farm, users=users, pasture=pasture, other_pasture=other_pasture,
                water=water, station=station, other_station=other_station, deployment=deployment,
                private=private, device_token=device_token, other_token=other_token, start=start,
                headers=headers, base="/api/v1/farms/"+str(farm.id))
        outer.rollback()


def b64(value):
    return base64.b64encode(value).decode("ascii")


def signed(api, *, station=None, deployment=None, private=None, **overrides):
    station, deployment, private = station or api.station, deployment or api.deployment, private or api.private
    row = dict(id=uuid4(), deployment_id=deployment.id, boot_id=uuid4(), sample_seq=17,
        metric_code="water_level_pct", value=Decimal("52.300"), measured_at=api.start+timedelta(hours=1),
        quality="valid", time_quality="synced")
    row.update(overrides)
    signature = private.sign(canonical_measurement(api.farm.id, station.id, row))
    return {**{k: str(v) if isinstance(v, (UUID, Decimal)) else v.isoformat() if isinstance(v, datetime) else v
               for k,v in row.items()}, "sample_seq": str(row["sample_seq"]), "signature": b64(signature)}


def send(api, items, token=None):
    return api.client.post("/api/v1/iot/measurements:batch", json={"station_id": str(api.station.id), "items": items},
        headers={"Authorization": "Bearer "+(token or api.device_token)})


def test_full_http_scenario(api):
    headers = api.headers()
    farms = api.client.get("/api/v1/farms", headers=headers)
    assert farms.status_code == 200
    assert {x["id"] for x in farms.json()["items"]} == {str(api.farm.id)}
    assert api.client.get(api.base, headers=headers).status_code == 200
    assert api.client.get("/api/v1/users/me", headers=headers).json()["id"] == str(api.users["admin"].id)
    assert len(api.client.get("/api/v1/measurement-types", headers=headers).json()["items"]) == 3
    p, w, st, d = (uuid4() for _ in range(4))
    private = Ed25519PrivateKey.generate()
    token = new_station_token()
    result = api.client.post(api.base+"/pastures", headers=headers,
        json={"id": str(p), "code": "NEW-P", "name": "Нове поле", "area_m2": "25000.00"})
    assert result.status_code == 201 and result.headers["etag"] == '"1"'
    result = api.client.post(api.base+"/water-points", headers=headers,
        json={"id": str(w), "pasture_id": str(p), "code": "NEW-W", "name": "Нова поїлка", "latitude": "49.000000", "longitude": "36.000000"})
    assert result.status_code == 201
    body = {"id": str(st), "code": "NEW-S", "hardware_uid": "new-device", "name": "Нова станція", "public_key": b64(private.public_key().public_bytes_raw())}
    result = api.client.post(api.base+"/stations", headers=headers, json=body)
    assert result.status_code == 201 and result.json()["is_active"] is False
    assert "token_digest" not in result.text and "password_hash" not in result.text
    assert api.client.post(api.base+"/stations", headers=headers, json=body).status_code == 200
    with api.factory.begin() as session:
        farm = lock_farm(session, api.farm.id)
        row = session.get(Station, st)
        row.token_digest, row.is_active = station_token_digest(token), True
        row.version += 1
        session.flush()
        record_change(session, farm, "station", row, api.users["admin"].id)
    result = api.client.post(api.base+f"/stations/{st}/deployments", headers=headers,
        json={"id": str(d), "pasture_id": str(p), "water_point_id": str(w), "starts_at": api.start.isoformat()})
    assert result.status_code == 201
    items = [signed(api, station=SimpleNamespace(id=st), deployment=SimpleNamespace(id=d), private=private,
        metric_code=code, value=Decimal(value)) for code,value in (
            ("water_level_pct", "52.300"), ("soil_moisture_pct", "30.000"), ("air_temperature_c", "18.125"))]
    result = api.client.post("/api/v1/iot/measurements:batch", headers={"Authorization": "Bearer "+token},
        json={"station_id": str(st), "items": items})
    assert result.status_code == 200 and result.json()["accepted"] == 3
    assert isinstance(result.json()["ingest_revision"], str)
    again = api.client.post("/api/v1/iot/measurements:batch", headers={"Authorization": "Bearer "+token}, json={"station_id": str(st), "items": items})
    assert again.status_code == 200 and again.json()["duplicates"] == 3
    result = api.client.get(api.base+"/measurements", headers=headers, params={"station_id": str(st),
        "from": api.start.isoformat(), "to": (api.start+timedelta(days=1)).isoformat()})
    assert result.status_code == 200 and len(result.json()["items"]) == 3
    assert {r["value"] for r in result.json()["items"]} == {"52.300", "30.000", "18.125"}
    assert len(api.client.get(api.base+f"/stations/{st}/latest-measurements", headers=headers).json()["items"]) == 3


@pytest.mark.parametrize("path", ["/users/me", "/farms", "/measurement-types"])
def test_anonymous_reads_are_denied(api, path):
    result = api.client.get("/api/v1"+path)
    assert result.status_code == 401
    assert result.headers["www-authenticate"] == "Bearer"


def test_no_anonymous_write_or_user_id_impersonation(api):
    payload = {"id": str(uuid4()), "code": "NO", "name": "Без доступу", "user_id": str(api.users["admin"].id)}
    assert api.client.post(api.base+"/pastures", json=payload).status_code == 401
    assert api.client.post(api.base+"/pastures", json=payload, headers=api.headers()).status_code == 422
    payload.pop("user_id")
    assert api.client.post(api.base+"/pastures", json=payload, headers=api.headers("worker")).status_code == 403


def test_bad_password_and_token_domain_separation(api):
    result = api.client.post("/api/v1/auth/token", data={"username": api.credentials["admin"]["username"], "password": secrets.token_urlsafe(20)})
    assert result.status_code == 401 and "password" not in result.text
    result = api.client.get("/api/v1/users/me", headers={"Authorization": "Bearer "+api.device_token})
    assert result.status_code == 401
    result = api.client.post("/api/v1/iot/measurements:batch", headers=api.headers(), json={"station_id": str(api.station.id), "items": [signed(api)]})
    assert result.status_code == 401
    assert send(api, [signed(api)], token=api.other_token).status_code == 403


def test_foreign_farm_and_resource_are_hidden(api):
    headers = api.headers()
    foreign = "/api/v1/farms/"+str(api.other_farm.id)
    assert api.client.get(foreign, headers=headers).status_code == 404
    assert api.client.get(api.base+f"/pastures/{api.other_pasture.id}", headers=headers).status_code == 404
    body = {"id": str(uuid4()), "pasture_id": str(api.other_pasture.id), "code": "NO", "name": "Чуже", "latitude": "49", "longitude": "36"}
    assert api.client.post(api.base+"/water-points", headers=headers, json=body).status_code == 404
    assert api.client.post(api.base+"/pastures", headers=headers,
        json={"id": str(api.other_pasture.id), "code": "P-B", "name": "Поле B"}).status_code == 404


def test_revocation_is_checked_for_existing_jwt(api):
    headers = api.headers("worker")
    with api.factory.begin() as session:
        member = session.get(FarmMembership, (api.farm.id, api.users["worker"].id))
        member.is_active = False
    assert api.client.get(api.base+"/pastures", headers=headers).status_code == 404
    headers = api.headers()
    with api.factory.begin() as session:
        session.get(User, api.users["admin"].id).is_active = False
    assert api.client.get("/api/v1/users/me", headers=headers).status_code == 401


def test_etag_preconditions_delete_and_conflict(api):
    headers = api.headers()
    path = api.base+"/pastures/"+str(api.pasture.id)
    assert api.client.patch(path, headers=headers, json={"name": "Зміна"}).status_code == 428
    result = api.client.patch(path, headers={**headers, "If-Match": '"1"'}, json={"name": "Оновлено"})
    assert result.status_code == 200 and result.headers["etag"] == '"2"'
    assert api.client.patch(path, headers={**headers, "If-Match": '"1"'}, json={"name": "Застаріле"}).status_code == 412
    assert api.client.delete(path, headers={**headers, "If-Match": '"2"'}).status_code == 409
    empty_id = uuid4()
    body = {"id": str(empty_id), "code": "EMPTY", "name": "Порожнє"}
    assert api.client.post(api.base+"/pastures", headers=headers, json=body).status_code == 201
    assert api.client.post(api.base+"/pastures", headers=headers, json=body).status_code == 200
    assert api.client.post(api.base+"/pastures", headers=headers, json={**body, "name": "Інше"}).status_code == 409
    empty_path = api.base+f"/pastures/{empty_id}"
    for _ in range(2):
        result = api.client.delete(empty_path, headers={**headers, "If-Match": '"1"'})
        assert result.status_code == 204 and result.content == b""
    assert api.client.get(empty_path, headers=headers).status_code == 404


def test_bad_cursor_and_cursor_bound_to_actor_and_filters(api):
    headers = api.headers()
    assert api.client.get(api.base+"/pastures", headers=headers, params={"cursor": "not-a-cursor"}).status_code == 400
    api.client.post(api.base+"/water-points", headers=headers, json={"id": str(uuid4()), "pasture_id": str(api.pasture.id),
        "code": "W-02", "name": "Друга", "latitude": "49", "longitude": "36"})
    page = api.client.get(api.base+"/water-points", headers=headers, params={"limit": 1, "pasture_id": str(api.pasture.id)})
    assert page.status_code == 200 and page.json()["next_cursor"]
    cursor = page.json()["next_cursor"]
    result = api.client.get(api.base+"/water-points", headers=headers, params={"cursor": cursor, "limit": 1})
    assert result.status_code == 200 and result.json()["items"][0]["id"] != page.json()["items"][0]["id"]
    assert api.client.get(api.base+"/water-points", headers=headers, params={"cursor": cursor, "pasture_id": str(api.pasture.id)}).status_code == 400
    result = api.client.get(f"/api/v1/farms/{api.other_farm.id}/water-points", headers=api.headers("other"), params={"cursor": cursor})
    assert result.status_code == 400


@pytest.mark.parametrize("patch", [{"signature": "invalid"}, {"sample_seq": 17}, {"value": "NaN"}, {"value": "1.0001"},
    {"metric_code": "unknown"}, {"measured_at": "2026-12-01T08:00:00"}, {"user_id": "forged"}])
def test_measurement_json_validation(api, patch):
    result = send(api, [{**signed(api), **patch}])
    assert result.status_code == 422


def test_signature_conflicts_and_atomic_repeats(api):
    original = signed(api)
    result = send(api, [original, original])
    assert result.status_code == 200 and result.json()["accepted"] == 1 and result.json()["duplicates"] == 1
    assert [r["status"] for r in result.json()["items"]] == ["accepted", "duplicate"]
    assert send(api, [{**original, "value": "1.000"}]).json()["error"]["code"] == "INVALID_MEASUREMENT_SIGNATURE"
    altered = signed(api, id=UUID(original["id"]), boot_id=UUID(original["boot_id"]), value=Decimal("33.000"))
    assert send(api, [altered]).status_code == 409
    result = api.client.post(api.base+"/measurements:batch", headers=api.headers("worker"),
        json={"station_id": str(api.station.id), "items": [original]})
    assert result.status_code == 200 and result.json()["duplicates"] == 1
    with api.factory.begin() as session:
        assert session.scalar(select(func.count()).select_from(Measurement)) == 1


def test_deployment_movement_and_old_signed_buffer(api):
    headers = api.headers()
    assert send(api, [signed(api)]).status_code == 200
    new_id = uuid4()
    body = {"id": str(new_id), "pasture_id": str(api.pasture.id), "water_point_id": str(api.water.id),
        "previous_deployment_id": str(api.deployment.id), "previous_version": 1,
        "starts_at": (api.start+timedelta(minutes=30)).isoformat()}
    path = api.base+f"/stations/{api.station.id}/deployments"
    assert api.client.post(path, headers=headers, json=body).status_code == 409
    body["starts_at"] = (datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()
    result = api.client.post(path, headers=headers, json=body)
    assert result.status_code == 201 and result.json()["closed_deployment_id"] == str(api.deployment.id)
    assert api.client.post(path, headers=headers, json=body).status_code == 200
    assert send(api, [signed(api, sample_seq=18, measured_at=api.start+timedelta(hours=2))]).status_code == 200
    station = api.client.get(api.base+f"/stations/{api.station.id}", headers=headers).json()
    assert station["current_deployment_id"] == str(new_id)
    listing = api.client.get(path, headers=headers)
    assert listing.status_code == 200 and len(listing.json()["items"]) == 2
    result = api.client.patch(api.base+f"/station-deployments/{new_id}", headers={**headers, "If-Match": '"1"'},
        json={"ends_at": datetime.now(timezone.utc).isoformat()})
    assert result.status_code == 200


def test_recovery_admin_only_and_device_revocation(api):
    row = signed(api)
    headers = api.headers()
    with api.factory.begin() as session:
        station = session.get(Station, api.station.id)
        station.is_active, station.deactivated_at = False, datetime.now(timezone.utc)
        session.get(StationDeployment, api.deployment.id).ends_at = station.deactivated_at
    assert send(api, [row]).status_code == 403
    body = {"station_id": str(api.station.id), "items": [row], "recovery_mode": True}
    assert api.client.post(api.base+"/measurements:batch", headers=api.headers("worker"), json=body).status_code == 403
    assert api.client.post(api.base+"/measurements:batch", headers=headers, json=body).status_code == 200
    with api.factory.begin() as session:
        session.get(Station, api.station.id).key_revoked_at = datetime.now(timezone.utc)
    assert api.client.post(api.base+"/measurements:batch", headers=headers, json=body).json()["error"]["code"] == "STATION_KEY_REVOKED"


def test_telemetry_sync_cursor_is_separate_from_measurement_time(api):
    headers = api.headers()
    assert send(api, [signed(api, sample_seq=i) for i in range(5)]).status_code == 200
    first = api.client.get(api.base+"/measurements", headers=headers, params={"after_ingest_revision": "0", "limit": 2})
    assert first.status_code == 200 and first.json()["completed_ingest_revision"] is None
    items, page = [], first.json()
    while True:
        items.extend(r["id"] for r in page["items"])
        if page["next_cursor"] is None:
            break
        response = api.client.get(api.base+"/measurements", headers=headers, params={"cursor": page["next_cursor"], "limit": 2})
        assert response.status_code == 200
        page = response.json()
    assert len(set(items)) == len(items) == 5
    watermark = page["completed_ingest_revision"]
    assert send(api, [signed(api, sample_seq=99, measured_at=api.start+timedelta(minutes=1))]).status_code == 200
    result = api.client.get(api.base+"/measurements", headers=headers, params={"after_ingest_revision": watermark})
    assert result.status_code == 200 and len(result.json()["items"]) == 1


def test_remaining_registry_reads_updates_and_deletes(api):
    headers = api.headers()
    assert api.client.get(api.base+"/pastures", headers=headers).status_code == 200
    assert api.client.get(api.base+f"/pastures/{api.pasture.id}", headers=headers).status_code == 200
    water_path = api.base+f"/water-points/{api.water.id}"
    station_path = api.base+f"/stations/{api.station.id}"
    assert api.client.get(water_path, headers=headers).status_code == 200
    water = api.client.patch(water_path, headers={**headers, "If-Match": '"1"'}, json={"capacity_l": "500.000"})
    assert water.status_code == 200 and water.json()["capacity_l"] == "500.000"
    stations = api.client.get(api.base+"/stations", headers=headers, params={"pasture_id": str(api.pasture.id)})
    assert stations.status_code == 200 and [r["id"] for r in stations.json()["items"]] == [str(api.station.id)]
    updated = api.client.patch(station_path, headers={**headers, "If-Match": '"1"'}, json={"name": "Нова назва"})
    assert updated.status_code == 200 and updated.json()["version"] == 2
    assert api.client.patch(station_path, headers={**headers, "If-Match": '"2"'}, json={"is_active": False}).status_code == 422
    assert api.client.delete(water_path, headers={**headers, "If-Match": '"2"'}).status_code == 409
    assert api.client.patch(api.base+f"/station-deployments/{api.deployment.id}", headers={**headers, "If-Match": '"1"'},
        json={"ends_at": datetime.now(timezone.utc).isoformat()}).status_code == 200
    assert api.client.delete(water_path, headers={**headers, "If-Match": '"2"'}).status_code == 204
    assert api.client.delete(station_path, headers={**headers, "If-Match": '"2"'}).status_code == 204
    assert api.client.get(station_path, headers=headers).status_code == 404


@pytest.mark.parametrize("kind,attribute", [("pastures", "pasture"), ("water-points", "water"), ("stations", "station")])
def test_worker_can_read_but_not_mutate_any_registry(api, kind, attribute):
    headers = api.headers("worker")
    path = api.base+f"/{kind}/{getattr(api, attribute).id}"
    assert api.client.get(path, headers=headers).status_code == 200
    assert api.client.patch(path, headers={**headers, "If-Match": '"1"'}, json={"name": "Без дозволу"}).status_code == 403
    assert api.client.delete(path, headers={**headers, "If-Match": '"1"'}).status_code == 403


def test_worker_cannot_change_deployments(api):
    headers = api.headers("worker")
    body = {"id": str(uuid4()), "pasture_id": str(api.pasture.id), "starts_at": datetime.now(timezone.utc).isoformat(),
            "previous_deployment_id": str(api.deployment.id), "previous_version": 1}
    path = api.base+f"/stations/{api.station.id}/deployments"
    assert api.client.get(path, headers=headers).status_code == 200
    assert api.client.post(path, headers=headers, json=body).status_code == 403
    assert api.client.patch(api.base+f"/station-deployments/{api.deployment.id}", headers={**headers, "If-Match": '"1"'},
        json={"ends_at": datetime.now(timezone.utc).isoformat()}).status_code == 403


def test_failed_move_rolls_back_previously_closed_deployment(api):
    headers = api.headers()
    pasture_id = uuid4()
    assert api.client.post(api.base+"/pastures", headers=headers,
        json={"id": str(pasture_id), "code": "P-02", "name": "Друге поле"}).status_code == 201
    with api.factory.begin() as session:
        revision = session.get(Farm, api.farm.id).sync_revision
    # Стара поїлка не належить новому пасовищу: помилка після close старого D.
    result = api.client.post(api.base+f"/stations/{api.station.id}/deployments", headers=headers, json={
        "id": str(uuid4()), "pasture_id": str(pasture_id), "water_point_id": str(api.water.id),
        "starts_at": (datetime.now(timezone.utc)-timedelta(hours=1)).isoformat(),
        "previous_deployment_id": str(api.deployment.id), "previous_version": 1})
    assert result.status_code == 422
    rows = api.client.get(api.base+f"/stations/{api.station.id}/deployments", headers=headers).json()["items"]
    assert len(rows) == 1 and rows[0]["ends_at"] is None and rows[0]["version"] == 1
    with api.factory.begin() as session:
        assert session.get(Farm, api.farm.id).sync_revision == revision


def test_database_conflict_has_safe_http_error_and_request_id(api):
    headers = api.headers()
    result = api.client.post(api.base+"/pastures", headers=headers,
        json={"id": str(uuid4()), "code": "P-01", "name": "Дублікат коду"})
    assert result.status_code == 409 and result.json()["error"]["code"] == "CODE_EXISTS"
    assert result.json()["request_id"] == result.headers["x-request-id"]
    for forbidden in ("INSERT", "sqlalchemy", "uq_pastures", "password_hash", "token_digest"):
        assert forbidden not in result.text
    assert api.client.get(api.base, headers=headers).status_code == 200


def test_jwt_role_claim_cannot_override_current_membership(api):
    now = int(datetime.now(timezone.utc).timestamp())
    claims = {"sub": str(api.users["worker"].id), "purpose": "user_access", "iss": api.config.issuer,
              "aud": api.config.audience, "iat": now, "exp": now+900, "role": "admin"}
    token = jwt.encode(claims, api.config.secret_key, algorithm="HS256")
    result = api.client.post(api.base+"/pastures", headers={"Authorization": "Bearer "+token},
        json={"id": str(uuid4()), "code": "FORGED", "name": "Підміна ролі"})
    assert result.status_code == 403
    expired = jwt.encode({**claims, "iat": 1, "exp": 2}, api.config.secret_key, algorithm="HS256")
    result = api.client.get("/api/v1/users/me", headers={"Authorization": "Bearer "+expired})
    assert result.status_code == 401 and result.json()["error"]["code"] == "TOKEN_EXPIRED"
