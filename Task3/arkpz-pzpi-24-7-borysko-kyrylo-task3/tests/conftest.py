"""Лише нова порожня pasture_lab3_test; робочі БД не очищуються."""
from pathlib import Path
from types import SimpleNamespace
import os
import secrets
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from pasture_db.database import make_engine
from pasture_db.models import User, Farm, FarmMembership
from pasture_db.security import hash_password
from pasture_db.web_config import WebSettings
from pasture_lab3.config import require_lab3_url
from pasture_lab3.models import SystemRoleAssignment

ROOT = Path(__file__).resolve().parents[1]


def migrate(connection, target="head", *, downgrade=False):
    config=Config(str(ROOT/'alembic.ini'))
    config.attributes['connection']=connection
    (command.downgrade if downgrade else command.upgrade)(config,target)


@pytest.fixture(scope="session")
def engine():
    raw=os.environ.get('TEST_DATABASE_URL')
    if not raw:
        pytest.skip('TEST_DATABASE_URL не задано: PostgreSQL-перевірки не виконані.')
    if os.environ.get('ALLOW_LAB3_TEST_DATABASE')!='1':
        pytest.fail('Потрібно ALLOW_LAB3_TEST_DATABASE=1 лише для порожньої окремої БД.')
    url=require_lab3_url(make_url(raw))
    if url.database!='pasture_lab3_test':
        pytest.fail('Тести дозволяють лише pasture_lab3_test.')
    for key in ('DATABASE_URL','MIGRATION_DATABASE_URL'):
        if os.environ.get(key):
            other=make_url(os.environ[key])
            if (other.host,other.port or 5432,other.database)==(url.host,url.port or 5432,url.database):
                pytest.fail('TEST_DATABASE_URL не може вказувати на робочу/міграційну БД.')
    eng=make_engine(url)
    try:
        with eng.connect() as connection:
            if inspect(connection).get_table_names(schema='public'):
                pytest.fail('Потрібна нова порожня тестова БД. Наявні таблиці/дані не видаляються.')
            connection.rollback()
            with connection.begin(): migrate(connection)
        yield eng
    finally:
        eng.dispose()


@pytest.fixture
def database(engine):
    with engine.connect() as connection:
        tx=connection.begin()
        sessions=sessionmaker(bind=connection,join_transaction_mode='create_savepoint',expire_on_commit=False)
        db=SimpleNamespace(engine=engine,sessions=sessions,transaction=sessions.begin)
        try: yield db
        finally: tx.rollback()


@pytest.fixture
def session(database):
    with database.sessions.begin() as s: yield s


@pytest.fixture
def settings(tmp_path):
    return WebSettings(secrets.token_urlsafe(48),photo_storage_root=tmp_path/'private-photos')


@pytest.fixture
def accounts(database):
    password=secrets.token_urlsafe(24)
    with database.sessions.begin() as s:
        users=[User(email=f'{uuid4()}@example.invalid',display_name=n,password_hash=hash_password(password))
               for n in ('Оператор','Адміністратор господарства','Працівник','Чужий')]
        farms=[Farm(name='Навчальне господарство'),Farm(name='Інше господарство')]
        s.add_all(users+farms); s.flush()
        s.add(SystemRoleAssignment(user_id=users[0].id,role='operator'))
        s.add_all([FarmMembership(farm_id=farms[0].id,user_id=users[1].id,role='admin'),
                   FarmMembership(farm_id=farms[0].id,user_id=users[2].id,role='worker'),
                   FarmMembership(farm_id=farms[1].id,user_id=users[3].id,role='admin')])
        s.flush()
        return SimpleNamespace(operator=users[0],admin=users[1],worker=users[2],outsider=users[3],
                               farm=farms[0],other_farm=farms[1],password=password)
