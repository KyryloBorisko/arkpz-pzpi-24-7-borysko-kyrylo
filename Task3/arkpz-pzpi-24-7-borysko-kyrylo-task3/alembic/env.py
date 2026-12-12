"""Одна історія Alembic: незмінна 0001 Task2 → розширення 0002–0004 Task3."""
from alembic import context
from sqlalchemy import text
from pasture_db.base import comparison_metadata
from pasture_db.database import make_engine
from pasture_lab3 import models  # реєстрація додаткових моделей Task3
from pasture_lab3.config import configured_url, require_lab3_url
from pasture_lab3.core_reference import check_core

check_core()
target_metadata = comparison_metadata()


def migrate(connection):
    require_lab3_url(connection.engine.url)
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True,
                      compare_server_default=True, version_table_schema="public", include_schemas=False)
    with context.begin_transaction():
        connection.execute(text("SET LOCAL timezone TO 'UTC'"))
        connection.execute(text("SET LOCAL search_path TO public"))
        context.run_migrations()


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=target_metadata,
                      literal_binds=True, dialect_opts={"paramstyle":"named"})
    with context.begin_transaction():
        context.run_migrations()
else:
    provided = context.config.attributes.get("connection")
    if provided is not None:
        migrate(provided)
    else:
        engine = make_engine(configured_url("MIGRATION_DATABASE_URL"))
        try:
            with engine.connect() as connection:
                migrate(connection)
        finally:
            engine.dispose()
