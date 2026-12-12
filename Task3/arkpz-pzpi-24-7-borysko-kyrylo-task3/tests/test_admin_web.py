"""Цільові PostgreSQL/HTML-тести етапу7.2, без резервування робочих БД."""
import json
import os
from pathlib import Path
from uuid import uuid4
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func
from pasture_db.models import User, FarmMembership, Station
from pasture_db.security import verify_password, station_token_digest
from pasture_lab3.app import create_app
from pasture_lab3.models import AdminWebSession, UserSecurityState, SystemSetting, AuditEvent, MaintenanceJob
from pasture_lab3.llm.config import LLMSettings
from pasture_lab3.operations.files import OpsConfig
from pasture_lab3.operations.jobs import Worker
from test_web import login, token
from test_analytics import seed


@pytest.fixture
def web(database, settings, tmp_path):
    ops = OpsConfig(root=tmp_path/'private-ops')
    app = create_app(settings, database, llm_settings=LLMSettings(), ops_config=ops)
    with TestClient(app, base_url='https://testserver') as c:
        yield c, ops


def post(c, accounts, action, *, expected=303, **values):
    csrf = token(c.get('/'))
    response = c.post('/admin/'+action, data=dict(csrf_token=csrf, operator_password=accounts.password, **values), follow_redirects=False)
    assert response.status_code == expected, response.text
    return response


@pytest.mark.parametrize('who', ['operator', 'admin', 'worker'])
@pytest.mark.parametrize('tab', ['users', 'access', 'stations', 'settings', 'audit', 'maintenance'])
def test_admin_web_tab_permissions(web, accounts, who, tab):
    c, _ = web
    login(c, accounts, getattr(accounts, who))
    params = dict(tab=tab)
    if who != 'operator': params['farm_id'] = str(accounts.farm.id)
    allowed = who == 'operator' and tab != 'stations' or who == 'admin' and tab != 'users'
    response = c.get('/admin', params=params)
    assert response.status_code == (200 if allowed else 403), response.text
    if allowed:
        assert 'Адміністрування' in response.text
        assert 'password_hash' not in response.text and 'token_digest' not in response.text
    if who == 'operator': assert accounts.farm.name not in response.text


def test_admin_web_auth_csrf_https_and_post_permission(web, accounts, database, settings):
    c, _ = web
    assert c.get('/admin', follow_redirects=False).status_code == 303
    login(c, accounts, accounts.operator)
    create_form = c.get('/admin', params={'tab':'users','create':'1'})
    assert 'id="create-user" open' in create_form.text
    response = c.post('/admin/user-create', data=dict(csrf_token='bad'), follow_redirects=False)
    assert response.status_code == 403
    csrf = token(c.get('/'))
    assert c.post('/admin/backup', data=dict(csrf_token=csrf), headers={'Origin':'https://evil.invalid'}).status_code == 403
    login(c, accounts, accounts.admin)
    post(c, accounts, 'user-create', expected=403, id=str(uuid4()), email='forbidden@example.invalid', display_name='Заборонено', password=accounts.password)
    with database.sessions() as s:
        assert s.scalar(select(User).where(User.email=='forbidden@example.invalid')) is None
    assert c.get('/admin', params={'tab':'stations','farm_id':str(accounts.other_farm.id)}).status_code == 404
    with TestClient(create_app(settings,database),base_url='http://testserver') as insecure:
        assert insecure.get('/admin').status_code == 403
        assert insecure.post('/admin/user-edit').status_code == 403


def test_admin_web_users_versions_passwords_and_revocation(web, accounts, database):
    c, _ = web
    login(c, accounts, accounts.operator)
    uid = str(uuid4())
    email = f'{uuid4()}@example.invalid'
    values = dict(id=uid, email=email, display_name='Новий користувач', password=accounts.password)
    post(c, accounts, 'user-create', **values)
    post(c, accounts, 'user-create', **values)  # Стабільний UUID форми.
    found = c.get('/admin', params={'tab':'users','q':email})
    assert email in found.text and 'Новий користувач' in found.text
    post(c, accounts, 'user-edit', user_id=uid, expected_version=0, email=email, display_name='Змінене ім’я')
    post(c, accounts, 'user-edit', expected=409, user_id=uid, expected_version=0, email=email, display_name='Втрачене оновлення')
    new_password = accounts.password+'new'
    post(c, accounts, 'password-reset', user_id=uid, expected_version=1, new_password=new_password)
    with database.sessions() as s:
        from uuid import UUID
        assert verify_password(s.get(User, UUID(uid)).password_hash, new_password)
    post(c, accounts, 'revoke', user_id=uid, expected_version=2)
    post(c, accounts, 'user-state', user_id=uid, expected_version=3, is_active='false')
    post(c, accounts, 'user-state', user_id=uid, expected_version=4, is_active='true')
    audit = c.get('/admin', params={'tab':'audit','action':'admin.password_reset'})
    assert audit.status_code == 200 and 'admin.password_reset' in audit.text
    assert new_password not in audit.text and accounts.password not in audit.text
    edit = c.get('/admin',params={'tab':'users','edit':uid})
    assert 'Змінене ім’я' in edit.text and 'Втрачене оновлення' not in edit.text
    assert new_password not in edit.text and edit.headers['cache-control']=='no-store'


def test_admin_web_membership_last_admin_operator_and_scope(web, accounts, database):
    c, _ = web
    login(c, accounts, accounts.admin)
    farm = str(accounts.farm.id)
    post(c, accounts, 'membership', expected=409, farm_id=farm, user_id=str(accounts.admin.id), expected_version=0, role='worker', is_active='true')
    post(c, accounts, 'membership', farm_id=farm, user_id=str(accounts.worker.id), expected_version=0, role='admin', is_active='true')
    post(c, accounts, 'membership', expected=409, farm_id=farm, user_id=str(accounts.worker.id), expected_version=0, role='worker', is_active='true')
    # Зняття власної ролі після призначення заміни; наступний GET заборонений.
    post(c, accounts, 'membership', farm_id=farm, user_id=str(accounts.admin.id), expected_version=0, role='worker', is_active='true')
    assert c.get('/admin',params={'farm_id':farm,'tab':'access'}).status_code == 403
    login(c, accounts, accounts.operator)
    post(c, accounts, 'operator', expected=409, user_id=str(accounts.operator.id), expected_version=0, is_active='false')
    post(c, accounts, 'membership', scope='system', target_farm=str(accounts.other_farm.id), user_id=str(accounts.admin.id), expected_version=0, role='worker', is_active='true')
    assert c.get('/',params={'farm_id':str(accounts.other_farm.id)}).status_code == 404  # Operator сам членства не отримав.
    with database.sessions() as s:
        assert s.get(FarmMembership,(accounts.other_farm.id,accounts.admin.id)).role == 'worker'


def test_admin_web_station_one_time_token_and_version(web, accounts, session):
    c, _ = web
    data = seed(session, accounts, [])
    login(c, accounts, accounts.admin)
    values = dict(farm_id=str(accounts.farm.id),station_id=str(data.station.id))
    initial_version = data.station.version
    issued = post(c, accounts, 'station-token', expected=200, expected_version=initial_version, **values)
    first = re.search(r'<code class="credential">([^<]+)</code>', issued.text).group(1)
    assert issued.headers['cache-control']=='no-store' and issued.headers['pragma']=='no-cache'
    assert first not in c.get('/admin',params={'tab':'stations','farm_id':values['farm_id']}).text
    post(c, accounts, 'station-token', expected=409, expected_version=initial_version, **values)
    rotated = post(c, accounts, 'station-rotate-token', expected=200, expected_version=initial_version+1, **values)
    second = re.search(r'<code class="credential">([^<]+)</code>', rotated.text).group(1)
    assert second != first
    row = session.get(Station,data.station.id,populate_existing=True)
    assert row.token_digest == station_token_digest(second) and row.token_digest != station_token_digest(first)
    post(c, accounts, 'station-state', expected_version=initial_version+2, is_active='true', **values)
    post(c, accounts, 'station-revoke-key', expected_version=initial_version+3, **values)
    post(c, accounts, 'station-rotate-token', expected=409, expected_version=initial_version+4, **values)
    audit = c.get('/admin',params={'tab':'audit','farm_id':values['farm_id']})
    assert first not in audit.text and second not in audit.text


def test_admin_web_settings_versions_and_scope(web, accounts, database):
    c, _ = web
    login(c, accounts, accounts.operator)
    post(c, accounts, 'global-setting', key='monitoring.activity_window_hours', value=48, expected_version=0)
    post(c, accounts, 'global-setting', expected=409, key='monitoring.activity_window_hours', value=72, expected_version=0)
    post(c, accounts, 'global-setting', expected=404, key='API_SECRET_KEY', value=20, expected_version=0)
    login(c, accounts, accounts.admin)
    farm = str(accounts.farm.id)
    from pasture_lab3.analytics.schemas import AnalyticsParameters
    params = AnalyticsParameters()
    values = dict(farm_id=farm,expected_version=0,max_age_minutes=90)
    for metric, rule in params.thresholds.items():
        for key in ['minimum','maximum','trend_epsilon']:
            values[metric+'_'+key] = str(getattr(rule,key)) if getattr(rule,key) is not None else ''
    post(c, accounts, 'analytics', **values)
    post(c, accounts, 'analytics', expected=409, **values)
    from pasture_lab3.planning.schemas import PlanningParameters
    post(c, accounts, 'planning', farm_id=farm, expected_version=0, **PlanningParameters().model_dump())
    post(c, accounts, 'global-setting', expected=403, farm_id=farm,key='monitoring.job_overdue_minutes',value=30,expected_version=0)
    response = c.get('/admin',params={'tab':'settings','farm_id':farm})
    assert response.status_code==200 and '90' in response.text


def test_admin_web_queue_export_import_download_and_job_isolation(web, accounts, database, settings, session):
    c, ops = web
    seed(session, accounts, [])
    login(c, accounts, accounts.admin)
    farm = str(accounts.farm.id)
    rid = str(uuid4())
    values = dict(farm_id=farm, request_id=rid)
    post(c, accounts, 'export', **values)
    post(c, accounts, 'export', **values)
    with database.sessions() as s:
        assert s.scalar(select(func.count()).select_from(MaintenanceJob))==1
        job_id = s.scalar(select(MaintenanceJob.id))
    assert c.get(f'/admin/exports/{job_id}',params={'farm_id':farm}).status_code==409
    assert Worker(database,settings,ops).run_next().state=='succeeded'
    response=c.get(f'/admin/exports/{job_id}',params={'farm_id':farm})
    assert response.status_code==200 and response.json()['format']=='pasture-domain-v1'
    assert response.headers['cache-control']=='no-store' and 'attachment' in response.headers['content-disposition']
    assert 'password_hash' not in response.text
    post(c, accounts, 'import', farm_id=farm,request_id=str(uuid4()),document=response.text)
    assert Worker(database,settings,ops).run_next().state=='succeeded'
    login(c, accounts, accounts.outsider)
    assert c.get(f'/admin/exports/{job_id}',params={'farm_id':str(accounts.other_farm.id)}).status_code==404
    login(c, accounts, accounts.operator)
    post(c, accounts, 'backup',request_id=str(uuid4()))  # Тільки черга, pg_dump не запускається.
    maintenance=c.get('/admin',params={'tab':'maintenance'})
    assert maintenance.status_code==200 and 'Очікує' in maintenance.text
    assert 'Закриті ключі не відображаються' in maintenance.text
    assert c.post('/admin/restore',data={}).status_code==400
    assert c.post('/admin/install-tls',data={}).status_code==400


def test_admin_web_errors_reauthentication_import_limits_and_pagination(web,accounts,database):
    c, _=web
    login(c,accounts,accounts.operator)
    csrf=token(c.get('/'))
    failure=c.post('/admin/revoke',data=dict(csrf_token=csrf,operator_password='wrong-password',user_id=str(accounts.worker.id),expected_version=0))
    assert failure.status_code==403
    repeated=c.post('/admin/revoke',data=dict(csrf_token=csrf,user_id=[str(accounts.worker.id),str(accounts.admin.id)]))
    assert repeated.status_code==400
    too_many=c.post('/admin/revoke',data=dict(csrf_token=csrf,**{f'field{i}':'x' for i in range(65)}))
    assert too_many.status_code==400
    with database.sessions() as s:
        users_before=s.scalar(select(func.count()).select_from(User))
    post(c,accounts,'user-create',expected=409,id=str(uuid4()),email=accounts.worker.email,
         display_name='Конфлікт пошти',password=accounts.password)
    with database.sessions() as s:
        # Конкурентні тести мають власні закомічені облікові записи.
        assert s.scalar(select(func.count()).select_from(User))==users_before
    bad=c.get('/admin',params={'tab':'users','limit':0})
    assert bad.status_code==400
    response=c.get('/admin',params={'tab':'users','limit':1})
    link=re.search(r'href="(/admin\?[^"]+cursor[^"]+)"',response.text)
    import html
    assert link and c.get(html.unescape(link.group(1))).status_code==200
    assert c.get('/admin',params={'tab':'users','cursor':'invalid'}).status_code==400
    login(c,accounts,accounts.admin)
    post(c,accounts,'import',expected=400,farm_id=str(accounts.farm.id),request_id=str(uuid4()),document='{"users":[]}')
    post(c,accounts,'import',expected=413,farm_id=str(accounts.farm.id),request_id=str(uuid4()),document='x'*524289)
    assert c.get('/admin',params={'tab':'audit','farm_id':str(accounts.farm.id),'outcome':'invalid'}).status_code==400


def test_admin_web_rechecks_session_inside_guard(web,accounts,database,monkeypatch):
    c,_=web
    login(c,accounts,accounts.operator)
    from pasture_lab3.web import admin
    original=admin.scope
    def changed(session,request,user,farm_id):
        values=original(session,request,user,farm_id)
        session.add(UserSecurityState(user_id=user.id,security_version=1))
        session.flush()
        return values
    monkeypatch.setattr(admin,'scope',changed)
    response=c.post('/admin/revoke',data=dict(csrf_token=token(c.get('/')),user_id=str(accounts.worker.id),expected_version=0,operator_password=accounts.password),follow_redirects=False)
    assert response.status_code==303 and response.headers['location']=='/login'
    with database.sessions() as s:
        assert s.get(UserSecurityState,accounts.worker.id) is None


def test_admin_web_visual_capture(web, accounts):
    c,_=web
    login(c,accounts,accounts.operator)
    page=c.get('/admin',params={'tab':'users'})
    edit=c.get('/admin',params={'tab':'users','edit':str(accounts.worker.id)})
    assert page.status_code==edit.status_code==200
    if os.environ.get('WEB_ADMIN_CAPTURE_DIR'):
        root=Path(os.environ['WEB_ADMIN_CAPTURE_DIR']);root.mkdir(parents=True,exist_ok=True)
        (root/'admin.html').write_text(page.text,encoding='utf-8')
        (root/'admin-edit.html').write_text(edit.text,encoding='utf-8')


def test_admin_web_operator_membership_scopes_and_forged_fields(web,accounts,database):
    c,_=web
    with database.sessions.begin() as s:
        s.add(FarmMembership(farm_id=accounts.farm.id,user_id=accounts.operator.id,role='admin'))
    login(c,accounts,accounts.operator)
    for tab in ['access','audit','maintenance']:
        for scope in ['', 'system']:
            response=c.get('/admin',params={'tab':tab,'farm_id':str(accounts.farm.id),'scope':scope})
            assert response.status_code==200,response.text
    login(c,accounts,accounts.admin)
    post(c,accounts,'backup',expected=403,farm_id=str(accounts.farm.id),request_id=str(uuid4()))
    post(c,accounts,'membership',expected=400,farm_id=str(accounts.farm.id),user_id=str(accounts.worker.id),role='operator',expected_version=0,is_active='true')
    # scope=system не підвищує farm admin до глобальних прав журналу.
    own=c.get('/admin',params={'tab':'audit','scope':'system','farm_id':str(accounts.farm.id)})
    assert own.status_code==200
