"""Сценарії першого етапу: права, версії, повтори та межі транзакцій.

Транзакцію надає HTTP-dependency; цей шар не знає Request/Response і не виконує SQL.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from .api_errors import ApiError
from .http_repositories import IdentityRepository, ReadRepository
from .models import Pasture, WaterPoint, Station, StationDeployment
from .repositories import Repository, DeploymentRepository, MeasurementRepository, lock_farm
from .schemas import (PastureRead, WaterPointRead, StationRead, MeasurementRead, DeploymentRead,
    DeploymentCreated, FarmRead, FarmListItem, UserRead, MetricRead)
from .security import (decode_user_token, issue_user_token, verify_password, dummy_password_hash,
    station_token_digest, CursorCodec)
from .telemetry import aware_utc

MODELS = {"pastures": Pasture, "water-points": WaterPoint, "stations": Station}
READ_TYPES = {Pasture: PastureRead, WaterPoint: WaterPointRead, Station: StationRead}


@dataclass(frozen=True)
class Access:
    farm_id: UUID
    user_id: UUID
    role: str


@dataclass(frozen=True)
class DeviceIdentity:
    station_id: UUID
    farm_id: UUID
    digest: str


class IdentityService:
    def __init__(self, session, settings):
        self.repo = IdentityRepository(session)
        self.session, self.settings = session, settings

    def login(self, username, password):
        if len(username) > 254 or len(password) > 1024:
            raise ApiError(401, "INVALID_CREDENTIALS", "Некоректні облікові дані.")
        user = self.repo.user_by_email(username.strip().lower())
        valid = verify_password(user.password_hash if user is not None else dummy_password_hash(), password)
        if not valid or user is None or not user.is_active:
            raise ApiError(401, "INVALID_CREDENTIALS", "Некоректні облікові дані.")
        return {"access_token": issue_user_token(self.settings, user.id), "token_type": "bearer", "expires_in": 900}

    def user(self, token):
        user = self.repo.active_user(decode_user_token(self.settings, token))
        if user is None:
            raise ApiError(401, "INVALID_CREDENTIALS", "Обліковий запис недоступний.")
        return user

    def membership(self, farm_id, user_id, *, write=False):
        def check():
            member = self.repo.membership(farm_id, user_id)
            if member is None:
                raise ApiError(404, "NOT_FOUND", "Господарство не знайдено.")
            if self.repo.active_user(user_id) is None:
                raise ApiError(401, "INVALID_CREDENTIALS", "Обліковий запис недоступний.")
            return Access(farm_id, user_id, member.role)
        access = check()
        if write:
            lock_farm(self.session, farm_id)
            access = check()
        return access

    def device(self, token):
        digest = station_token_digest(token)
        station = self.repo.station_by_digest(digest)
        if station is None:
            raise ApiError(401, "INVALID_CREDENTIALS", "Некоректні облікові дані станції.")
        return DeviceIdentity(station.id, station.farm_id, digest)


def require_admin(access):
    if access.role != "admin":
        raise ApiError(403, "FORBIDDEN", "Потрібна роль адміністратора господарства.")


class CatalogService:
    def __init__(self, session, access):
        self.session, self.access = session, access
        self.read = ReadRepository(session)

    def dto(self, model, row):
        result = READ_TYPES[model].model_validate(row)
        if model is Station:
            result.current_deployment_id = self.read.current_deployment(self.access.farm_id, row.id)
        return result

    def get(self, kind, record_id, *, include_archived=False):
        model = MODELS[kind]
        row = Repository(self.session, model, self.access.farm_id).get(record_id, include_archived=include_archived)
        return self.dto(model, row)

    def create(self, kind, payload):
        require_admin(self.access)
        model = MODELS[kind]
        lock_farm(self.session, self.access.farm_id)
        values = payload.model_dump()
        existing = self.read.global_id(model, values["id"])
        if existing is not None:
            if existing.farm_id != self.access.farm_id:
                raise ApiError(404, "NOT_FOUND", "Об'єкт не знайдено.")
            if existing.archived_at is not None or any(getattr(existing, k) != v for k, v in values.items()):
                raise ApiError(409, "RESOURCE_CONFLICT", "UUID уже має інший стан або вміст.")
            return self.dto(model, existing), False
        row = Repository(self.session, model, self.access.farm_id, self.access.user_id).create(**values)
        return self.dto(model, row), True

    def update(self, kind, record_id, payload, version):
        require_admin(self.access)
        model = MODELS[kind]
        repo = Repository(self.session, model, self.access.farm_id, self.access.user_id)
        row = repo.get(record_id)
        values = payload.model_dump(exclude_unset=True)
        if model in {Pasture, WaterPoint}:
            lat, lon = values.get("latitude", row.latitude), values.get("longitude", row.longitude)
            if (lat is None) != (lon is None):
                raise ApiError(422, "VALIDATION_ERROR", "Результуючі координати мають бути задані разом.")
        if row.version != version:
            raise ApiError(412, "VERSION_CONFLICT", "Версія запису змінилася.", {"current_version": row.version})
        updated = repo.update(record_id, expected_version=version, **values)
        return self.dto(model, updated)

    def archive(self, kind, record_id, version):
        require_admin(self.access)
        model = MODELS[kind]
        repo = Repository(self.session, model, self.access.farm_id, self.access.user_id)
        row = repo.get(record_id, include_archived=True)
        if row.archived_at is None and row.version != version:
            raise ApiError(412, "VERSION_CONFLICT", "Версія запису змінилася.", {"current_version": row.version})
        repo.archive(record_id, expected_version=version)

    def deployment(self, record_id):
        row = self.read.deployment(self.access.farm_id, record_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "Розміщення не знайдено.")
        return row

    def create_deployment(self, station_id, payload):
        require_admin(self.access)
        lock_farm(self.session, self.access.farm_id)
        self.get("stations", station_id)
        old = self.read.global_id(StationDeployment, payload.id)
        if old is not None:
            if old.farm_id != self.access.farm_id:
                raise ApiError(404, "NOT_FOUND", "Розміщення не знайдено.")
            same = old.station_id == station_id and all(getattr(old, k) == getattr(payload, k)
                for k in ("pasture_id", "water_point_id", "starts_at"))
            if payload.previous_deployment_id is not None:
                previous = self.deployment(payload.previous_deployment_id)
                same = same and previous.station_id == station_id and previous.ends_at == old.starts_at and previous.version == payload.previous_version+1
            if not same or old.ends_at is not None:
                raise ApiError(409, "RESOURCE_CONFLICT", "UUID розміщення вже має інший стан.")
            return DeploymentCreated(**DeploymentRead.model_validate(old).model_dump(), closed_deployment_id=payload.previous_deployment_id), False
        current = self.read.current_deployment(self.access.farm_id, station_id)
        if current != payload.previous_deployment_id:
            raise ApiError(409, "RESOURCE_CONFLICT", "Попереднє розміщення змінилося або не вказане.")
        repo = DeploymentRepository(self.session, self.access.farm_id, self.access.user_id)
        if current is not None:
            repo.close(current, ends_at=payload.starts_at, expected_version=payload.previous_version)
        row = repo.create(station_id=station_id, pasture_id=payload.pasture_id,
            water_point_id=payload.water_point_id, starts_at=payload.starts_at, id=payload.id)
        return DeploymentCreated(**DeploymentRead.model_validate(row).model_dump(), closed_deployment_id=current), True

    def close_deployment(self, record_id, payload, version):
        require_admin(self.access)
        row = self.deployment(record_id)
        if row.version != version:
            raise ApiError(412, "VERSION_CONFLICT", "Версія розміщення змінилася.", {"current_version": row.version})
        result = DeploymentRepository(self.session, self.access.farm_id, self.access.user_id).close(
            record_id, ends_at=payload.ends_at, expected_version=version)
        return DeploymentRead.model_validate(result)


def plain_filters(values):
    return {k: (v.isoformat() if isinstance(v, datetime) else str(v) if isinstance(v, UUID) else v)
            for k, v in values.items()}


class QueryService:
    def __init__(self, session, settings, user_id, access=None):
        self.session, self.user_id, self.access = session, user_id, access
        self.read = ReadRepository(session)
        self.cursors = CursorCodec(settings)

    def context(self, kind):
        return {"kind": kind, "user": str(self.user_id), "farm": str(self.access.farm_id) if self.access else None}

    def farm(self):
        return FarmRead.model_validate(self.read.farm(self.access.farm_id))

    def metrics(self):
        return {"items": [MetricRead.model_validate(row) for row in self.read.metrics()]}

    def resolve(self, kind, params, query_keys, filters):
        base = self.context(kind)
        if params.cursor is not None:
            if set(query_keys) - {"cursor", "limit"}:
                raise ApiError(400, "INVALID_CURSOR", "Разом із курсором дозволено лише limit.")
            context, position = self.cursors.decode(params.cursor, base)
            return context, context["filters"], position
        context = {**base, "filters": plain_filters(filters)}
        return context, context["filters"], None

    def next_cursor(self, context, position):
        return self.cursors.encode(context, position)

    def farms(self, params, keys):
        context, _, position = self.resolve("farms", params, keys, {})
        after = UUID(position[0]) if position else None
        rows = self.read.farms(self.user_id, after=after, limit=params.limit+1)
        more, rows = len(rows) > params.limit, rows[:params.limit]
        return {"items": [FarmListItem(**FarmRead.model_validate(f).model_dump(), role=role) for f, role in rows],
                "next_cursor": self.next_cursor(context, [str(rows[-1][0].id)]) if more else None}

    def resources(self, kind, params, keys):
        context, filters, position = self.resolve(kind, params, keys,
            {"pasture_id": str(params.pasture_id) if getattr(params, "pasture_id", None) else None})
        if filters.get("pasture_id"):
            CatalogService(self.session, self.access).get("pastures", UUID(filters["pasture_id"]))
        rows = self.read.resources(MODELS[kind], self.access.farm_id, filters,
            after=UUID(position[0]) if position else None, limit=params.limit+1)
        more, rows = len(rows) > params.limit, rows[:params.limit]
        catalog = CatalogService(self.session, self.access)
        return {"items": [catalog.dto(MODELS[kind], row) for row in rows],
                "next_cursor": self.next_cursor(context, [str(rows[-1].id)]) if more else None}

    def deployments(self, station_id, params, keys):
        CatalogService(self.session, self.access).get("stations", station_id)
        context, _, position = self.resolve("deployments:"+str(station_id), params, keys, {})
        rows = self.read.deployments(self.access.farm_id, station_id,
            after=UUID(position[0]) if position else None, limit=params.limit+1)
        more, rows = len(rows) > params.limit, rows[:params.limit]
        return {"items": [DeploymentRead.model_validate(r) for r in rows],
                "next_cursor": self.next_cursor(context, [str(rows[-1].id)]) if more else None}

    def measurement_dto(self, row):
        units = {"water_level_pct": "%", "soil_moisture_pct": "%", "air_temperature_c": "Cel"}
        values = {name: getattr(row, name) for name in MeasurementRead.model_fields if name != "unit"}
        return MeasurementRead(**values, unit=units[row.metric_code])

    def measurements(self, params, keys):
        if set(keys) - {"limit", "cursor", "station_id", "deployment_id", "metric_code", "from", "to", "after_ingest_revision", "until_revision"}:
            raise ApiError(422, "VALIDATION_ERROR", "Непідтримуваний параметр запиту.")
        filters = {"mode": "sync" if params.after_ingest_revision is not None else "history",
            "from": params.from_time, "to": params.to_time, "station_id": params.station_id,
            "deployment_id": params.deployment_id, "metric_code": params.metric_code,
            "after": params.after_ingest_revision, "until": params.until_revision}
        if params.cursor is None and filters["mode"] == "sync" and filters["until"] is None:
            filters["until"] = self.read.watermark(self.access.farm_id)
        context, filters, position = self.resolve("measurements", params, keys, filters)
        if filters["mode"] == "sync":
            repo = MeasurementRepository(self.session, self.access.farm_id)
            items, next_position = repo.sync_page(after_revision=int(filters["after"]), until_revision=int(filters["until"]),
                after_position=(int(position[0]), UUID(position[1])) if position else None, limit=params.limit)
            return {"mode": "sync", "items": [self.measurement_dto(r) for r in items],
                "next_cursor": self.next_cursor(context, [next_position[0], str(next_position[1])]) if next_position else None,
                "watermark": int(filters["until"]), "completed_ingest_revision": None if next_position else int(filters["until"])}
        converted = dict(filters)
        converted["from"], converted["to"] = aware_utc(datetime.fromisoformat(filters["from"])), aware_utc(datetime.fromisoformat(filters["to"]))
        if not converted["from"] < converted["to"] or converted["to"]-converted["from"] > timedelta(days=31):
            raise ApiError(422, "VALIDATION_ERROR", "Інтервал історії має бути 0..31 доба.")
        for key, kind in (("station_id", "stations"),):
            if filters.get(key):
                CatalogService(self.session, self.access).get(kind, UUID(filters[key]), include_archived=True)
        if filters.get("deployment_id"):
            CatalogService(self.session, self.access).deployment(UUID(filters["deployment_id"]))
        rows = self.read.measurements(self.access.farm_id, converted,
            after=(datetime.fromisoformat(position[0]), UUID(position[1])) if position else None, limit=params.limit+1)
        more, rows = len(rows) > params.limit, rows[:params.limit]
        return {"mode": "history", "items": [self.measurement_dto(r) for r in rows],
            "next_cursor": self.next_cursor(context, [rows[-1].measured_at.isoformat(), str(rows[-1].id)]) if more else None}

    def latest(self, station_id):
        CatalogService(self.session, self.access).get("stations", station_id)
        return {"items": [self.measurement_dto(r) for r in self.read.latest(self.access.farm_id, station_id)]}


class TelemetryService:
    def __init__(self, session):
        self.session = session
        self.read = ReadRepository(session)

    def accept(self, payload, *, device=None, access=None):
        if device is not None:
            if payload.station_id != device.station_id:
                raise ApiError(403, "FORBIDDEN", "Токен належить іншій станції.")
            lock_farm(self.session, device.farm_id)
            fresh = IdentityRepository(self.session).station_by_digest(device.digest)
            if fresh is None or fresh.id != device.station_id or fresh.farm_id != device.farm_id:
                raise ApiError(401, "INVALID_CREDENTIALS", "Облікові дані станції відкликано.")
            farm_id, kwargs = device.farm_id, {"direct_station_id": device.station_id}
        else:
            if payload.recovery_mode:
                require_admin(access)
            farm_id, kwargs = access.farm_id, {"user_id": access.user_id, "recovery_mode": payload.recovery_mode}
        result = MeasurementRepository(self.session, farm_id).insert_batch(
            payload.station_id, [item.model_dump() for item in payload.items], **kwargs)
        new_ids = self.read.newly_accepted_ids(farm_id, result["ingest_revision"])
        seen, receipts = set(), []
        for item in payload.items:
            state = "accepted" if item.id in new_ids and item.id not in seen else "duplicate"
            receipts.append({"id": item.id, "status": state})
            seen.add(item.id)
        return {**result, "items": receipts}
