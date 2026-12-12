"""Єдиний застосунок Task3 повторно використовує всі 47 маршрутів Task2."""
from contextlib import asynccontextmanager
import os
from pasture_db.app import create_app as core_create_app
from pasture_db.api.dependencies import current_user as core_current_user
from pasture_db.database import Database
from pasture_db.web_config import WebSettings
from pasture_db.config import ConfigurationError
from .config import configured_url, require_lab3_url
from .core_reference import check_core
from .dependencies import current_user
from .analytics.routes import router as analytics_router
from .planning.routes import router as planning_router
from .llm.routes import router as llm_router
from .llm.config import LLMSettings
from .llm.providers import MockProvider, OpenAICompatibleProvider
from .admin.routes import router as admin_router
from .operations.routes import router as operations_router
from .operations.files import OpsConfig, OperationError


def create_app(settings=None, database=None, *, llm_settings=None, llm_provider=None, ops_config=None):
    check_core()
    if settings is None:
        # WebSettings Task2 вимагає приватне сховище поза Task3/Git; не підставляємо Task2/photos.
        from .config import load_local_env
        load_local_env()
        if not os.environ.get("PHOTO_STORAGE_ROOT"):
            raise ConfigurationError("Задайте PHOTO_STORAGE_ROOT поза репозиторієм для Task3.")
        settings = WebSettings.from_env()
    config = llm_settings if llm_settings is not None else LLMSettings.from_env()
    operations = ops_config if ops_config is not None else OpsConfig.from_env()
    owned = database is None
    db = Database(configured_url()) if owned else database
    require_lab3_url(db.engine.url)
    try:
        app = core_create_app(settings=settings, database=db)
    except Exception:
        if owned:
            db.close()
        raise
    core_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        try:
            async with core_lifespan(app):
                yield
        finally:
            if owned:
                db.close()

    app.router.lifespan_context = lifespan
    app.dependency_overrides[core_current_user] = current_user
    app.include_router(analytics_router)
    app.include_router(planning_router)
    app.include_router(llm_router)
    app.include_router(admin_router)
    app.include_router(operations_router)
    app.state.ops_config = operations
    from .web.routes import install as install_web
    install_web(app)
    from pasture_db.api_errors import ApiError, error_response
    @app.exception_handler(OperationError)
    async def operations_error(request, error):
        return error_response(request, ApiError(503, 'OPERATIONS_FAILED', 'Експлуатаційна операція недоступна.', {'reason': str(error)}))
    app.state.llm_settings = config
    app.state.llm_provider = llm_provider if llm_provider is not None else (
        MockProvider() if config.provider == 'mock' else
        OpenAICompatibleProvider(config) if config.provider == 'openai-compatible' else None)
    app.title = "Pasture Monitor — ЛБ №3"
    app.version = "0.6.0"
    app.description = "91 REST-операція збережена. Серверний HTML-клієнт: /login, захищений огляд / та адміністрування /admin; карта /map, станції /stations, огляди /inspections. B38–B44: експлуатаційні функції; restore/install тільки локальна CLI."
    return app
