"""Повний demo bootstrap двічі лише на тимчасовій PostgreSQL та локальний UI."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import nullcontext
import json
import secrets
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from pasture_db.models import Farm,User,FarmMembership,Pasture,WaterPoint,Station,Measurement,Inspection,Issue
from pasture_db.security import hash_password,verify_password
from pasture_db.api_errors import ApiError
from pasture_lab3.demo_seed import run_seed,FARM_ID,demo_id,EMAILS
from pasture_lab3.models import SystemRoleAssignment
from pasture_lab3.analytics.models import AnalysisRun,AnalysisFinding
from pasture_lab3.planning.models import InspectionPlan
from pasture_lab3.admin.station_status import station_states
from pasture_lab3.operations.files import OpsConfig
from pasture_lab3.app import create_app
from pasture_lab3.llm.config import LLMSettings
from test_web import token,login


def counts(session):
    return {model.__tablename__:session.scalar(select(func.count()).select_from(model).where(model.farm_id==FARM_ID))
        for model in [Pasture,WaterPoint,Station,Measurement,Inspection,Issue,AnalysisRun,InspectionPlan]}


def test_seed_real_services_replay_states_roles_and_private_keys(database,settings,accounts,tmp_path):
    passwords={k:secrets.token_urlsafe(24) for k in EMAILS}
    root=tmp_path/'private-simulator';now=datetime.now(timezone.utc)-timedelta(minutes=20)
    first=run_seed(database,settings,accounts.operator.email,passwords,private_root=root,now=now)
    with database.sessions() as session:
        before=counts(session)
        assert [before[k] for k in ['pastures','water_points','stations','inspections','issues']]==[3,2,3,3,3]
        assert before['measurements']>400 and before['analysis_runs']==15 and before['inspection_plans']==1
        identities=session.scalars(select(User).where(User.email.in_(EMAILS.values()))).all()
        hashes={u.email:u.password_hash for u in identities}
        assert all(verify_password(u.password_hash,passwords[next(k for k,v in EMAILS.items() if v==u.email)]) for u in identities)
        assert session.get(FarmMembership,(FARM_ID,accounts.operator.id)) is None
        assert len(session.scalars(select(SystemRoleAssignment).where(SystemRoleAssignment.is_active.is_(True))).all())==1
        stations=session.scalars(select(Station).where(Station.farm_id==FARM_ID).order_by(Station.code)).all()
        station_credentials=[(s.public_key,s.token_digest,s.version) for s in stations]
        snapshots=station_states(session,FARM_ID,stations)
        assert all(m['state']=='FRESH' for m in snapshots[0].metrics)
        assert all(m['state']=='STALE' for m in snapshots[2].metrics)
        wp1=session.scalars(select(AnalysisFinding).join(AnalysisRun,and_clause()).where(
            AnalysisRun.farm_id==FARM_ID,AnalysisRun.water_point_id==demo_id('water-0'))).all()
        assert all(f.state=='NORMAL' for f in wp1)
        south=session.scalars(select(AnalysisFinding).join(AnalysisRun,and_clause()).where(
            AnalysisRun.farm_id==FARM_ID,AnalysisRun.pasture_id==demo_id('pasture-2'),
            AnalysisRun.metric_code!='water_level_pct')).all()
        assert all(f.state=='STALE' for f in south)
        bad=session.scalars(select(AnalysisFinding).join(AnalysisRun,and_clause()).where(AnalysisRun.farm_id==FARM_ID,
            AnalysisRun.water_point_id==demo_id('water-1'),AnalysisRun.metric_code=='water_level_pct')).all()
        assert {f.state for f in bad}=={'WARNING'} and {f.trend for f in bad}=={'DOWN'}
    state_bytes=(root/'green-meadow-v1.json').read_bytes()
    second=run_seed(database,settings,accounts.operator.email,{k:secrets.token_urlsafe(24) for k in EMAILS},private_root=root,now=now)
    assert first['accepted']>400 and second['accepted']==0 and second['duplicates']==first['accepted']
    assert next(item for item in first['items'] if item['name']=='Поїлка біля струмка')['priority']=='CRITICAL'
    assert second['plan_id']==first['plan_id']
    assert (root/'green-meadow-v1.json').read_bytes()==state_bytes
    with database.sessions() as session:
        assert counts(session)==before
        assert {u.email:u.password_hash for u in session.scalars(select(User).where(User.email.in_(EMAILS.values())))}==hashes
        assert [(s.public_key,s.token_digest,s.version) for s in session.scalars(select(Station).where(Station.farm_id==FARM_ID).order_by(Station.code))]==station_credentials
        assert all(s.is_active for s in session.scalars(select(Station).where(Station.farm_id==FARM_ID)))
    with pytest.raises(ValueError,match='втрачено'):
        run_seed(database,settings,accounts.operator.email,{},private_root=tmp_path/'lost-state',now=now)
    with TestClient(create_app(settings,database,llm_settings=LLMSettings()),base_url='https://testserver') as c:
        for kind in EMAILS:
            response=c.post('/login',data={'email':EMAILS[kind],'password':passwords[kind],'csrf_token':token(c.get('/login'))},follow_redirects=False)
            assert response.status_code==303
            for path in ['/map','/stations','/inspections']:
                page=c.get(path,params={'farm_id':str(FARM_ID)})
                assert page.status_code==200,page.text
                assert 'Pasture Monitor' in page.text and '<svg class="nav-icon"' in page.text
            assert c.get('/admin',params={'farm_id':str(FARM_ID),'tab':'stations'}).status_code==(200 if kind=='admin' else 403)
        login(c,accounts,accounts.operator)
        assert c.get('/map',params={'farm_id':str(FARM_ID)}).status_code==404
    assert all(p not in json.dumps(first) for p in passwords.values())
    # Наступне UTC-вікно додає тільки нові точки; сутності та завершені огляди не дублюються.
    refreshed=run_seed(database,settings,accounts.operator.email,{},private_root=root)
    assert refreshed['accepted']>0 and refreshed['plan_id']!=first['plan_id']
    with database.sessions() as session:
        after=counts(session)
        assert all(after[key]==before[key] for key in ['pastures','water_points','stations','inspections','issues'])
        assert after['inspection_plans']==2 and after['measurements']==before['measurements']+refreshed['accepted']


def and_clause():
    from sqlalchemy import and_
    return and_(AnalysisRun.farm_id==AnalysisFinding.farm_id,AnalysisRun.id==AnalysisFinding.run_id)


def test_seed_preserves_existing_passwords(database,settings,accounts,tmp_path):
    password=secrets.token_urlsafe(24)
    with database.sessions.begin() as session:
        users=[User(id=uuid4(),email=email,display_name='Існуючий користувач',password_hash=hash_password(password)) for email in EMAILS.values()]
        session.add_all(users);session.flush()
        before={u.id:u.password_hash for u in users}
    run_seed(database,settings,accounts.operator.email,{},private_root=tmp_path/'simulator')
    with database.sessions() as session:
        assert {uid:session.get(User,uid).password_hash for uid in before}==before


def test_seed_refuses_wrong_role_and_name_collision(database,settings,accounts,tmp_path):
    with pytest.raises(ApiError):
        run_seed(database,settings,accounts.worker.email,{},private_root=tmp_path/'simulator')
    with database.sessions.begin() as session:
        session.add(Farm(name='Зелений луг'))
    with pytest.raises(ValueError,match='інший UUID'):
        run_seed(database,settings,accounts.operator.email,{},private_root=tmp_path/'simulator')
    with database.sessions() as session:
        assert session.get(Farm,FARM_ID) is None and session.scalar(select(User).where(User.email==EMAILS['admin'])) is None


def test_cli_password_input_is_not_echoed(database,settings,accounts,tmp_path,monkeypatch,capsys):
    from pasture_lab3 import demo_seed as module
    from sqlalchemy.engine import make_url
    passwords=[secrets.token_urlsafe(24),secrets.token_urlsafe(24)]
    answers=iter([passwords[0],passwords[0],passwords[1],passwords[1]])
    monkeypatch.setattr(module,'configured_url',lambda:make_url('postgresql+psycopg://localhost:5434/pasture_lab3'))
    monkeypatch.setattr(module,'Database',lambda _:nullcontext(database))
    monkeypatch.setattr(module.WebSettings,'from_env',lambda:settings)
    monkeypatch.setattr(module.OpsConfig,'from_env',lambda:OpsConfig(root=tmp_path/'ops'))
    monkeypatch.setattr(module.getpass,'getpass',lambda _:next(answers))
    captured={}
    def seed(*args,**kwargs): captured.update(args[3]);return {'farm':'Зелений луг'}
    monkeypatch.setattr(module,'run_seed',seed)
    assert module.main(['--operator-email',accounts.operator.email])==0
    output=capsys.readouterr()
    assert captured==dict(zip(EMAILS,passwords)) and all(p not in output.out+output.err for p in passwords)


def test_existing_operator_cannot_be_adopted_as_demo_worker(database,settings,accounts,tmp_path):
    password=secrets.token_urlsafe(24)
    with database.sessions.begin() as session:
        user=User(email=EMAILS['worker'],display_name='Існуючий оператор',password_hash=hash_password(password))
        session.add(user);session.flush()
        session.add(SystemRoleAssignment(user_id=user.id,role='operator'))
        uid=user.id
    with pytest.raises(ValueError,match='системні повноваження'):
        run_seed(database,settings,accounts.operator.email,{'admin':secrets.token_urlsafe(24)},private_root=tmp_path/'simulator')
    with database.sessions() as session:
        assert session.get(Farm,FARM_ID) is None
        assert session.get(SystemRoleAssignment,(uid,'operator')).is_active
        assert verify_password(session.get(User,uid).password_hash,password)


def test_project_powershell_bom_and_ui_alignment():
    root=Path(__file__).resolve().parents[1]
    scripts=list((root/'scripts').rglob('*.ps1'))
    assert len(scripts)>=9
    for path in scripts:
        data=path.read_bytes()
        assert data.startswith(b'\xef\xbb\xbf'),path.name
        data.decode('utf-8-sig',errors='strict')
    css=(root/'src/pasture_lab3/web/static/web.css').read_text(encoding='utf-8')
    assert 'max-width:1500px;margin:0 auto' in css
