"""Фабрика FastAPI; БД не мігрується й користувачі не створюються при startup."""
from contextlib import asynccontextmanager
from uuid import uuid4
import re

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from starlette.exceptions import HTTPException
from sqlalchemy.exc import IntegrityError, DBAPIError

from .api.routes import router
from .api.field_routes import router as field_router
from .api.sync_routes import router as sync_router
from .photo_storage import LocalPhotoStore, MAX_PHOTO_BYTES
from .api_errors import ApiError, error_response
from .database import Database
from .repositories import ConflictError, RecordNotFound
from .web_config import WebSettings


class BoundaryMiddleware:
    """TLS, граничний розмір тіла та request ID без логування секретів."""
    def __init__(self, app, allow_insecure_http=False):
        self.app, self.allow_http = app, allow_insecure_http

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        scope.setdefault("state", {})["request_id"] = str(uuid4())
        request = Request(scope)

        async def safe_send(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                if not any(k.lower() == b"cache-control" for k, _ in headers):
                    headers.append((b"cache-control", b"no-store"))
                headers.extend([
                    (b"x-request-id", scope["state"]["request_id"].encode("ascii")),
                    (b"x-content-type-options", b"nosniff"),
                ])
            await send(message)

        async def reject(status, code, message):
            await error_response(request, ApiError(status, code, message))(scope, receive, safe_send)

        if scope["path"].startswith("/api/") and scope["scheme"] != "https" and not self.allow_http:
            return await reject(400, "HTTPS_REQUIRED", "Для API потрібне захищене HTTPS-з'єднання.")
        if scope["method"] in {"POST", "PATCH", "PUT"}:
            headers = dict(scope["headers"])
            kind = headers.get(b"content-type", b"").decode("latin1").split(";", 1)[0].strip().lower()
            wanted = "application/x-www-form-urlencoded" if scope["path"] == "/api/v1/auth/token" else "application/json"
            photo_upload = scope["method"] == "PUT" and re.fullmatch(r"/api/v1/farms/[^/]+/photos/[^/]+/content", scope["path"]) is not None
            allowed = {"image/jpeg", "image/png"} if photo_upload else {wanted}
            if scope["path"].startswith("/api/") and kind not in allowed:
                return await reject(415, "UNSUPPORTED_MEDIA_TYPE", "Непідтримуваний Content-Type.")
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body.extend(message.get("body", b""))
                if len(body) > (MAX_PHOTO_BYTES if photo_upload else 1048576):
                    return await reject(413, "PAYLOAD_TOO_LARGE", "Тіло запиту перевищує дозволений розмір.")
                if not message.get("more_body", False):
                    break
            try:
                if not photo_upload:
                    body.decode("utf-8")
            except UnicodeDecodeError:
                return await reject(422, "VALIDATION_ERROR", "Тіло запиту має бути UTF-8.")
            sent = False

            async def buffered_receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}
                return await receive()
            return await self.app(scope, buffered_receive, safe_send)
        return await self.app(scope, receive, safe_send)


def create_app(settings: WebSettings | None = None, database=None) -> FastAPI:
    settings = settings or WebSettings.from_env()
    owned = database is None
    db = database if database is not None else Database()

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            if owned:
                db.close()

    app = FastAPI(title="Моніторинг пасовищ: REST API", version="0.6.0", lifespan=lifespan,
                  description="ЛБ №2: усі 47 операцій, включно з серверною offline-синхронізацією. Android-клієнт і функції ЛБ №3 не реалізовані.")
    app.state.database, app.state.settings = db, settings
    app.state.photos = LocalPhotoStore(settings.photo_storage_root)
    app.add_middleware(BoundaryMiddleware, allow_insecure_http=settings.allow_insecure_http)
    app.include_router(router)
    app.include_router(field_router)
    app.include_router(sync_router)

    @app.exception_handler(ApiError)
    async def api_error(request, exc):
        return error_response(request, exc)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        details = {"fields": [{"location": list(e["loc"]), "message": e["msg"], "type": e["type"]}
                              for e in exc.errors()]}
        return error_response(request, ApiError(422, "VALIDATION_ERROR", "Перевірте поля запиту.", details))

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        return error_response(request, ApiError(exc.status_code, code, "Запит неможливо виконати."))

    @app.exception_handler(RecordNotFound)
    async def missing(request, exc):
        return error_response(request, ApiError(404, "NOT_FOUND", "Об'єкт не знайдено."))

    @app.exception_handler(ConflictError)
    async def conflict(request, exc):
        code = "MEASUREMENT_CONFLICT" if str(exc).startswith("MEASUREMENT_CONFLICT") else "OBJECT_IN_USE" if str(exc).startswith("OBJECT_IN_USE") else "RESOURCE_CONFLICT"
        return error_response(request, ApiError(409, code, "Дані конфліктують із поточним станом."))

    @app.exception_handler(PermissionError)
    async def forbidden(request, exc):
        code = str(exc).split(":", 1)[0]
        if code not in {"STATION_DISABLED", "STATION_NOT_PROVISIONED", "STATION_KEY_REVOKED"}:
            code = "FORBIDDEN"
        return error_response(request, ApiError(403, code, "Дію не дозволено для поточного суб'єкта/джерела."))

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        code = str(exc).split(":", 1)[0]
        if code not in {"INVALID_MEASUREMENT_SIGNATURE", "DEPLOYMENT_TIME_MISMATCH", "RECOVERY_TIME_MISMATCH"}:
            code = "VALIDATION_ERROR"
        return error_response(request, ApiError(422, code, "Дані несумісні з поточним станом або протоколом."))

    @app.exception_handler(IntegrityError)
    async def integrity_error(request, exc):
        state = getattr(exc.orig, "sqlstate", None)
        if state == "23505":
            name = getattr(getattr(exc.orig, "diag", None), "constraint_name", "") or ""
            code = "CODE_EXISTS" if "_code" in name or "hardware_uid" in name else "RESOURCE_CONFLICT"
            error = ApiError(409, code, "Унікальне значення вже використане.")
        elif state == "23P01":
            error = ApiError(409, "DEPLOYMENT_OVERLAP", "Інтервали розміщення станції перетинаються.")
        elif state in {"23503", "23514", "23502", "22003"}:
            error = ApiError(422, "VALIDATION_ERROR", "Порушено зв'язок або обмеження даних.")
        else:
            error = ApiError(500, "INTERNAL_ERROR", "Внутрішня помилка зберігання.")
        return error_response(request, error)

    @app.exception_handler(DBAPIError)
    async def unavailable(request, exc):
        return error_response(request, ApiError(503, "STORAGE_UNAVAILABLE", "База даних тимчасово недоступна."))

    @app.exception_handler(ResponseValidationError)
    @app.exception_handler(Exception)
    async def internal(request, exc):
        return error_response(request, ApiError(500, "INTERNAL_ERROR", "Внутрішня помилка сервера."))

    return app
