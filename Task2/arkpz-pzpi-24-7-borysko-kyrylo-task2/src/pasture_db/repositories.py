"""Мінімальний транзакційний доступ до даних; жоден метод не робить commit.

actor_user_id / station_id мають походити з довіреного виклику, а не з HTTP JSON.
HTTP-автентифікацію та offline-команди перевіряють окремі сервіси.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Generic, TypeVar
from uuid import UUID
import base64

from sqlalchemy import inspect, select, tuple_
from sqlalchemy.orm import Session

from .models import (
    Farm, User, FarmMembership, Pasture, WaterPoint, Station, StationDeployment,
    Measurement, Inspection, Photo, Issue, IssueEvent, FarmChange,
)
from .telemetry import aware_utc, canonical_measurement, verify_measurement


class RecordNotFound(LookupError):
    pass


class ConflictError(ValueError):
    pass


def lock_farm(session: Session, farm_id: UUID) -> Farm:
    farm = session.scalar(select(Farm).where(Farm.id == farm_id).with_for_update()
                          .execution_options(populate_existing=True))
    if farm is None:
        raise RecordNotFound("Господарство не знайдено.")
    return farm


def next_revision(farm: Farm) -> int:
    farm.sync_revision += 1
    return farm.sync_revision


def _json_value(value):
    if isinstance(value, datetime):
        return aware_utc(value).isoformat().replace("+00:00", "Z")
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    return value


def record_change(session, farm, resource, row, actor=None, *, deleted=False):
    excluded = {"password_hash", "token_digest", "storage_key"}
    if deleted:
        at = getattr(row, "deleted_at", None) or getattr(row, "archived_at", None)
        payload = {"id": str(row.id), "version": row.version, "deleted_at": _json_value(at)}
    else:
        payload = {c.key: _json_value(getattr(row, c.key)) for c in inspect(type(row)).columns
                   if c.key not in excluded}
    session.add(FarmChange(
        farm_id=farm.id, revision=next_revision(farm), resource_type=resource,
        resource_id=row.id, operation="delete" if deleted else "upsert",
        payload=payload, actor_user_id=actor,
    ))


class FarmRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(self, *, name: str, timezone_name: str = "Europe/Kyiv", id: UUID | None = None):
        from zoneinfo import ZoneInfo
        ZoneInfo(timezone_name)
        values = dict(name=name, timezone=timezone_name)
        if id is not None:
            values["id"] = id
        row = Farm(**values)
        self.session.add(row)
        self.session.flush()
        return row

    def get(self, farm_id):
        row = self.session.get(Farm, farm_id)
        if row is None:
            raise RecordNotFound("Господарство не знайдено.")
        return row


class UserRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(self, *, email, display_name, password_hash, locale="uk"):
        # Хешування/вхід виконує шар security; тут приймається лише готовий хеш.
        if not password_hash.startswith("$argon2id$"):
            raise ValueError("Передайте готовий Argon2id-хеш, не пароль.")
        row = User(email=email.strip().lower(), display_name=display_name,
                   password_hash=password_hash, locale=locale)
        self.session.add(row)
        self.session.flush()
        return row

    def add_membership(self, farm_id, user_id, role):
        lock_farm(self.session, farm_id)
        row = FarmMembership(farm_id=farm_id, user_id=user_id, role=role)
        self.session.add(row)
        self.session.flush()
        return row

    def get(self, user_id):
        row = self.session.get(User, user_id)
        if row is None:
            raise RecordNotFound("Користувача не знайдено.")
        return row


T = TypeVar("T")
CREATE_FIELDS = {
    Pasture: {"id", "code", "name", "area_m2", "latitude", "longitude"},
    WaterPoint: {"id", "pasture_id", "code", "name", "capacity_l", "latitude", "longitude"},
    Station: {"id", "hardware_uid", "code", "name", "public_key"},
    Inspection: {"id", "pasture_id", "water_point_id", "occurred_at", "result", "comment", "latitude", "longitude"},
    Photo: {"id", "inspection_id", "storage_key", "mime_type", "size_bytes", "sha256", "captured_at"},
    Issue: {"id", "pasture_id", "water_point_id", "station_id", "inspection_id", "title", "description", "opened_at"},
}
UPDATE_FIELDS = {
    Pasture: {"code", "name", "area_m2", "latitude", "longitude"},
    WaterPoint: {"code", "name", "capacity_l", "latitude", "longitude"},
    Station: {"code", "name"},
    Inspection: {"result", "comment", "latitude", "longitude"},
    Photo: {"upload_state"},
    Issue: {"title", "description", "status"},
}
RESOURCE_TYPES = {Pasture: "pasture", WaterPoint: "water_point", Station: "station",
                  Inspection: "inspection", Photo: "photo", Issue: "issue"}


class Repository(Generic[T]):
    """CRUD шести основних сутностей; DELETE — логічний, з журналом змін.

    Це внутрішній шар: роль/власника дії та доступ до файла перевіряє сервіс.
    farm_id незмінний та присутній у кожному запиті. Довільні поля заборонено.
    """
    def __init__(self, session: Session, model: type[T], farm_id: UUID, actor_user_id=None):
        if model not in CREATE_FIELDS:
            raise ValueError("Ця сутність не підтримує загальний CRUD.")
        self.session, self.model, self.farm_id, self.actor = session, model, farm_id, actor_user_id

    def get(self, record_id, *, include_archived=False) -> T:
        row = self.session.scalar(select(self.model).where(
            self.model.id == record_id, self.model.farm_id == self.farm_id,
        ).execution_options(populate_existing=True))
        if row is None or (not include_archived and self._is_deleted(row)):
            raise RecordNotFound("Об'єкт не знайдено у господарстві.")
        return row

    @staticmethod
    def _is_deleted(row):
        return getattr(row, "deleted_at", None) or getattr(row, "archived_at", None)

    def list(self, *, limit=50, after_id=None, include_archived=False) -> list[T]:
        if not 1 <= limit <= 200:
            raise ValueError("limit має бути 1..200.")
        statement = select(self.model).where(self.model.farm_id == self.farm_id)
        if after_id is not None:
            statement = statement.where(self.model.id > after_id)
        if not include_archived:
            column = getattr(self.model, "deleted_at", None)
            if column is None:
                column = getattr(self.model, "archived_at")
            statement = statement.where(column.is_(None))
        return list(self.session.scalars(statement.order_by(self.model.id).limit(limit)))

    @staticmethod
    def _validate_fields(values, allowed):
        if values.keys() - allowed:
            raise ValueError("Непідтримувані або незмінні поля.")
        for value in values.values():
            if isinstance(value, datetime):
                aware_utc(value)

    def create(self, **values) -> T:
        self._validate_fields(values, CREATE_FIELDS[self.model])
        farm = lock_farm(self.session, self.farm_id)
        references = []
        if self.model in {WaterPoint, Inspection}:
            references.append((Pasture, values.get("pasture_id")))
        if self.model is Inspection and values.get("water_point_id"):
            references.append((WaterPoint, values["water_point_id"]))
        if self.model is Photo:
            references.append((Inspection, values.get("inspection_id")))
        if self.model is Issue:
            references.extend((model, values[key]) for model, key in (
                (Pasture, "pasture_id"), (WaterPoint, "water_point_id"),
                (Station, "station_id"), (Inspection, "inspection_id"),
            ) if values.get(key) is not None)
        for model, referenced_id in references:
            Repository(self.session, model, self.farm_id).get(referenced_id)
        if self.model in {Inspection, Photo, Issue} and self.actor is None:
            raise ValueError("Потрібний автор запису.")
        if self.model is Inspection:
            values["author_id"] = self.actor
        elif self.model is Photo:
            values["uploaded_by"] = self.actor
        elif self.model is Issue:
            values.update(reported_by=self.actor, source="manual", status="open")
        row = self.model(farm_id=self.farm_id, **values)
        self.session.add(row)
        self.session.flush()
        record_change(self.session, farm, RESOURCE_TYPES[self.model], row, self.actor)
        if self.model is Issue:
            self._event(farm, row, "created", None, "open")
        self.session.flush()
        return row

    def _event(self, farm, issue, kind, old, new, note=None):
        event = IssueEvent(farm_id=self.farm_id, issue_id=issue.id, actor_id=self.actor,
                           event_kind=kind, old_status=old, new_status=new, note=note,
                           created_at=datetime.now(timezone.utc))
        self.session.add(event)
        self.session.flush()
        record_change(self.session, farm, "issue_event", event, self.actor)

    def update(self, record_id, *, expected_version: int, event_note=None, **values) -> T:
        self._validate_fields(values, UPDATE_FIELDS[self.model])
        farm = lock_farm(self.session, self.farm_id)
        row = self.get(record_id)
        if self.model in {Inspection, Photo, Issue} and self.actor is None:
            raise ValueError("Потрібний автор зміни.")
        if row.version != expected_version:
            raise ConflictError("VERSION_CONFLICT")
        old_status = row.status if self.model is Issue else None
        if self.model is Issue and "status" in values:
            allowed = {"open": {"in_progress", "resolved"}, "in_progress": {"open", "resolved"}, "resolved": {"open"}}
            if values["status"] != old_status and values["status"] not in allowed[old_status]:
                raise ValueError("Недопустимий перехід статусу.")
            if values["status"] != old_status:
                row.resolved_at = datetime.now(timezone.utc) if values["status"] == "resolved" else None
        for key, value in values.items():
            setattr(row, key, value)
        row.version += 1
        row.updated_at = datetime.now(timezone.utc)
        self.session.flush()
        record_change(self.session, farm, RESOURCE_TYPES[self.model], row, self.actor)
        if self.model is Issue and row.status != old_status:
            self._event(farm, row, "status_changed", old_status, row.status, event_note)
        self.session.flush()
        return row

    def archive(self, record_id, *, expected_version: int) -> None:
        farm = lock_farm(self.session, self.farm_id)
        row = self.get(record_id, include_archived=True)
        if self._is_deleted(row):
            return
        if self.model in {Inspection, Photo, Issue} and self.actor is None:
            raise ValueError("Потрібний автор вилучення.")
        if row.version != expected_version:
            raise ConflictError("VERSION_CONFLICT")
        if self.model in {Pasture, WaterPoint, Station}:
            field = {Pasture: StationDeployment.pasture_id, WaterPoint: StationDeployment.water_point_id,
                     Station: StationDeployment.station_id}[self.model]
            if self.session.scalar(select(StationDeployment.id).where(
                StationDeployment.farm_id == self.farm_id, field == record_id,
                StationDeployment.ends_at.is_(None),
            ).limit(1)):
                raise ConflictError("OBJECT_IN_USE: відкрите розміщення.")
        if self.model is Pasture and self.session.scalar(select(WaterPoint.id).where(
            WaterPoint.farm_id == self.farm_id, WaterPoint.pasture_id == record_id,
            WaterPoint.archived_at.is_(None),
        ).limit(1)):
            raise ConflictError("OBJECT_IN_USE: активна поїлка.")
        now = datetime.now(timezone.utc)
        if self.model is Inspection:
            photos = self.session.scalars(select(Photo).where(
                Photo.farm_id == self.farm_id, Photo.inspection_id == row.id, Photo.deleted_at.is_(None)))
            for photo in photos:
                photo.deleted_at, photo.updated_at = now, now
                photo.version += 1
                record_change(self.session, farm, "photo", photo, self.actor, deleted=True)
        field = "deleted_at" if self.model in {Inspection, Photo} else "archived_at"
        setattr(row, field, now)
        if self.model is Station:
            row.is_active = False
            row.deactivated_at = row.deactivated_at or now
        row.updated_at, row.version = now, row.version + 1
        record_change(self.session, farm, RESOURCE_TYPES[self.model], row, self.actor, deleted=True)
        self.session.flush()


class DeploymentRepository:
    def __init__(self, session, farm_id, actor_user_id=None):
        self.session, self.farm_id, self.actor = session, farm_id, actor_user_id

    def create(self, *, station_id, pasture_id, starts_at, water_point_id=None, id=None):
        farm = lock_farm(self.session, self.farm_id)
        station = Repository(self.session, Station, self.farm_id).get(station_id)
        if station.deactivated_at is not None or station.key_revoked_at is not None:
            raise ValueError("Деактивовану станцію не можна розміщувати знову.")
        Repository(self.session, Pasture, self.farm_id).get(pasture_id)
        if water_point_id is not None:
            Repository(self.session, WaterPoint, self.farm_id).get(water_point_id)
        starts_at = aware_utc(starts_at)
        if starts_at > datetime.now(timezone.utc):
            raise ValueError("Розміщення не починається у майбутньому.")
        values = dict(farm_id=self.farm_id, station_id=station_id, pasture_id=pasture_id,
                      water_point_id=water_point_id, starts_at=starts_at)
        if id is not None:
            values["id"] = id
        row = StationDeployment(**values)
        self.session.add(row)
        self.session.flush()  # FK та EXCLUDE залишаються остаточним захистом.
        record_change(self.session, farm, "station_deployment", row, self.actor)
        self.session.flush()
        return row

    def close(self, deployment_id, *, ends_at, expected_version):
        farm = lock_farm(self.session, self.farm_id)
        row = self.session.scalar(select(StationDeployment).where(
            StationDeployment.id == deployment_id, StationDeployment.farm_id == self.farm_id,
        ).execution_options(populate_existing=True))
        if row is None:
            raise RecordNotFound("Розміщення не знайдено.")
        if row.version != expected_version or row.ends_at is not None:
            raise ConflictError("VERSION_CONFLICT або розміщення вже закрито.")
        ends_at = aware_utc(ends_at)
        if not row.starts_at < ends_at <= datetime.now(timezone.utc):
            raise ValueError("Некоректний час закриття.")
        if self.session.scalar(select(Measurement.id).where(
            Measurement.farm_id == self.farm_id, Measurement.deployment_id == row.id,
            Measurement.measured_at >= ends_at,
        ).limit(1)):
            raise ConflictError("Закриття виключає збережені виміри.")
        row.ends_at, row.updated_at, row.version = ends_at, datetime.now(timezone.utc), row.version + 1
        self.session.flush()
        record_change(self.session, farm, "station_deployment", row, self.actor)
        self.session.flush()
        return row


class MeasurementRepository:
    """Пакет атомарний у зовнішній транзакції; перевірка підписів до duplicate.

    direct_station_id — ідентичність із майбутнього автентифікатора токена.
    Цей модуль не приймає HTTP-запити та не є заміною автентифікації.
    """
    def __init__(self, session, farm_id):
        self.session, self.farm_id = session, farm_id

    def insert_batch(self, station_id, rows, *, direct_station_id=None, user_id=None, recovery_mode=False):
        if not rows or len(rows) > 500:
            raise ValueError("Пакет повинен містити 1..500 вимірів.")
        farm = lock_farm(self.session, self.farm_id)
        station = self.session.scalar(select(Station).where(
            Station.id == station_id, Station.farm_id == self.farm_id,
        ).execution_options(populate_existing=True))
        if station is None:
            raise RecordNotFound("Станцію не знайдено.")
        if (direct_station_id is None) == (user_id is None):
            raise ValueError("Потрібен рівно один автентифікований суб'єкт.")
        if direct_station_id is not None and (direct_station_id != station.id or recovery_mode):
            raise PermissionError("Неприпустима ідентичність прямого каналу.")
        member = None
        if user_id is not None:
            member = self.session.scalar(select(FarmMembership).join(User).where(
                FarmMembership.farm_id == self.farm_id, FarmMembership.user_id == user_id,
                FarmMembership.is_active.is_(True), User.is_active.is_(True),
            ).execution_options(populate_existing=True))
            if member is None:
                raise PermissionError("Немає чинного членства.")
        if station.key_revoked_at is not None:
            raise PermissionError("STATION_KEY_REVOKED")
        if not station.is_active or station.archived_at is not None:
            if station.deactivated_at is None:
                raise PermissionError("STATION_NOT_PROVISIONED")
            if not recovery_mode or member is None or member.role != "admin":
                raise PermissionError("STATION_DISABLED: потрібен admin recovery.")
        elif recovery_mode:
            raise ValueError("Recovery застосовується лише до деактивованого джерела.")
        staged, seen_id, seen_key = [], {}, {}
        duplicates = 0
        now = datetime.now(timezone.utc)
        allowed = {"id", "deployment_id", "boot_id", "sample_seq", "metric_code", "value",
                   "measured_at", "quality", "time_quality", "signature"}
        for row in rows:
            if set(row) != allowed:
                raise ValueError("Невідомі або відсутні поля виміру.")
            payload = canonical_measurement(self.farm_id, station_id, row)
            verify_measurement(station.public_key, row["signature"], payload)
            at = aware_utc(row["measured_at"])
            deployment = self.session.scalar(select(StationDeployment).where(
                StationDeployment.id == row["deployment_id"], StationDeployment.farm_id == self.farm_id,
                StationDeployment.station_id == station_id,
            ).execution_options(populate_existing=True))
            if deployment is None:
                raise RecordNotFound("Історичне розміщення не знайдено.")
            if at < deployment.starts_at or (deployment.ends_at is not None and at >= deployment.ends_at):
                raise ValueError("DEPLOYMENT_TIME_MISMATCH")
            if recovery_mode and at >= station.deactivated_at:
                raise ValueError("RECOVERY_TIME_MISMATCH")
            if at > now + timedelta(minutes=5):
                raise ValueError("Час виміру надто далеко у майбутньому.")
            if row["metric_code"] == "water_level_pct" and deployment.water_point_id is None:
                raise ValueError("Вимір рівня води потребує поїлки.")
            key = (row["boot_id"], row["sample_seq"], row["metric_code"])
            existing_id = self.session.get(Measurement, row["id"])
            if existing_id is not None and existing_id.farm_id != self.farm_id:
                raise RecordNotFound("Вимір не знайдено у господарстві.")
            existing_key = self.session.scalar(select(Measurement).where(
                Measurement.station_id == station_id, Measurement.boot_id == row["boot_id"],
                Measurement.sample_seq == row["sample_seq"], Measurement.metric_code == row["metric_code"],
            ))
            previous = seen_id.get(row["id"]) or seen_key.get(key)
            if previous is not None:
                if previous != (payload, row["signature"]):
                    raise ConflictError("MEASUREMENT_CONFLICT")
                duplicates += 1
                continue
            existing = existing_id if existing_id is not None else existing_key
            if existing is not None:
                data = {k: getattr(existing, k) for k in allowed}
                if (existing.farm_id != self.farm_id or existing.station_id != station_id
                    or canonical_measurement(self.farm_id, station_id, data) != payload
                    or existing.signature != row["signature"]):
                    raise ConflictError("MEASUREMENT_CONFLICT")
                duplicates += 1
            else:
                staged.append(row)
            seen_id[row["id"]] = seen_key[key] = (payload, row["signature"])
        revision = next_revision(farm) if staged else None
        for values in staged:
            self.session.add(Measurement(
                farm_id=self.farm_id, station_id=station_id, ingest_revision=revision,
                transport="direct" if user_id is None else "ble_relay", submitted_by=user_id,
                **values,
            ))
        self.session.flush()
        return {"accepted": len(staged), "duplicates": duplicates, "ingest_revision": revision}

    def history(self, station_id, *, from_time, to_time, metric_code=None, limit=100):
        start, end = aware_utc(from_time), aware_utc(to_time)
        if not start < end or end-start > timedelta(days=31) or not 1 <= limit <= 500:
            raise ValueError("Інтервал 0..31 доба та limit 1..500 обов'язкові.")
        query = select(Measurement).where(
            Measurement.farm_id == self.farm_id, Measurement.station_id == station_id,
            Measurement.measured_at >= start, Measurement.measured_at < end,
        )
        if metric_code is not None:
            query = query.where(Measurement.metric_code == metric_code)
        return list(self.session.scalars(query.order_by(Measurement.measured_at, Measurement.id).limit(limit)))

    def sync_page(self, *, after_revision, until_revision, after_position=None, limit=500):
        current = self.session.scalar(select(Farm.sync_revision).where(Farm.id == self.farm_id))
        if current is None:
            raise RecordNotFound("Господарство не знайдено.")
        if not 0 <= after_revision <= until_revision <= current or not 1 <= limit <= 500:
            raise ValueError("Некоректна межа синхронізації.")
        query = select(Measurement).where(
            Measurement.farm_id == self.farm_id,
            Measurement.ingest_revision > after_revision,
            Measurement.ingest_revision <= until_revision,
        )
        if after_position is not None:
            query = query.where(tuple_(Measurement.ingest_revision, Measurement.id) > after_position)
        items = list(self.session.scalars(query.order_by(Measurement.ingest_revision, Measurement.id).limit(limit+1)))
        more = len(items) > limit
        items = items[:limit]
        position = (items[-1].ingest_revision, items[-1].id) if more else None
        return items, position  # лише None дозволяє завершити until_revision
