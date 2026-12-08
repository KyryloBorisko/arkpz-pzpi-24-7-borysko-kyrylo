"""Alembic використовує змінні оточення, а не пароль у конфігурації."""
from alembic import context
from sqlalchemy import text

from pasture_db.base import comparison_metadata
from pasture_db import models  # noqa: F401: реєстрація 15 таблиць
from pasture_db.config import database_url
from pasture_db.database import make_engine

target_metadata = comparison_metadata()


def run_migrations_offline():
    # Генерація SQL не встановлює розширення та не перевіряє права.
    context.configure(
        dialect_name="postgresql", target_metadata=target_metadata,
        literal_binds=True, include_schemas=False, version_table_schema="public",
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def migrate(connection):
    context.configure(
        connection=connection, target_metadata=target_metadata,
        compare_type=True, compare_server_default=True,
        include_schemas=False, version_table_schema="public",
    )
    with context.begin_transaction():
        connection.execute(text("SET LOCAL timezone TO 'UTC'"))
        connection.execute(text("SET LOCAL search_path TO public"))
        context.run_migrations()


def run_migrations_online():
    # Передане з'єднання застосовується тестами, не підмінюється DATABASE_URL.
    provided = context.config.attributes.get("connection")
    if provided is not None:
        migrate(provided)
        return
    engine = make_engine(database_url("MIGRATION_DATABASE_URL"))
    try:
        with engine.connect() as connection:
            migrate(connection)
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
