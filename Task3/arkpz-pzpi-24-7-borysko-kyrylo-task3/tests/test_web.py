"""Цільові HTML-перевірки з реальною PostgreSQL; без повної регресії."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import re
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from pasture_db.models import User, FarmMembership, Measurement
from pasture_lab3.app import create_app
from pasture_lab3.models import AdminWebSession, UserSecurityState, SystemRoleAssignment
from pasture_lab3.services import revoke_user_tokens
from pasture_lab3.web.security import SESSION_COOKIE, LOGIN_COOKIE, digest
from test_analytics import seed, headers
from test_planning import prepare, run_ids, body, path


def token(response):
    return re.search(r'name="csrf_token" value="([^"]+)"', response.text).group(1)


def login(client, accounts, user=None):
    challenge = token(client.get('/login'))
    result = client.post('/login', data=dict(email=(user or accounts.admin).email,
        password=accounts.password, csrf_token=challenge), follow_redirects=False)
    assert result.status_code == 303, result.text
    return result


@pytest.fixture
def client(database, settings):
    with TestClient(create_app(settings, database), base_url='https://testserver') as c:
        yield c


def test_web_anonymous_login_cookie_and_logout(client, database, accounts):
    assert client.get('/', follow_redirects=False).headers['location'] == '/login'
    response = login(client, accounts)
    cookie = response.headers['set-cookie']
    assert 'HttpOnly' in cookie and 'Secure' in cookie and 'SameSite=lax' in cookie
    raw = client.cookies.get(SESSION_COOKIE)
    with database.sessions() as s:
        row = s.scalar(select(AdminWebSession))
        assert row.token_digest == digest(raw) and row.token_digest != raw
    overview = client.get('/')
    assert overview.status_code == 200 and accounts.farm.name in overview.text
    assert 'Немає запланованих' in overview.text and 'Станцій ще немає' in overview.text
    assert client.get('/logout').status_code == 405
    assert client.post('/logout', data={}).status_code == 403
    assert client.post('/logout', data={'csrf_token': token(overview)}, follow_redirects=False).status_code == 303
    with database.sessions() as s:
        assert s.scalar(select(AdminWebSession)).revoked_at is not None
    client.cookies.set(SESSION_COOKIE, raw)
    assert client.get('/', follow_redirects=False).status_code == 303


@pytest.mark.parametrize('mode', ['missing', 'wrong', 'unicode', 'cross-site', 'malformed-origin', 'forged-cookie', 'expired'])
def test_web_login_csrf_rejects(client, settings, accounts, mode):
    from pasture_lab3.web.security import signed
    value = token(client.get('/login'))
    headers = {}
    if mode == 'missing': value = ''
    if mode == 'wrong': value = 'bad'
    if mode == 'unicode': value = 'я'
    if mode == 'cross-site': headers['Origin'] = 'https://other.example'
    if mode == 'malformed-origin': headers['Origin'] = 'http://['
    if mode == 'forged-cookie':
        client.cookies.clear()
        client.cookies.set(LOGIN_COOKIE, value + 'bad', path='/login')
    if mode == 'expired':
        raw = '1.' + 'x' * 40
        value = raw + '.' + signed(settings, 'web-login', raw)
        client.cookies.clear()
        client.cookies.set(LOGIN_COOKIE, value, path='/login')
    response = client.post('/login', data=dict(email=accounts.admin.email, password=accounts.password, csrf_token=value), headers=headers)
    assert response.status_code == 403
    assert 'захисний код' in response.text.lower() or 'сайту' in response.text


def test_web_credentials_and_rotation(client, database, accounts):
    challenge = token(client.get('/login'))
    failed = client.post('/login', data=dict(email=accounts.admin.email, password='wrong', csrf_token=challenge))
    assert failed.status_code == 401 and 'Неправильна електронна пошта або пароль' in failed.text
    assert accounts.password not in failed.text
    login(client, accounts)
    old = client.cookies.get(SESSION_COOKIE)
    login(client, accounts)
    assert client.cookies.get(SESSION_COOKIE) != old
    with database.sessions() as s:
        assert s.scalar(select(AdminWebSession).where(AdminWebSession.token_digest == digest(old))).revoked_at is not None


@pytest.mark.parametrize('mode', ['expired', 'revoked', 'inactive', 'version', 'token-revoke', 'tampered'])
def test_web_session_live_revocation(client, database, accounts, mode):
    login(client, accounts)
    with database.sessions.begin() as s:
        row = s.scalar(select(AdminWebSession))
        if mode == 'expired':
            row.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
            row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        if mode == 'revoked': row.revoked_at = datetime.now(timezone.utc)
        if mode == 'inactive': s.get(User, accounts.admin.id).is_active = False
        if mode == 'version': s.add(UserSecurityState(user_id=accounts.admin.id, security_version=1))
        if mode == 'token-revoke': revoke_user_tokens(s, actor_id=accounts.operator.id, user_id=accounts.admin.id)
    if mode == 'tampered':
        client.cookies.clear()
        client.cookies.set(SESSION_COOKIE, 'x' * 64)
    assert client.get('/', follow_redirects=False).status_code == 303


def test_web_membership_isolation_operator_and_live_roles(client, database, accounts):
    login(client, accounts, accounts.worker)
    view = client.get('/')
    assert 'Адміністрування' not in view.text and accounts.other_farm.name not in view.text
    for farm in [accounts.other_farm.id, accounts.farm.id]:
        if farm == accounts.farm.id:
            with database.sessions.begin() as s:
                s.get(FarmMembership, (accounts.farm.id, accounts.worker.id)).is_active = False
        response = client.get('/', params={'farm_id': str(farm)})
        assert response.status_code == 404 and 'Господарство недоступне' in response.text
    assert 'Немає доступних господарств' in client.get('/').text
    login(client, accounts, accounts.operator)
    view = client.get('/')
    assert 'Огляд системного оператора' in view.text
    assert accounts.farm.name not in view.text and accounts.other_farm.name not in view.text
    assert 'Невирішені проблеми' not in view.text
    assert client.get('/', params={'farm_id': str(accounts.farm.id)}).status_code == 404
    with database.sessions.begin() as s:
        s.get(SystemRoleAssignment, (accounts.operator.id, 'operator')).is_active = False
    assert 'Огляд системного оператора' not in client.get('/').text


def test_web_dashboard_real_values_quality_history_and_plan(client, database, session, settings, accounts):
    data = prepare(session, accounts)
    ids = run_ids(client, settings, accounts, data)
    assert client.post(path(accounts), json=body(ids), headers=headers(settings, accounts.admin)).status_code == 201
    now = datetime.now(timezone.utc)
    # Одне свіже відхилення, одна норма, одна застаріла величина.
    rows = session.scalars(select(Measurement).where(Measurement.farm_id == accounts.farm.id)).all()
    for row in rows:
        row.measured_at = now - timedelta(minutes=5 if row.metric_code != 'air_temperature_c' else 120)
        row.received_at = now - timedelta(minutes=1)
        if row.metric_code == 'water_level_pct': row.value = 10
    # Новіше, але непридатне значення не маскує низьку воду.
    bad = seed(session, accounts, [{'age': 1, 'value': 99, 'quality': 'suspect'}],
        pasture=data.pasture, station=data.station, deployment=data.deployment)
    bad.rows[0].measured_at = now - timedelta(seconds=30)
    bad.rows[0].received_at = now - timedelta(seconds=10)
    data.station.name = '<script>небезпечний</script>'
    session.flush()
    login(client, accounts, accounts.worker)
    response = client.get('/')
    assert response.status_code == 200, response.text
    assert '10,00 %' in response.text and '99.000' not in response.text
    assert 'Застарілі дані' in response.text and 'Відхилення' in response.text
    assert '75 / 100' in response.text  # Збережений план, не перерахунок після зміни вимірювань.
    assert '<script>небезпечний</script>' not in response.text and '&lt;script&gt;' in response.text
    assert 'Виміряно:' in response.text and 'Отримано:' in response.text
    assert re.search(r'Відхилення та якість даних</div><strong class="card-number">2</strong>', response.text)
    if os.environ.get('WEB_CAPTURE_DIR'):
        # Лише HTML із синтетичної тестової БД; не виробничі дані чи облікові секрети.
        destination = Path(os.environ['WEB_CAPTURE_DIR'])
        destination.mkdir(parents=True, exist_ok=True)
        (destination / 'overview.html').write_text(response.text, encoding='utf-8')
        (destination / 'login.html').write_text(client.get('/login').text, encoding='utf-8')
    assert response.headers['cache-control'] == 'no-store'
    assert "frame-ancestors 'none'" in response.headers['content-security-policy']
    # Видимий старий показник належить саме історичному розміщенню.
    data.deployment.ends_at = now - timedelta(minutes=60)
    session.flush()
    updated = client.get('/')
    assert '10,00 %' not in updated.text and 'Немає даних' in updated.text


@pytest.mark.parametrize('insecure,host,peer,expected', [
    (False, 'localhost', '127.0.0.1', 403), (True, 'localhost', '127.0.0.1', 200),
    (True, 'example.com', '127.0.0.1', 403), (True, 'localhost', '192.0.2.1', 403)])
def test_web_https_local_boundary(database, settings, insecure, host, peer, expected):
    with TestClient(create_app(replace(settings, allow_insecure_http=insecure), database),
                    base_url='http://' + host, client=(peer, 1234)) as c:
        result = c.get('/login')
        assert result.status_code == expected
        if expected == 200:
            assert 'Secure;' not in result.headers['set-cookie']


def test_web_logout_csrf_bound_to_session_and_origin(client, accounts):
    login(client, accounts)
    value = token(client.get('/'))
    assert client.post('/logout', data={'csrf_token': value}, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    login(client, accounts)
    assert client.post('/logout', data={'csrf_token': value}).status_code == 403
    assert client.get('/').status_code == 200
    assert client.get('/web-static/web.css').status_code == 200


def test_web_role_changes_and_farm_selection(client, database, accounts):
    with database.sessions.begin() as s:
        s.add(FarmMembership(farm_id=accounts.other_farm.id, user_id=accounts.admin.id, role='worker'))
    login(client, accounts)
    assert 'Адміністрування' in client.get('/', params={'farm_id': str(accounts.farm.id)}).text
    selected = client.get('/', params={'farm_id': str(accounts.other_farm.id)})
    assert selected.status_code == 200 and 'Працівник господарства' in selected.text
    assert 'Адміністрування' not in selected.text
    with database.sessions.begin() as s:
        s.get(FarmMembership, (accounts.farm.id, accounts.admin.id)).role = 'worker'
    assert 'Адміністрування' not in client.get('/', params={'farm_id': str(accounts.farm.id)}).text
    assert client.get('/', params={'farm_id': 'invalid'}).status_code == 404


def test_web_unavailable_database_is_safe(client, database, monkeypatch):
    from contextlib import contextmanager
    from sqlalchemy.exc import SQLAlchemyError
    @contextmanager
    def broken():
        raise SQLAlchemyError('private connection details')
        yield
    monkeypatch.setattr(database.sessions, 'begin', broken)
    response = client.get('/')
    assert response.status_code == 503
    assert 'Дані тимчасово недоступні' in response.text and 'private connection' not in response.text
