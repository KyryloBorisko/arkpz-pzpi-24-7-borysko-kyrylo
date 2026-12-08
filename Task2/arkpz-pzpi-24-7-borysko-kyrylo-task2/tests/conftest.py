"""Інтеграційні тести працюють лише з явно дозволеною окремою БД."""
from pathlib import Path
import os

import pytest
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pasture_db.config import database_url
from pasture_db.database import make_engine
from pasture_db.models import Base

ROOT = Path(__file__).resolve().parents[1]


def migrate(connection, target, *, downgrade=False):
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["connection"] = connection
    (command.downgrade if downgrade else command.upgrade)(config, target)


@pytest.fixture(scope="session")
def pg_engine():
    load_dotenv(ROOT / ".env", override=False)
    if not os.environ.get("TEST_DATABASE_URL"):
        pytest.skip("TEST_DATABASE_URL не задано: реальні PostgreSQL-перевірки не виконані.")
    if os.environ.get("ALLOW_TEST_DATABASE_RESET") != "1":
        pytest.fail("Потрібно ALLOW_TEST_DATABASE_RESET=1 для окремої порожньої тестової БД.")
    url = database_url("TEST_DATABASE_URL", load_env=False)
    if not url.database.endswith("_test"):
        pytest.fail("Назва тестової БД повинна закінчуватися на _test.")
    for key in ("DATABASE_URL", "MIGRATION_DATABASE_URL"):
        if os.environ.get(key):
            other = make_url(os.environ[key])
            if (other.host, other.port or 5432, other.database) == (url.host, url.port or 5432, url.database):
                pytest.fail("Тестова БД не може бути основною або міграційною БД застосунку.")
    engine = make_engine(url)
    try:
        with engine.connect() as connection:
            actual = set(inspect(connection).get_table_names(schema="public"))
            expected = {t.name for t in Base.metadata.tables.values()} | {"alembic_version"}
            if actual - expected:
                pytest.fail("Тестова БД містить сторонні таблиці; скидання заборонено.")
            connection.rollback()
            with connection.begin():
                migrate(connection, "head")
    except SQLAlchemyError:
        engine.dispose()
        pytest.fail("TEST_DATABASE_URL задано, але PostgreSQL недоступний/немає прав; перевірка БД НЕ пройшла.")
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def session(pg_engine):
    with pg_engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False) as session:
            try:
                yield session
            finally:
                session.rollback()
                transaction.rollback()
