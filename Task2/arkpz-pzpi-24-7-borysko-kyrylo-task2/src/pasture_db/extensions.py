"""Перевірка btree_gist без послаблення EXCLUDE та витоку DSN."""
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


class ExtensionSetupError(RuntimeError):
    """Помилка передумови міграції, яку повинен побачити оператор."""


def extension_error(sqlstate: str | None) -> str:
    if sqlstate == "42501":
        return (
            "EXTENSION_PERMISSION_DENIED: немає прав установити btree_gist. "
            "Адміністратор БД має попередньо встановити розширення у public "
            "або надати потрібні права ролі міграції; потім повторіть upgrade."
        )
    if sqlstate in {"0A000", "58P01"}:
        return (
            "EXTENSION_UNAVAILABLE: сервер не має файлів btree_gist. "
            "Установіть пакет розширень PostgreSQL на сервері й повторіть upgrade."
        )
    return "EXTENSION_SETUP_FAILED: не вдалося налаштувати btree_gist; перевірте серверний журнал БД."


def ensure_btree_gist(connection) -> None:
    if connection.dialect.name != "postgresql":
        raise ExtensionSetupError("POSTGRESQL_REQUIRED: SQLite не підтримує цю схему.")
    schema = connection.execute(text(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n "
        "ON n.oid=e.extnamespace WHERE e.extname='btree_gist'"
    )).scalar_one_or_none()
    if schema is None:
        available = connection.execute(text(
            "SELECT EXISTS(SELECT 1 FROM pg_available_extensions WHERE name='btree_gist')"
        )).scalar_one()
        if not available:
            raise ExtensionSetupError(extension_error("58P01"))
        try:
            # SAVEPOINT потрібен для зрозумілої діагностики після помилки PostgreSQL.
            with connection.begin_nested():
                connection.execute(text("CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public"))
        except DBAPIError as exc:
            raise ExtensionSetupError(extension_error(getattr(exc.orig, "sqlstate", None))) from None
        schema = connection.execute(text(
            "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n "
            "ON n.oid=e.extnamespace WHERE e.extname='btree_gist'"
        )).scalar_one()
    if schema != "public":
        raise ExtensionSetupError(
            "EXTENSION_SCHEMA_MISMATCH: btree_gist має бути у public. "
            "Зверніться до адміністратора; автоматичне перенесення не виконується."
        )
    uuid_gist = connection.execute(text(
        "SELECT EXISTS(SELECT 1 FROM pg_opclass c "
        "JOIN pg_namespace n ON n.oid=c.opcnamespace "
        "JOIN pg_am a ON a.oid=c.opcmethod "
        "WHERE n.nspname='public' AND a.amname='gist' AND c.opcintype='uuid'::regtype)"
    )).scalar_one()
    if not uuid_gist:
        raise ExtensionSetupError("EXTENSION_INCOMPLETE: відсутній GiST-клас UUID у public.")
