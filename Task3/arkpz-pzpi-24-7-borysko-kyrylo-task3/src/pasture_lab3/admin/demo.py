"""Локальна ASGI-демонстрація з чинним оператором; пароль приватно через getpass."""
import argparse
import base64
import getpass
import json
import secrets
import time
from uuid import uuid4, UUID
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pasture_db.database import Database
from pasture_db.demo import prepare_identity
from pasture_db.web_config import WebSettings
from ..app import create_app
from ..config import configured_url
from ..llm.config import LLMSettings
from ..models import UserSecurityState


def run_demo(database, settings, operator_email, operator_password):
    with TestClient(create_app(settings, database, llm_settings=LLMSettings()), base_url='https://testserver') as client:
        login = client.post('/api/v1/auth/token', data={'username': operator_email, 'password': operator_password})
        login.raise_for_status()
        op = {'Authorization': 'Bearer '+login.json()['access_token']}
        client.get('/api/v1/admin/operators', headers=op).raise_for_status()
        identity = prepare_identity(database)  # Нове синтетичне господарство/адміністратор, без очищення.
        login = client.post('/api/v1/auth/token', data={'username': identity.email, 'password': identity.password})
        login.raise_for_status()
        farm_admin = {'Authorization': 'Bearer '+login.json()['access_token']}
        password, email, uid = secrets.token_urlsafe(24), 'admin-demo-'+uuid4().hex+'@example.invalid', str(uuid4())
        created = client.post('/api/v1/admin/users', headers=op,
            json=dict(id=uid, email=email, display_name='Синтетичний працівник', password=password))
        created.raise_for_status()
        base = f'/api/v1/farms/{identity.farm_id}/admin'
        member = client.put(f'/api/v1/admin/farms/{identity.farm_id}/memberships/{uid}', headers=op,
            json=dict(expected_version=0, role='worker', is_active=True))
        member.raise_for_status()
        promoted = client.put(base+'/memberships/'+uid, headers=farm_admin,
            json=dict(expected_version=member.json()['version'], role='admin', is_active=True))
        promoted.raise_for_status()
        policy = client.get('/api/v1/admin/settings', headers=op)
        policy.raise_for_status()
        setting = next(item for item in policy.json() if item['key'] == 'monitoring.activity_window_hours')
        # Значення зберігається тим самим: демонструємо CAS/version/audit без зміни поведінки стенда.
        updated = client.put('/api/v1/admin/settings/'+setting['key'], headers=op,
            json=dict(expected_version=setting['version'], value=setting['value']))
        updated.raise_for_status()
        key = Ed25519PrivateKey.generate()
        sid = str(uuid4())
        station = client.post(f'/api/v1/farms/{identity.farm_id}/stations', headers=farm_admin, json=dict(
            id=sid, code='ADMIN-DEMO', hardware_uid='admin-demo-'+uuid4().hex, name='Навчальна станція',
            public_key=base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()))
        station.raise_for_status()
        target = base+'/stations/'+sid
        issued = client.post(target+'/token', headers=farm_admin, json=dict(expected_version=station.json()['version']))
        issued.raise_for_status()
        active = client.put(target+'/state', headers=farm_admin, json=dict(expected_version=issued.json()['version'], is_active=True))
        active.raise_for_status()
        rotated = client.post(target+'/rotate-token', headers=farm_admin, json=dict(expected_version=active.json()['version']))
        rotated.raise_for_status()
        assert rotated.json()['token'] != issued.json()['token']
        revoked = client.post(target+'/revoke-key', headers=farm_admin, json=dict(expected_version=rotated.json()['version']))
        revoked.raise_for_status()
        new_password = secrets.token_urlsafe(24)
        reset = client.post(f'/api/v1/admin/users/{uid}/password-reset', headers=op, json=dict(
            expected_version=created.json()['version'], new_password=new_password, operator_password=operator_password))
        reset.raise_for_status()
        with database.sessions.begin() as session:
            cutoff = session.get(UserSecurityState, UUID(uid)).token_cutoff
        time.sleep(max(0, cutoff-time.time())+.02)
        assert client.post('/api/v1/auth/token', data={'username': email, 'password': password}).status_code == 401
        assert client.post('/api/v1/auth/token', data={'username': email, 'password': new_password}).status_code == 200
        monitoring = client.get(base+'/monitoring', headers=farm_admin)
        monitoring.raise_for_status()
        audit = client.get(base+'/audit-events', headers=farm_admin)
        audit.raise_for_status()
        return dict(mode='LOCAL_ASGI_LLM_DISABLED', farm_id=str(identity.farm_id), user_id=uid, station_id=sid,
            membership_role=promoted.json()['role'], membership_version=promoted.json()['version'],
            setting_version=updated.json()['version'], setting_value_unchanged=True,
            token_rotated=True, key_revoked=revoked.json()['key_revoked_at'] is not None,
            password_reset=True, farm_audit_events=len(audit.json()['items']), monitoring=monitoring.json())


def main():
    parser = argparse.ArgumentParser(description='Локальна демонстрація адміністративного Backend, без LLM.')
    parser.add_argument('--operator-email', required=True)
    args = parser.parse_args()
    password = getpass.getpass('Пароль чинного системного оператора: ')
    with Database(configured_url()) as database:
        print(json.dumps(run_demo(database, WebSettings.from_env(), args.operator_email, password), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
