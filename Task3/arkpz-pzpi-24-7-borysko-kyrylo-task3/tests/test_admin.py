"""PostgreSQL/HTTP: області прав, життєвий цикл, CAS, аудит і моніторинг."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import base64
import json
import secrets
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pasture_db.models import User, FarmMembership, Station, StationDeployment, FarmChange
from pasture_db.security import hash_password, verify_password
from pasture_db.telemetry import canonical_measurement
from pasture_lab3.app import create_app
from pasture_lab3.models import SystemRoleAssignment, UserSecurityState, AuditEvent, SystemSetting, MaintenanceJob
from pasture_lab3.llm.config import LLMSettings
from test_analytics import headers, seed


def root(accounts): return f'/api/v1/farms/{accounts.farm.id}/admin'
def operator(settings,accounts): return headers(settings,accounts.operator)
def admin(settings,accounts): return headers(settings,accounts.admin)


def test_create_profile_reset_tokens_and_secret_free_responses(database,session,settings,accounts):
    password=secrets.token_urlsafe(24);newpassword=secrets.token_urlsafe(24)
    data={'id':str(uuid4()),'email':f'{uuid4()}@example.invalid','display_name':'Навчальний користувач','password':password}
    with TestClient(create_app(settings,database,llm_settings=LLMSettings()),base_url='https://testserver') as c:
        h=operator(settings,accounts)
        created=c.post('/api/v1/admin/users',headers=h,json=data)
        assert created.status_code==201,created.text
        assert c.post('/api/v1/admin/users',headers=h,json=data).status_code==200
        uid=created.json()['id'];path='/api/v1/admin/users/'+uid
        assert password not in created.text and 'password_hash' not in created.text
        row=session.get(User,uid)
        assert row.password_hash.startswith('$argon2id$') and verify_password(row.password_hash,password)
        token=c.post('/api/v1/auth/token',data={'username':data['email'],'password':password}).json()['access_token']
        old={'Authorization':'Bearer '+token}
        assert c.get('/api/v1/users/me',headers=old).status_code==200
        patched=c.patch(path,headers=h,json={'expected_version':0,'locale':'en'})
        assert patched.status_code==200 and patched.json()['version']==1
        assert c.get('/api/v1/users/me',headers=old).status_code==401
        assert c.patch(path,headers=h,json={'expected_version':0,'display_name':'Інше'}).status_code==409
        assert c.patch(path,headers=h,json={'expected_version':1,'password_hash':'bad'}).status_code==422
        reset={'expected_version':1,'operator_password':accounts.password,'new_password':newpassword}
        assert c.post(path+'/password-reset',headers=h,json={**reset,'operator_password':'wrong-password-long'}).status_code==403
        response=c.post(path+'/password-reset',headers=h,json=reset)
        assert response.status_code==200 and response.json()['version']==2,response.text
        assert newpassword not in response.text
        assert c.post('/api/v1/auth/token',data={'username':data['email'],'password':password}).status_code==401
        inactive=c.put(path+'/state',headers=h,json={'expected_version':2,'is_active':False})
        assert inactive.status_code==200 and not inactive.json()['is_active']
        assert c.post('/api/v1/auth/token',data={'username':data['email'],'password':newpassword}).status_code==401
        active=c.put(path+'/state',headers=h,json={'expected_version':3,'is_active':True})
        assert active.status_code==200 and active.json()['version']==4
        cutoff=session.get(UserSecurityState,row.id,populate_existing=True).token_cutoff
        time.sleep(max(0,cutoff-time.time())+.02)
        token=c.post('/api/v1/auth/token',data={'username':data['email'],'password':newpassword}).json()['access_token']
        assert c.get('/api/v1/users/me',headers={'Authorization':'Bearer '+token}).status_code==200
        assert c.post(path+'/revoke-tokens',headers=h,json={'expected_version':4}).json()['version']==5
        assert c.get('/api/v1/users/me',headers={'Authorization':'Bearer '+token}).status_code==401
        logs=c.get('/api/v1/admin/audit-events',headers=h,params={'target_type':'user'}).json()
        content=json.dumps(logs)
        assert password not in content and newpassword not in content and '$argon2id$' not in content


def test_roles_isolation_membership_versions_and_last_admin(database,session,settings,accounts):
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        h=admin(settings,accounts);path=root(accounts)+'/memberships/'
        assert c.get('/api/v1/admin/users',headers=h).status_code==403
        assert c.get('/api/v1/admin/settings',headers=h).status_code==403
        assert c.get(root(accounts)+'/memberships',headers=operator(settings,accounts)).status_code==404
        assert c.get(root(accounts)+'/memberships',headers=headers(settings,accounts.outsider)).status_code==404
        assert c.put(path+str(accounts.worker.id),headers=headers(settings,accounts.worker),json={
            'expected_version':0,'role':'admin','is_active':True}).status_code==403
        change={'expected_version':0,'role':'worker','is_active':False}
        last=c.put(path+str(accounts.admin.id),headers=h,json=change)
        assert last.status_code==409 and last.json()['error']['code']=='LAST_FARM_ADMIN'
        deactivate=c.put(f'/api/v1/admin/users/{accounts.admin.id}/state',headers=operator(settings,accounts),
                         json={'expected_version':0,'is_active':False})
        assert deactivate.status_code==409 and deactivate.json()['error']['code']=='LAST_FARM_ADMIN'
        promoted=c.put(path+str(accounts.worker.id),headers=h,json={'expected_version':0,'role':'admin','is_active':True})
        assert promoted.status_code==200 and promoted.json()['version']==1
        assert c.put(path+str(accounts.worker.id),headers=h,json={'expected_version':0,'role':'worker','is_active':True}).status_code==409
        # Та сама JWT тепер має актуальну роль, а після припинення членства втратить доступ.
        wh=headers(settings,accounts.worker)
        assert c.get(root(accounts)+'/monitoring',headers=wh).status_code==200
        demoted=c.put(path+str(accounts.admin.id),headers=h,json=change)
        assert demoted.status_code==200 and demoted.json()['version']==1
        assert c.get(root(accounts)+'/memberships',headers=h).status_code==404
        assert c.get(root(accounts)+'/memberships',headers=wh).status_code==200
        # Припинення членства одного господарства не відкликає глобально користувача іншого.
        session.add(FarmMembership(farm_id=accounts.other_farm.id,user_id=accounts.admin.id,role='worker'));session.flush()
        assert c.get(f'/api/v1/farms/{accounts.other_farm.id}',headers=h).status_code==200
        assert c.get('/api/v1/users/me',headers=h).status_code==200
        global_set=c.put(f'/api/v1/admin/farms/{accounts.farm.id}/memberships/{accounts.admin.id}',
                        headers=operator(settings,accounts),json={'expected_version':1,'role':'admin','is_active':True})
        assert global_set.status_code==200 and global_set.json()['version']==2


def test_last_operator_and_protected_grants(database,session,settings,accounts):
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        h=operator(settings,accounts)
        state=c.put(f'/api/v1/admin/users/{accounts.operator.id}/state',headers=h,json={'expected_version':0,'is_active':False})
        assert state.status_code==409 and state.json()['error']['code']=='LAST_OPERATOR'
        revoke=c.put(f'/api/v1/admin/operators/{accounts.operator.id}',headers=h,
            json={'expected_version':0,'is_active':False,'operator_password':accounts.password})
        assert revoke.status_code==409 and revoke.json()['error']['code']=='LAST_OPERATOR'
        path=f'/api/v1/admin/operators/{accounts.worker.id}'
        grant={'expected_version':0,'is_active':True,'operator_password':accounts.password}
        assert c.put(path,headers=admin(settings,accounts),json=grant).status_code==403
        assert c.put(path,headers=h,json={**grant,'operator_password':'incorrect-long-password'}).status_code==403
        granted=c.put(path,headers=h,json=grant)
        assert granted.status_code==200 and granted.json()['is_operator'] and granted.json()['version']==1
        assert c.get('/api/v1/admin/operators',headers=h).status_code==200


def test_settings_allowlist_cas_and_filtered_pagination(database,settings,accounts):
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        h=operator(settings,accounts)
        listing=c.get('/api/v1/admin/settings',headers=h)
        assert listing.status_code==200 and len(listing.json())==2
        key='monitoring.activity_window_hours';payload={'expected_version':0,'value':{'value':48}}
        changed=c.put('/api/v1/admin/settings/'+key,headers=h,json=payload)
        assert changed.status_code==200 and changed.json()['version']==1
        assert c.put('/api/v1/admin/settings/'+key,headers=h,json=payload).status_code==409
        assert c.put('/api/v1/admin/settings/LLM_API_KEY',headers=h,json=payload).status_code==404
        assert c.put('/api/v1/admin/settings/'+key,headers=h,json={'expected_version':1,'value':{'value':True}}).status_code==422
        assert c.get('/api/v1/admin/monitoring',headers=h).json()['activity_window_hours']==48
        page=c.get('/api/v1/admin/users?limit=1&is_active=true',headers=h)
        assert page.status_code==200 and page.json()['next_cursor']
        token=page.json()['next_cursor']
        rest=c.get('/api/v1/admin/users',headers=h,params={'limit':1,'is_active':'true','cursor':token})
        assert rest.status_code==200 and rest.json()['items'][0]['id']!=page.json()['items'][0]['id']
        assert c.get('/api/v1/admin/users',headers=h,params={'limit':1,'is_active':'false','cursor':token}).status_code==400
        assert c.get('/api/v1/admin/users?q=zz-no-such-user',headers=h).json()['items']==[]
        assert c.get('/api/v1/admin/users?limit=1&limit=2',headers=h).status_code==422
        assert c.get('/api/v1/admin/users?unknown=1',headers=h).status_code==422
        logs=c.get('/api/v1/admin/audit-events?limit=1&action=admin.setting_update',headers=h)
        assert logs.status_code==200 and logs.json()['items'][0]['target_id'] is not None
        farm_logs=c.get(root(accounts)+'/audit-events',headers=admin(settings,accounts))
        assert farm_logs.status_code==200 and all(item['farm_id']==str(accounts.farm.id) for item in farm_logs.json()['items'])


def station_fixture(session,accounts):
    key=Ed25519PrivateKey.generate()
    row=Station(farm_id=accounts.farm.id,code=uuid4().hex,hardware_uid=uuid4().hex,name='Навчальна станція',
        public_key=key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
    session.add(row);session.flush()
    data=seed(session,accounts,[],station=row,starts=datetime.now(timezone.utc)-timedelta(days=30))
    return data,key


def signed(data,key,seq=0):
    values={'id':uuid4(),'deployment_id':data.deployment.id,'boot_id':uuid4(),'sample_seq':seq,
        'metric_code':'soil_moisture_pct','value':Decimal('45'),'measured_at':datetime.now(timezone.utc)-timedelta(minutes=5),
        'quality':'valid','time_quality':'synced'}
    signature=key.sign(canonical_measurement(data.station.farm_id,data.station.id,values))
    return {**{k:str(v) if k in {'id','deployment_id','boot_id','value','sample_seq'} else v.isoformat() if k=='measured_at' else v for k,v in values.items()},
            'signature':base64.b64encode(signature).decode()}


def test_station_tokens_rotation_recovery_and_irreversible_key_revocation(database,session,settings,accounts):
    data,key=station_fixture(session,accounts)
    base=root(accounts)+'/stations/'+str(data.station.id)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        h=admin(settings,accounts)
        initial=c.post(base+'/token',headers=h,json={'expected_version':1})
        assert initial.status_code==200,initial.text
        token=initial.json()['token'];version=initial.json()['version']
        assert initial.headers['Cache-Control']=='no-store'
        active=c.put(base+'/state',headers=h,json={'expected_version':version,'is_active':True})
        assert active.status_code==200 and active.json()['is_active'],active.text
        version=active.json()['version'];item=signed(data,key)
        batch={'station_id':str(data.station.id),'items':[item]}
        io='/api/v1/iot/measurements:batch'
        received=c.post(io,headers={'Authorization':'Bearer '+token},json=batch)
        assert received.status_code==200,received.text
        assert received.json()['accepted']==1
        rotated=c.post(base+'/rotate-token',headers=h,json={'expected_version':version})
        assert rotated.status_code==200,rotated.text
        newtoken=rotated.json()['token'];version=rotated.json()['version']
        assert newtoken!=token
        assert c.post(io,headers={'Authorization':'Bearer '+token},json=batch).status_code==401
        assert c.post(io,headers={'Authorization':'Bearer '+newtoken},json=batch).json()['duplicates']==1
        assert c.post(base+'/rotate-token',headers=h,json={'expected_version':version-1}).status_code==409
        disabled=c.put(base+'/state',headers=h,json={'expected_version':version,'is_active':False})
        assert disabled.status_code==200 and not disabled.json()['is_active']
        version=disabled.json()['version']
        assert c.put(base+'/state',headers=h,json={'expected_version':version,'is_active':True}).status_code==409
        recovery={**batch,'items':[signed(data,key,1)],'recovery_mode':True}
        relay=f'/api/v1/farms/{accounts.farm.id}/measurements:batch'
        assert c.post(relay,headers=h,json=recovery).json()['accepted']==1
        revoked=c.post(base+'/revoke-key',headers=h,json={'expected_version':version})
        assert revoked.status_code==200 and revoked.json()['key_revoked_at']
        assert c.post(relay,headers=h,json=recovery).status_code==403
        assert c.post(base+'/token',headers=h,json={'expected_version':revoked.json()['version']}).status_code==409
        state=c.get(base,headers=h)
        assert state.status_code==200 and 'token_digest' not in state.text and newtoken not in state.text
        assert c.get(base,headers=headers(settings,accounts.outsider)).status_code==404
        assert c.post(base+'/revoke-key',headers=headers(settings,accounts.worker),json={'expected_version':1}).status_code==403
        changes=session.scalars(select(FarmChange).where(FarmChange.farm_id==accounts.farm.id)).all()
        audit=session.scalars(select(AuditEvent).where(AuditEvent.farm_id==accounts.farm.id)).all()
        raw=json.dumps([r.payload for r in changes]+[r.details for r in audit])
        assert token not in raw and newtoken not in raw and 'token_digest' not in raw


def test_readiness_monitoring_quality_and_job_redaction(database,session,settings,accounts,monkeypatch):
    data,key=station_fixture(session,accounts)
    sample=seed(session,accounts,[{'age':10,'value':55}],metric='soil_moisture_pct',pasture=data.pasture,
                station=data.station,deployment=data.deployment)
    # ASOF у seed історичний; received_at не робить таку точку свіжою.
    sample.rows[0].received_at=datetime.now(timezone.utc)
    job=MaintenanceJob(farm_id=accounts.farm.id,job_type='analysis',state='failed',created_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),error_code='private-sensitive-error')
    session.add(job);session.flush()
    app=create_app(settings,database)
    with TestClient(app,base_url='https://testserver') as c:
        assert c.get('/api/v1/health/ready').json()['postgres']=='available'
        state=c.get(root(accounts)+'/stations/'+str(data.station.id),headers=admin(settings,accounts))
        assert state.status_code==200 and state.json()['freshness']=='STALE',state.text
        stats=c.get(root(accounts)+'/monitoring',headers=admin(settings,accounts))
        assert stats.status_code==200 and stats.json()['stations']['total']==1,stats.text
        assert 'private-sensitive-error' not in stats.text and 'JOB_FAILED' in stats.text
        assert c.get(root(accounts)+'/stations?limit=1',headers=admin(settings,accounts)).status_code==200
        assert c.get('/api/v1/admin/monitoring',headers=admin(settings,accounts)).status_code==403
        assert c.get(root(accounts)+'/monitoring',headers=headers(settings,accounts.worker)).status_code==403
        assert c.get(root(accounts)+'/monitoring',headers=headers(settings,accounts.outsider)).status_code==404
        def down(): raise OperationalError('no-private-url',{},RuntimeError('not-visible'))
        monkeypatch.setattr(database.engine,'connect',down)
        unavailable=c.get('/api/v1/health/ready')
        assert unavailable.status_code==503 and unavailable.json()['postgres']=='unavailable'
        assert 'not-visible' not in unavailable.text


def test_administration_demo(database,settings,accounts):
    from pasture_lab3.admin.demo import run_demo
    report=run_demo(database,settings,accounts.operator.email,accounts.password)
    assert report['password_reset'] and report['token_rotated'] and report['key_revoked']
    assert report['membership_role']=='admin' and report['setting_value_unchanged']
    assert report['farm_audit_events']>=5


@pytest.mark.parametrize('field,value',[('password','qZ7!'),('email','invalid'),('display_name','  '),('locale','ru')])
def test_invalid_user_fields(database,settings,accounts,field,value):
    body=dict(id=str(uuid4()),email=f'{uuid4()}@example.invalid',display_name='Ім’я',password=secrets.token_urlsafe(24))
    body[field]=value
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.post('/api/v1/admin/users',headers=operator(settings,accounts),json=body)
        assert response.status_code==422,response.text
        if field=='password': assert value not in response.text


@pytest.mark.parametrize('kind',['last_operator','last_farm_admin','membership_cas'])
def test_concurrent_administrative_guards(engine,settings,kind):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from pasture_db.database import Database
    from pasture_db.models import Farm
    from pasture_db.security import issue_user_token
    from sqlalchemy import update
    password=secrets.token_urlsafe(24)
    with Database(engine.url) as db:
        with db.sessions.begin() as s:
            users=[User(email=f'{uuid4()}@example.invalid',display_name='Гонка',password_hash=hash_password(password)) for _ in range(2)]
            farm=Farm(name='Гонка адміністраторів');s.add_all(users+[farm]);s.flush()
            uids=[u.id for u in users];fid=farm.id
            if kind=='last_operator':
                s.add_all([SystemRoleAssignment(user_id=uid,role='operator') for uid in uids])
            else:
                s.add_all([FarmMembership(farm_id=fid,user_id=uid,role='admin' if kind=='last_farm_admin' or i==0 else 'worker') for i,uid in enumerate(uids)])
        gate=Barrier(2)
        concurrent_app=create_app(settings,db)
        def change(index):
            actor=uids[index] if kind!='membership_cas' else uids[0]
            token=issue_user_token(settings,actor)
            with TestClient(concurrent_app,base_url='https://testserver') as c:
                gate.wait(timeout=10)
                if kind=='last_operator':
                    response=c.put(f'/api/v1/admin/users/{actor}/state',headers={'Authorization':'Bearer '+token},
                                   json={'expected_version':0,'is_active':False})
                else:
                    target=actor if kind=='last_farm_admin' else uids[1]
                    response=c.put(f'/api/v1/farms/{fid}/admin/memberships/{target}',headers={'Authorization':'Bearer '+token},
                        json={'expected_version':0,'role':'worker' if kind=='last_farm_admin' or index==1 else 'admin',
                              'is_active':kind=='last_farm_admin' or index==0})
                return response.status_code,response.json()
        try:
            with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(change,range(2)))
            assert sorted(code for code,_ in results)==[200,409],results
            if kind=='last_operator':
                with db.sessions.begin() as s:
                    assert len(s.scalars(select(User).where(User.id.in_(uids),User.is_active.is_(True))).all())==1
            elif kind=='last_farm_admin':
                with db.sessions.begin() as s:
                    assert len(s.scalars(select(FarmMembership).where(FarmMembership.farm_id==fid,FarmMembership.role=='admin',FarmMembership.is_active.is_(True))).all())==1
        finally:
            if kind=='last_operator':
                with db.sessions.begin() as s:
                    s.execute(update(SystemRoleAssignment).where(SystemRoleAssignment.user_id.in_(uids)).values(is_active=False))


def test_station_key_cannot_be_registered_again(database,session,settings,accounts):
    data,key=station_fixture(session,accounts)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.post(root(accounts)+'/stations/'+str(data.station.id)+'/revoke-key',headers=admin(settings,accounts),json={'expected_version':1})
        assert response.status_code==200,response.text
        duplicate=c.post(f'/api/v1/farms/{accounts.farm.id}/stations',headers=admin(settings,accounts),json={
            'id':str(uuid4()),'code':'REUSE','name':'Повтор','hardware_uid':uuid4().hex,
            'public_key':base64.b64encode(data.station.public_key).decode()})
        assert duplicate.status_code==409,duplicate.text
