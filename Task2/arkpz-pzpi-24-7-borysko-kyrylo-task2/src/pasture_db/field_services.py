"""Сценарії оглядів, ручних проблем та приватних фотографій."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import hashlib

from .api_errors import ApiError
from .models import Inspection, Photo, Issue, IssueEvent, Pasture, WaterPoint, Station
from .repositories import Repository
from .http_repositories import ReadRepository
from .field_repositories import FieldRepository
from . import field_schemas as s
from .photo_storage import MAX_PHOTO_BYTES, validate_image
from .services import QueryService

READ = {Inspection: s.InspectionRead, Photo: s.PhotoRead, Issue: s.IssueRead, IssueEvent: s.EventRead}


class FieldService:
    def __init__(self, session, access, *, settings=None, storage=None):
        self.session, self.access, self.settings, self.storage = session, access, settings, storage
        self.read = ReadRepository(session)
        self.fields = FieldRepository(session, access.farm_id)

    def repo(self, model):
        return Repository(self.session, model, self.access.farm_id, self.access.user_id)

    def get(self, model, record_id, *, deleted=False):
        return self.repo(model).get(record_id, include_archived=deleted)

    def owner(self, row):
        owner = getattr(row, "author_id", None) or getattr(row, "reported_by", None) or getattr(row, "uploaded_by", None)
        if self.access.role != "admin" and owner != self.access.user_id:
            raise ApiError(403, "FORBIDDEN", "Потрібен автор запису або admin.")

    @staticmethod
    def version(row, version):
        if row.version != version:
            raise ApiError(412, "VERSION_CONFLICT", "Версія запису змінилася.", {"current_version": row.version})

    @staticmethod
    def not_future(moment):
        if moment > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ApiError(422, "VALIDATION_ERROR", "Час події випереджає сервер більше ніж на 5 хвилин.")

    def replay(self, model, values):
        row = self.read.global_id(model, values["id"])
        if row is None:
            return None
        if row.farm_id != self.access.farm_id:
            raise ApiError(404, "NOT_FOUND", "Об'єкт не знайдено.")
        self.owner(row)
        if self.repo(model)._is_deleted(row) or any(getattr(row, k) != value for k, value in values.items()):
            raise ApiError(409, "RESOURCE_CONFLICT", "UUID уже має інший стан або вміст.")
        return row

    def create_inspection(self, payload):
        values = payload.model_dump()
        row = self.replay(Inspection, values)
        if row:
            return s.InspectionRead.model_validate(row), False
        self.not_future(payload.occurred_at)
        self.get(Pasture, payload.pasture_id)
        if payload.water_point_id:
            water = self.get(WaterPoint, payload.water_point_id)
            if water.pasture_id != payload.pasture_id:
                raise ApiError(422, "VALIDATION_ERROR", "Поїлка належить іншому пасовищу.")
        return s.InspectionRead.model_validate(self.repo(Inspection).create(**values)), True

    def update_inspection(self, record_id, payload, version):
        row = self.get(Inspection, record_id)
        self.owner(row)
        self.version(row, version)
        values = payload.model_dump(exclude_unset=True)
        if (values.get("latitude", row.latitude) is None) != (values.get("longitude", row.longitude) is None):
            raise ApiError(422, "VALIDATION_ERROR", "Результуючі координати мають бути парою.")
        return s.InspectionRead.model_validate(self.repo(Inspection).update(record_id, expected_version=version, **values))

    def delete(self, model, record_id, version):
        row = self.get(model, record_id, deleted=True)
        if model is Photo:
            self.photo_owner(row)
        else:
            self.owner(row)
        if not self.repo(model)._is_deleted(row):
            self.version(row, version)
        self.repo(model).archive(record_id, expected_version=version)

    def photo(self, record_id, *, deleted=False):
        row = self.get(Photo, record_id, deleted=deleted)
        self.get(Inspection, row.inspection_id, deleted=deleted)
        return row

    def photo_owner(self, row):
        inspection = self.get(Inspection, row.inspection_id, deleted=True)
        if self.access.role != "admin" and self.access.user_id not in {inspection.author_id, row.uploaded_by}:
            raise ApiError(403, "FORBIDDEN", "Потрібен автор огляду/фото або admin.")

    def create_photo(self, inspection_id, payload):
        self.owner(self.get(Inspection, inspection_id))
        if payload.size_bytes > MAX_PHOTO_BYTES:
            raise ApiError(413, "PAYLOAD_TOO_LARGE", "Фото перевищує 10 MiB.")
        values = {**payload.model_dump(), "inspection_id": inspection_id}
        row = self.replay(Photo, values)
        if row:
            return s.PhotoRead.model_validate(row), False
        if payload.captured_at:
            self.not_future(payload.captured_at)
        row = self.repo(Photo).create(**values, storage_key=uuid4().hex+".bin")
        return s.PhotoRead.model_validate(row), True

    def upload(self, photo_id, body, mime):
        row = self.photo(photo_id, deleted=True)
        self.photo_owner(row)
        inspection = self.get(Inspection, row.inspection_id, deleted=True)
        if row.deleted_at or inspection.deleted_at:
            raise ApiError(409, "RESOURCE_CONFLICT", "Фото або огляд уже вилучено.")
        if len(body) > MAX_PHOTO_BYTES:
            raise ApiError(413, "PAYLOAD_TOO_LARGE", "Фото перевищує 10 MiB.")
        if mime != row.mime_type:
            raise ApiError(415, "PHOTO_MIME_MISMATCH", "Content-Type не збігається з метаданими.")
        if len(body) != row.size_bytes or hashlib.sha256(body).hexdigest() != row.sha256:
            raise ApiError(409, "PHOTO_CONTENT_CONFLICT", "Розмір або SHA-256 не збігається з метаданими.")
        validate_image(body, mime)
        self.storage.publish(row.storage_key, body)
        if row.upload_state != "ready":
            row = self.repo(Photo).update(row.id, expected_version=row.version, upload_state="ready")
        return s.PhotoRead.model_validate(row)

    def content(self, photo_id):
        row = self.photo(photo_id)
        if row.upload_state != "ready":
            raise ApiError(409, "PHOTO_NOT_READY", "Файл ще не завантажено.")
        return self.storage.read(row.storage_key, row.size_bytes, row.sha256), row.mime_type, row.version

    def create_issue(self, payload):
        values = payload.model_dump()
        row = self.replay(Issue, values)
        if row:
            if row.status != "open":
                raise ApiError(409, "RESOURCE_CONFLICT", "Стан проблеми вже змінено.")
            return s.IssueRead.model_validate(row), False
        self.not_future(payload.opened_at)
        for model, key in ((Pasture, "pasture_id"), (WaterPoint, "water_point_id"), (Station, "station_id")):
            if values[key]:
                self.get(model, values[key])
        if payload.inspection_id:
            inspection = self.get(Inspection, payload.inspection_id)
            if payload.station_id or (payload.water_point_id and payload.water_point_id != inspection.water_point_id) or (payload.pasture_id and payload.pasture_id != inspection.pasture_id):
                raise ApiError(422, "VALIDATION_ERROR", "Огляд не відповідає цілі проблеми.")
        return s.IssueRead.model_validate(self.repo(Issue).create(**values)), True

    def update_issue(self, record_id, payload, version):
        row = self.get(Issue, record_id)
        if {"title", "description"} & payload.model_fields_set:
            self.owner(row)
        self.version(row, version)
        if payload.note and payload.status == row.status:
            raise ApiError(422, "VALIDATION_ERROR", "note має супроводжувати фактичну зміну status.")
        if payload.status == "resolved" and row.opened_at > datetime.now(timezone.utc):
            raise ApiError(422, "VALIDATION_ERROR", "Не можна розв'язати проблему раніше часу її виявлення.")
        values = payload.model_dump(exclude_unset=True, exclude={"note"})
        return s.IssueRead.model_validate(self.repo(Issue).update(record_id, expected_version=version,
            event_note=payload.note, **values))

    def comment(self, issue_id, payload, version):
        issue = self.get(Issue, issue_id)
        old = self.read.global_id(IssueEvent, payload.id)
        if old:
            if old.farm_id != self.access.farm_id or old.issue_id != issue_id:
                raise ApiError(404, "NOT_FOUND", "Подію не знайдено.")
            if old.note != payload.note or old.actor_id != self.access.user_id or old.event_kind != "commented":
                raise ApiError(409, "RESOURCE_CONFLICT", "UUID події вже використаний.")
            return s.EventCreated(**s.EventRead.model_validate(old).model_dump(), issue_version=issue.version), False
        self.version(issue, version)
        event = self.fields.comment(issue, self.access.user_id, id=payload.id, note=payload.note)
        return s.EventCreated(**s.EventRead.model_validate(event).model_dump(), issue_version=issue.version), True

    def page(self, model, params, keys, *, parent_id=None):
        query = QueryService(self.session, self.settings, self.access.user_id, self.access)
        kind = model.__tablename__ + (":" + str(parent_id) if parent_id else "")
        filters = params.model_dump(exclude={"limit", "cursor"})
        if model is Photo:
            self.get(Inspection, parent_id)
            filters["inspection_id"] = parent_id
        if model is IssueEvent:
            self.get(Issue, parent_id)
            filters["issue_id"] = parent_id
        context, resolved, position = query.resolve(kind, params, keys, filters)
        for name, reference in (("pasture_id", Pasture), ("water_point_id", WaterPoint), ("station_id", Station)):
            if resolved.get(name):
                from uuid import UUID
                self.get(reference, UUID(resolved[name]))
        rows = self.fields.page(model, resolved, limit=params.limit+1, position=position)
        more, rows = len(rows) > params.limit, rows[:params.limit]
        time_column = {Inspection: "occurred_at", Issue: "opened_at", IssueEvent: "created_at"}.get(model)
        position = ([getattr(rows[-1], time_column).isoformat(), str(rows[-1].id)] if time_column else [str(rows[-1].id)]) if more else None
        return {"items": [READ[model].model_validate(row) for row in rows],
            "next_cursor": query.next_cursor(context, position) if more else None}
