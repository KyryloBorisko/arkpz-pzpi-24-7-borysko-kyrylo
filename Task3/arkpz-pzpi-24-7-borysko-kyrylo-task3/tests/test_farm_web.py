"""Нові вебсторінки на окремій PostgreSQL, без зовнішньої LLM."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import os
import secrets
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from pasture_db.models import Pasture, Inspection, Issue, Measurement
from pasture_lab3.app import create_app
from pasture_lab3.llm.config import LLMSettings
from pasture_lab3.llm.models import LLMGeneration
from pasture_lab3.planning.models import InspectionPlan
from test_web import login,token
from test_analytics import seed


@pytest.fixture
def client(database,settings):
    with TestClient(create_app(settings,database,llm_settings=LLMSettings()),base_url='https://testserver') as c: yield c


def post(c,accounts,action,**data):
    return c.post('/farm-actions/'+action,data=dict(csrf_token=token(c.get('/')),farm_id=str(accounts.farm.id),**data),follow_redirects=False)


@pytest.mark.parametrize('path',['/map','/stations','/inspections'])
def test_farm_pages_permissions_empty(client,accounts,path):
    assert client.get(path,follow_redirects=False).status_code==303
    login(client,accounts,accounts.worker)
    assert client.get(path,params={'farm_id':str(accounts.farm.id)}).status_code==200
    assert client.get(path,params={'farm_id':str(accounts.other_farm.id)}).status_code==404
    login(client,accounts,accounts.operator)
    assert client.get(path).status_code==403


def test_map_history_quality_coordinates_and_xss(client,accounts,session):
    data=seed(session,accounts,[{'age':10,'value':30}])
    data.pasture.latitude=50;data.pasture.longitude=36;data.station.name='<script>не виконувати</script>'
    now=datetime.now(timezone.utc)
    data.rows[0].measured_at=now-timedelta(minutes=10);data.rows[0].received_at=now-timedelta(minutes=5)
    session.flush();login(client,accounts,accounts.worker)
    mapped=client.get('/map')
    assert mapped.status_code==200 and 'data-markers' in mapped.text and '50,000000' in mapped.text
    assert mapped.text.count('nav-item active')==1
    assert '<script>не виконувати</script>' not in mapped.text
    history=client.get('/stations/'+str(data.station.id))
    assert history.status_code==200 and '30,00 %' in history.text and 'data-points' in history.text
    assert client.get('/stations/'+str(data.station.id),params={'hours':168,'metric':'soil_moisture_pct'}).status_code==200
    assert client.get('/stations/'+str(data.station.id),params={'hours':2}).status_code==400
    assert client.get('/stations/'+str(uuid4())).status_code==404
    if os.environ.get('FARM_CAPTURE_DIR'):
        root=Path(os.environ['FARM_CAPTURE_DIR']);root.mkdir(parents=True,exist_ok=True)
        (root/'map.html').write_text(mapped.text,encoding='utf-8');(root/'station.html').write_text(history.text,encoding='utf-8')


def test_map_tile_referrer_policy_and_independent_fallback(client,accounts,session):
    data=seed(session,accounts,[])
    data.pasture.latitude=50;data.pasture.longitude=36;session.flush()
    login(client,accounts,accounts.worker)
    response=client.get('/map',params={'farm_id':str(accounts.farm.id)})
    assert response.status_code==200
    assert response.headers['referrer-policy']=='strict-origin-when-cross-origin'
    assert '<meta name="referrer" content="strict-origin-when-cross-origin">' in response.text
    assert 'id="map-objects"' in response.text and '403 Access blocked' not in response.text
    assert data.pasture.name in response.text and '50,000000' in response.text
    assert response.headers['cache-control']=='no-store'
    assert "frame-ancestors 'none'" in response.headers['content-security-policy']
    for path in ['/', '/login', '/stations', '/inspections', '/admin']:
        other=client.get(path)
        assert other.headers['referrer-policy']=='same-origin'
        assert '<meta name="referrer" content="strict-origin-when-cross-origin">' not in other.text
    script=client.get('/web-static/farm.js').text
    assert "L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png'" in script
    assert "referrerPolicy:'strict-origin-when-cross-origin'" in script
    assert 'https://www.openstreetmap.org/copyright' in script
    assert 'учасники OpenStreetMap' in script


def test_catalog_crud_csrf_and_versions(client,accounts,session):
    login(client,accounts,accounts.admin);uid=str(uuid4())
    response=post(client,accounts,'catalog-create',kind='pastures',id=uid,code='WEB',name='Вебпасовище',latitude='50',longitude='36')
    assert response.status_code==303,response.text
    row=session.scalar(select(Pasture).where(Pasture.code=='WEB'))
    assert post(client,accounts,'catalog-update',kind='pastures',record_id=uid,expected_version=row.version,name='Нова назва').status_code==303
    assert post(client,accounts,'catalog-update',kind='pastures',record_id=uid,expected_version=1,name='Старе').status_code==412
    assert client.post('/farm-actions/catalog-create',data={'farm_id':str(accounts.farm.id)}).status_code==403
    assert post(client,accounts,'catalog-archive',kind='pastures',record_id=uid,expected_version=2).status_code==403
    assert post(client,accounts,'catalog-archive',kind='pastures',record_id=uid,expected_version=2,operator_password=accounts.password).status_code==303
    login(client,accounts,accounts.worker)
    assert post(client,accounts,'catalog-create',kind='pastures',id=str(uuid4()),code='DENY',name='Заборонено').status_code==403


def test_plan_real_analytics_fallback_and_field_registration(client,accounts,session):
    data=seed(session,accounts,[])
    login(client,accounts,accounts.admin)
    request_id=str(uuid4())
    result=post(client,accounts,'plan',id=request_id,expected_version=0)
    assert result.status_code==303,result.text
    assert post(client,accounts,'plan',id=request_id,expected_version=0).status_code==303
    assert session.scalar(select(func.count()).select_from(InspectionPlan))==1
    generated=post(client,accounts,'llm',plan_id=request_id,id=str(uuid4()))
    assert generated.status_code==303,generated.text
    assert session.scalar(select(LLMGeneration)).status=='fallback'
    page=client.get('/inspections')
    assert page.status_code==200 and 'Резервний режим за правилами' in page.text
    login(client,accounts,accounts.worker)
    assert post(client,accounts,'plan',id=str(uuid4()),expected_version=0).status_code==403
    now=datetime.now(timezone.utc).isoformat()
    assert post(client,accounts,'inspection-create',id=str(uuid4()),pasture_id=str(data.pasture.id),occurred_at=now,result='ok',comment='Огляд виконано').status_code==303
    assert post(client,accounts,'issue-create',id=str(uuid4()),pasture_id=str(data.pasture.id),opened_at=now,title='Ручна проблема').status_code==303
    issue=session.scalar(select(Issue))
    assert post(client,accounts,'issue-update',record_id=str(issue.id),expected_version=issue.version,status='resolved',note='Перевірено').status_code==303
    assert session.scalar(select(func.count()).select_from(Inspection))==1
    if os.environ.get('FARM_CAPTURE_DIR'):
        (Path(os.environ['FARM_CAPTURE_DIR'])/'inspections.html').write_text(page.text,encoding='utf-8')


def test_local_setup_keeps_credentials_and_flags(tmp_path,monkeypatch):
    from pasture_lab3.dev import setup
    from dotenv import dotenv_values
    keys=['DATABASE_URL','MIGRATION_DATABASE_URL','PGPASSWORD','API_SECRET_KEY','PHOTO_STORAGE_ROOT','OPS_ROOT','OPS_PG_CONTAINER','ALLOW_INSECURE_HTTP','LLM_PROVIDER','LLM_ALLOW_EXTERNAL']
    for key in keys: monkeypatch.setenv(key,'')
    (tmp_path/'.env.example').write_text('DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5434/pasture_lab3\nAPI_SECRET_KEY=\n',encoding='utf-8')
    answers=iter([secrets.token_urlsafe(24),secrets.token_urlsafe(48)])
    setup(root=tmp_path,reader=lambda _:next(answers))
    before=dotenv_values(tmp_path/'.env')
    setup(root=tmp_path,reader=lambda _:pytest.fail('Повторний запит секрету'))
    after=dotenv_values(tmp_path/'.env')
    assert after['PGPASSWORD']==before['PGPASSWORD'] and after['API_SECRET_KEY']==before['API_SECRET_KEY']
    assert after['LLM_PROVIDER']=='disabled' and after['ALLOW_INSECURE_HTTP']=='1'


def test_config_literal_secrets_empty_environment_and_precedence(monkeypatch,tmp_path):
    from pasture_lab3 import config
    secret=secrets.token_urlsafe(40)+'${literal}'
    seen=[]
    def values(path,**options):
        seen.append((path,options))
        return {'API_SECRET_KEY':secret,'DATABASE_URL':'postgresql+psycopg://postgres@127.0.0.1:5434/pasture_lab3'}
    monkeypatch.setattr(config,'dotenv_values',values)
    monkeypatch.setenv('API_SECRET_KEY','')
    monkeypatch.setenv('DATABASE_URL','postgresql+psycopg://postgres@127.0.0.1:1/pasture_lab3')
    monkeypatch.chdir(tmp_path)
    config.load_local_env()
    assert os.environ['API_SECRET_KEY']==secret
    assert config.configured_url().port==1  # Непорожнє середовище має пріоритет.
    assert seen[0][0].is_absolute() and seen[0][1]['interpolate'] is False


def test_web_mock_is_labeled_and_preserves_saved_plan(database,settings,accounts,session):
    seed(session,accounts,[])
    config=LLMSettings(provider='mock',min_interval_seconds=0)
    with TestClient(create_app(settings,database,llm_settings=config),base_url='https://testserver') as c:
        login(c,accounts,accounts.admin)
        plan_id=str(uuid4());request_id=str(uuid4())
        assert post(c,accounts,'plan',id=plan_id,expected_version=0).status_code==303
        before=c.get('/inspections').text
        assert post(c,accounts,'llm',plan_id=plan_id,id=request_id).status_code==303
        assert post(c,accounts,'llm',plan_id=plan_id,id=request_id).status_code==303
        after=c.get('/inspections').text
        assert 'Детермінований Mock, не реальна LLM' in after
        assert '45 / 100' in before and '45 / 100' in after
        assert session.scalar(select(func.count()).select_from(LLMGeneration).where(LLMGeneration.farm_id==accounts.farm.id))==1
