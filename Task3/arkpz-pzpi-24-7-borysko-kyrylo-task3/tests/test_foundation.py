"""Цільова перевірка моделі, міграцій, дозволів і незмінних REST-контрактів."""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import secrets
import time
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import configure_mappers
from pasture_db.app import create_app as core_create_app
from pasture_db.base import comparison_metadata
from pasture_db.models import User
from pasture_db.security import issue_user_token, new_station_token, station_token_digest
from pasture_db.models import Station
from pasture_db.api_errors import ApiError
from pasture_lab3.app import create_app
from pasture_lab3.cli import main
from pasture_lab3.config import require_lab3_url
from pasture_lab3.core_reference import check_core
from pasture_lab3.models import (Base, NEW_TABLE_NAMES, ALL_EXTENSION_TABLE_NAMES, AuditEvent, UserSecurityState, SystemRoleAssignment,
                                AdminWebSession, SystemSetting, MaintenanceJob)
from pasture_lab3.services import bootstrap_operator, require_operator, revoke_user_tokens
from conftest import ROOT, migrate


def login(client, user, password):
    response=client.post('/api/v1/auth/token',data={'username':user.email,'password':password})
    assert response.status_code==200,response.text
    return response.json()['access_token']


def test_shared_chain_and_fixed_reference():
    core=check_core()
    script=ScriptDirectory.from_config(Config(str(ROOT/'alembic.ini')))
    assert script.get_heads()==['0005_lab3_llm']
    assert script.get_revision('0005_lab3_llm').down_revision=='0004_lab3_inspection_plans'
    assert script.get_revision('0004_lab3_inspection_plans').down_revision=='0003_lab3_analytics'
    assert script.get_revision('0003_lab3_analytics').down_revision=='0002_lab3_foundation'
    assert script.get_revision('0002_lab3_foundation').down_revision=='0001_initial'
    assert Path(script.get_revision('0001_initial').path).resolve()==core/'alembic/versions/0001_initial.py'
    configure_mappers()
    assert len(Base.metadata.tables)==26
    assert len(NEW_TABLE_NAMES)==6


@pytest.mark.parametrize('name',['pasture','postgres','other_test','pasture_lab3_backup'])
def test_guard_rejects_other_databases(name):
    with pytest.raises(ValueError): require_lab3_url(make_url(f'postgresql+psycopg://localhost/{name}'))


def test_live_schema_and_orm_agree(engine):
    with engine.connect() as conn:
        assert len(inspect(conn).get_table_names(schema='public'))==27  # 26 + alembic_version
        context=MigrationContext.configure(conn,opts={'compare_type':True,'compare_server_default':True})
        assert compare_metadata(context,comparison_metadata())==[]
        assert conn.scalar(text('SELECT version_num FROM alembic_version'))=='0005_lab3_llm'
        assert conn.scalar(text("SELECT count(*) FROM pg_extension WHERE extname='btree_gist'"))==1


def test_migration_roundtrip_preserves_original_tables(database):
    with database.engine.connect() as conn:
        tx=conn.begin()
        try:
            core_names=sorted(t.name for t in Base.metadata.tables.values() if t.name not in ALL_EXTENSION_TABLE_NAMES)
            before={n:[(c['name'],str(c['type']),c['nullable']) for c in inspect(conn).get_columns(n)] for n in core_names}
            migrate(conn,'0001_initial',downgrade=True)
            assert set(inspect(conn).get_table_names())==set(core_names)|{'alembic_version'}
            migrate(conn)
            after={n:[(c['name'],str(c['type']),c['nullable']) for c in inspect(conn).get_columns(n)] for n in core_names}
            assert before==after
            migrate(conn,'base',downgrade=True)
            assert inspect(conn).get_table_names()==['alembic_version']
            migrate(conn)
            assert len(inspect(conn).get_table_names())==27
        finally: tx.rollback()


def test_bootstrap_idempotent_and_no_second_operator(session):
    password=secrets.token_urlsafe(20)
    email=f'{uuid4()}@example.invalid'
    user,created=bootstrap_operator(session,email=email,display_name='Оператор',password=password)
    assert created
    assert user.password_hash!=password
    assert require_operator(session,user.id).role=='operator'
    same,created=bootstrap_operator(session,email=email)
    assert not created and same.id==user.id
    with pytest.raises(ValueError,match='вже створено'):
        bootstrap_operator(session,email=f'{uuid4()}@example.invalid',display_name='Другий',password=password)
    assert len(session.scalars(select(AuditEvent).where(AuditEvent.target_id==user.id)).all())==1


def test_cli_private_bootstrap(database,monkeypatch,capsys):
    monkeypatch.setenv('DATABASE_URL',str(database.engine.url))
    password=secrets.token_urlsafe(22)
    reader=iter([password,password])
    bound=SimpleNamespace(transaction=database.sessions.begin)
    email=f'{uuid4()}@example.invalid'
    assert main(['bootstrap-operator','--email',email,'--display-name','Локальний оператор'],
        database_factory=lambda _:nullcontext(bound),password_reader=lambda _:next(reader))==0
    assert main(['bootstrap-operator','--email',email,'--existing-user'],
        database_factory=lambda _:nullcontext(bound))==0
    assert main(['revoke-tokens','--operator-email',email,'--user-email',email],
        database_factory=lambda _:nullcontext(bound))==0
    with database.sessions.begin() as s:
        user=s.scalar(select(User).where(User.email==email))
        assert s.get(UserSecurityState,user.id).security_version==1
    output=capsys.readouterr()
    assert password not in output.out+output.err


def test_farm_admin_is_not_system_operator(session,accounts):
    for user in [accounts.admin,accounts.worker,accounts.outsider]:
        with pytest.raises(ApiError) as error: require_operator(session,user.id)
        assert error.value.status==403
    with pytest.raises(ApiError):
        revoke_user_tokens(session,actor_id=accounts.admin.id,user_id=accounts.worker.id)
    assert session.get(UserSecurityState,accounts.worker.id) is None
    role=session.get(SystemRoleAssignment,(accounts.operator.id,'operator'))
    role.is_active=False;session.flush()
    with pytest.raises(ApiError): require_operator(session,accounts.operator.id)


def test_revoke_atomic_and_web_sessions_invalidated(database,accounts):
    now=datetime.now(timezone.utc)
    with database.sessions.begin() as s:
        web=AdminWebSession(user_id=accounts.worker.id,token_digest=hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
                            created_at=now-timedelta(seconds=2),expires_at=now+timedelta(hours=1))
        s.add(web);s.flush(); web_id=web.id
    with pytest.raises(RuntimeError):
        with database.sessions.begin() as s:
            revoke_user_tokens(s,actor_id=accounts.operator.id,user_id=accounts.worker.id)
            raise RuntimeError('симуляція збою до commit')
    with database.sessions.begin() as s:
        assert s.get(UserSecurityState,accounts.worker.id) is None
        assert s.get(AdminWebSession,web_id).revoked_at is None
        assert not s.scalars(select(AuditEvent).where(AuditEvent.target_id==accounts.worker.id)).all()
        state=revoke_user_tokens(s,actor_id=accounts.operator.id,user_id=accounts.worker.id)
        first=state.token_cutoff
        state=revoke_user_tokens(s,actor_id=accounts.operator.id,user_id=accounts.worker.id,clock=lambda:time.time()-30)
        assert state.token_cutoff==first and state.security_version==2
        assert s.get(AdminWebSession,web_id,populate_existing=True).revoked_at is not None


def test_openapi_exact_paths_and_no_global_override(database,settings):
    core=core_create_app(settings,database)
    app=create_app(settings,database)
    from pasture_lab3.analytics.routes import router as analytics_router
    core.include_router(analytics_router)
    from pasture_lab3.planning.routes import router as planning_router
    core.include_router(planning_router)
    from pasture_lab3.llm.routes import router as llm_router
    core.include_router(llm_router)
    from pasture_lab3.admin.routes import router as admin_router
    core.include_router(admin_router)
    from pasture_lab3.operations.routes import router as operations_router
    core.include_router(operations_router)
    original=core.openapi(); extended=app.openapi()
    assert all(extended['paths'][k]==v for k,v in original['paths'].items())
    assert all(extended['components'][kind][k]==v for kind,items in original['components'].items() for k,v in items.items())
    ids=[v['operationId'] for p in extended['paths'].values() for v in p.values() if 'operationId' in v]
    assert len(ids)==len(set(ids))==91
    assert set(ids)=={f'A{i:02}' for i in range(1,48)}|{f'B{i:02}' for i in range(1,45)}
    assert core.dependency_overrides=={}
    with TestClient(app,base_url='https://testserver') as client:
        assert client.get('/docs').status_code==200
        assert client.get('/openapi.json').status_code==200


def test_legacy_tokens_fresh_login_and_factory_isolation(database,settings,accounts):
    token=issue_user_token(settings,accounts.admin.id)
    app=create_app(settings,database)
    with TestClient(app,base_url='https://testserver') as client:
        headers={'Authorization':f'Bearer {token}'}
        assert client.get('/api/v1/users/me',headers=headers).status_code==200
        with database.sessions.begin() as s:
            cutoff=revoke_user_tokens(s,actor_id=accounts.operator.id,user_id=accounts.admin.id).token_cutoff
        assert client.get('/api/v1/users/me',headers=headers).status_code==401
        time.sleep(max(0,cutoff-time.time())+0.03)
        fresh=login(client,accounts.admin,accounts.password)
        assert client.get('/api/v1/users/me',headers={'Authorization':f'Bearer {fresh}'}).status_code==200
    # Task2 залишається самостійною незмінною фабрикою з початковою політикою.
    with TestClient(core_create_app(settings,database),base_url='https://testserver') as client:
        assert client.get('/api/v1/users/me',headers=headers).status_code==200


def test_revocation_applies_to_every_user_operation(database,settings,accounts):
    app=create_app(settings,database)
    with TestClient(app,base_url='https://testserver') as client:
        token=login(client,accounts.admin,accounts.password)
        with database.sessions.begin() as s:
            revoke_user_tokens(s,actor_id=accounts.operator.id,user_id=accounts.admin.id)
        checked=[]
        for path,methods in app.openapi()['paths'].items():
            for method,operation in methods.items():
                if not any('UserBearer' in item for item in operation.get('security',[])): continue
                import re
                url=re.sub(r'\{[^}]+\}',str(accounts.farm.id),path)
                headers={'Authorization':f'Bearer {token}'}
                kwargs={}
                if method in {'post','patch','put'}:
                    if operation['operationId']=='A35':
                        headers['Content-Type']='image/png';kwargs['content']=b'not-decoded-before-auth'
                    else: kwargs['json']={}
                response=client.request(method.upper(),url,headers=headers,**kwargs)
                assert response.status_code==401,(operation['operationId'],response.status_code,response.text)
                assert response.json()['error']['code']=='INVALID_CREDENTIALS'
                checked.append(operation['operationId'])
        assert len(checked)==88


def test_crud_farm_isolation_and_worker_permissions(database,settings,accounts):
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        token=login(c,accounts.admin,accounts.password);h={'Authorization':f'Bearer {token}'}
        path=f'/api/v1/farms/{accounts.farm.id}/pastures'
        data={'id':str(uuid4()),'code':'P-1','name':'Пасовище'}
        created=c.post(path,headers=h,json=data)
        assert created.status_code==201,created.text
        assert c.get(path+'/'+data['id'],headers=h).json()['name']=='Пасовище'
        assert c.post(path,headers=h,json=data).status_code==200
        other=login(c,accounts.outsider,accounts.password)
        assert c.get(path+'/'+data['id'],headers={'Authorization':f'Bearer {other}'}).status_code==404
        worker=login(c,accounts.worker,accounts.password)
        assert c.post(path,headers={'Authorization':f'Bearer {worker}'},json={**data,'id':str(uuid4())}).status_code==403
        operator=login(c,accounts.operator,accounts.password)
        assert c.get(path,headers={'Authorization':f'Bearer {operator}'}).status_code==404


def test_station_channel_does_not_inherit_user_revocation(database,settings,accounts):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
    token=new_station_token()
    with database.sessions.begin() as s:
        station=Station(farm_id=accounts.farm.id,hardware_uid=str(uuid4()),code='S-1',name='Тестова станція',
            public_key=Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw,PublicFormat.Raw),
            token_digest=station_token_digest(token),is_active=True)
        s.add(station);s.flush(); sid=station.id
        revoke_user_tokens(s,actor_id=accounts.operator.id,user_id=accounts.admin.id)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        # Порожній пакет невалідний, але токен станції проходить окрему автентифікацію.
        r=c.post('/api/v1/iot/measurements:batch',headers={'Authorization':f'Bearer {token}'},json={'station_id':str(sid),'items':[]})
        assert r.status_code==422,r.text


@pytest.mark.parametrize('kind',['tampered','expired','station','inactive'])
def test_invalid_credentials_remain_rejected(database,settings,accounts,kind):
    token=issue_user_token(settings,accounts.admin.id)
    claims=jwt.decode(token,settings.secret_key,algorithms=['HS256'],audience=settings.audience)
    if kind=='tampered': token=jwt.encode(claims,secrets.token_urlsafe(48),algorithm='HS256')
    elif kind=='expired':
        claims['iat']=int(time.time())-100;claims['exp']=int(time.time())-1
        token=jwt.encode(claims,settings.secret_key,algorithm='HS256')
    elif kind=='station': token=new_station_token()
    else:
        with database.sessions.begin() as s: s.get(User,accounts.admin.id).is_active=False
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        assert c.get('/api/v1/users/me',headers={'Authorization':f'Bearer {token}'}).status_code==401


@pytest.mark.parametrize('statement',[
    "INSERT INTO system_role_assignments (user_id,role) VALUES (:u,'root')",
    "INSERT INTO user_security_state (user_id,token_cutoff) VALUES (:u,-1)",
    "INSERT INTO system_settings (id,scope,key,value) VALUES (:id,'farm','test','{}')",
    "INSERT INTO system_settings (id,scope,key,value) VALUES (:id,'system','test','[]')",
    "INSERT INTO maintenance_jobs (id,job_type,state) VALUES (:id,'backup','running')",
    "INSERT INTO maintenance_jobs (id,job_type,lease_owner) VALUES (:id,'backup','partial')",
    "INSERT INTO maintenance_jobs (id,job_type,max_attempts) VALUES (:id,'backup',0)",
    "INSERT INTO maintenance_jobs (id,job_type,payload) VALUES (:id,'backup','[]')",
    "INSERT INTO maintenance_jobs (id,job_type,state) VALUES (:id,'backup','succeeded')",
    "INSERT INTO admin_web_sessions (id,user_id,token_digest,expires_at) VALUES (:id,:u,'bad',now()+interval '1 hour')",
])
def test_database_checks(session,accounts,statement):
    with pytest.raises(IntegrityError),session.begin_nested():
        session.execute(text(statement),{'u':accounts.worker.id,'id':uuid4()})


def test_foreign_keys_uniqueness_and_job_json(session,accounts):
    with pytest.raises(IntegrityError),session.begin_nested():
        session.add(UserSecurityState(user_id=uuid4()));session.flush()
    session.add(SystemSetting(scope='system',key='demo.enabled',value={'enabled':True}));session.flush()
    with pytest.raises(IntegrityError),session.begin_nested():
        session.add(SystemSetting(scope='system',key='demo.enabled',value={'enabled':False}));session.flush()
    job=MaintenanceJob(job_type='backup',requested_by=accounts.operator.id,idempotency_key='one',payload={'scope':'system'})
    session.add(job);session.flush()
    assert job.requester.id==accounts.operator.id and job.state=='pending'
    with pytest.raises(IntegrityError),session.begin_nested():
        session.add(MaintenanceJob(job_type='backup',requested_by=accounts.operator.id,idempotency_key='one'));session.flush()


@pytest.mark.parametrize('statement',['UPDATE audit_events SET action=action','DELETE FROM audit_events','TRUNCATE audit_events'])
def test_audit_is_append_only(session,accounts,statement):
    session.add(AuditEvent(actor_id=accounts.operator.id,action='test',target_type='user',outcome='success'))
    session.flush()
    with pytest.raises(DBAPIError) as error,session.begin_nested(): session.execute(text(statement))
    assert error.value.orig.sqlstate=='42501'
