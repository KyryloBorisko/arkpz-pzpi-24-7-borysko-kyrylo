"""Правила, справжня PostgreSQL, HTTP, ізоляція й транзакції планування."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func, inspect, text
from sqlalchemy.exc import IntegrityError
from pasture_db.models import Farm, Issue, Pasture
from pasture_db.services import Access
from pasture_lab3.app import create_app
from pasture_lab3.models import AuditEvent, SystemSetting
from pasture_lab3.analytics.models import AnalysisRun, AnalysisFinding
from pasture_lab3.planning.models import InspectionPlan, InspectionPlanItem
from pasture_lab3.planning.schemas import PlanningParameters, PlanRequest
from pasture_lab3.planning.service import PlanningService, SETTING_KEY
from pasture_lab3.planning.calculations import priority, score_object
from test_analytics import seed, headers, analyze, ASOF
from pasture_lab3.analytics.schemas import AnalyticsParameters


@pytest.mark.parametrize('score,expected',[(0,'NONE'),(1,'LOW'),(29,'LOW'),(30,'MEDIUM'),
    (59,'MEDIUM'),(60,'HIGH'),(79,'HIGH'),(80,'CRITICAL'),(100,'CRITICAL')])
def test_priority_boundaries(score, expected):
    assert priority(score) == expected


def source(state='WARNING', trend='DOWN', reason='BELOW_MINIMUM', count=3):
    return dict(id=str(uuid4()), parameters=AnalyticsParameters().model_dump(mode='json'), findings={period: dict(id=str(uuid4()), state=state, trend=trend,
        usable_count=count, excluded_count=0, reason_codes=[reason]) for period in ['daily','weekly']})


def test_max_base_not_sum_and_bonus_once():
    sources={'water_level_pct':source(), 'soil_moisture_pct':source(),
             'air_temperature_c':source(trend='UP',reason='ABOVE_MAXIMUM')}
    result=score_object(sources,[{'id':str(uuid4())},{'id':str(uuid4())}],PlanningParameters())
    assert (result['base_score'],result['trend_bonus'],result['issue_bonus'],result['score'])==(60,15,20,95)
    assert result['priority']=='CRITICAL'
    assert sum(r['code']=='ADVERSE_TREND' for r in result['reasons'])==1
    capped=score_object(sources,[{'id':'test'}],PlanningParameters(water_level_score=100))
    assert capped['score']==100


@pytest.mark.parametrize('state,score',[('STALE',40),('NO_DATA',45)])
def test_no_stale_threshold_or_trend_bonus(state,score):
    result=score_object({'water_level_pct':source(state=state)},[],PlanningParameters())
    assert result['score']==score and result['trend_bonus']==0
    assert result['reasons'][0]['code']==state


@pytest.mark.parametrize('change',['weekly_flat','weekly_insufficient','too_few','favourable'])
def test_unconfirmed_trend_no_bonus(change):
    item=source(state='NORMAL')
    if change=='weekly_flat': item['findings']['weekly']['trend']='FLAT'
    elif change=='weekly_insufficient': item['findings']['weekly']['trend']='INSUFFICIENT_DATA'
    elif change=='too_few': item['findings']['daily']['usable_count']=2
    else:
        for p in item['findings'].values(): p['trend']='UP'
    assert score_object({'water_level_pct':item},[],PlanningParameters())['score']==0


def add_issue(session,accounts,data,**changes):
    values=dict(farm_id=accounts.farm.id,pasture_id=data.pasture.id,reported_by=accounts.worker.id,
                title='Перевірка на місці',opened_at=ASOF-timedelta(hours=1),status='open')
    values.update(changes)
    issue=Issue(**values);session.add(issue);session.flush()
    return issue


def prepare(session,accounts,values=None, *, ages=(180,120,10), **kwargs):
    values=values or {'water_level_pct':[40,30,10], 'soil_moisture_pct':[50,50,50], 'air_temperature_c':[20,20,20]}
    first=None
    for metric,series in values.items():
        if first:
            kwargs=dict(pasture=first.pasture,station=first.station,deployment=first.deployment)
        data=seed(session,accounts,[{'age':age,'value':v} for age,v in zip(ages,series)],metric=metric,**kwargs)
        first=first or data
    return first


def run_ids(client,settings,accounts,data,*,as_of=ASOF):
    ids=[]
    for metric in ['water_level_pct','soil_moisture_pct','air_temperature_c']:
        response=analyze(client,settings,accounts,data.pasture.id,metric,as_of=as_of)
        assert response.status_code==201,response.text
        ids.append(response.json()['id'])
    return ids


def body(ids,**kw):
    result=dict(id=str(uuid4()),as_of=ASOF.isoformat(),expected_settings_version=0,analysis_run_ids=ids)
    result.update(kw)
    return result


def path(accounts): return f'/api/v1/farms/{accounts.farm.id}/inspection-plans'


def test_http_real_evidence_single_object_idempotency_and_issue_bonus(database,session,settings,accounts):
    data=prepare(session,accounts)
    issue=add_issue(session,accounts,data)
    add_issue(session,accounts,data)
    add_issue(session,accounts,data,status='resolved',resolved_at=ASOF)
    add_issue(session,accounts,data,archived_at=datetime.now(timezone.utc))
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        ids=run_ids(c,settings,accounts,data);payload=body(ids);h=headers(settings,accounts.admin)
        created=c.post(path(accounts),json=payload,headers=h)
        assert created.status_code==201,created.text
        report=created.json();item=report['items'][0]
        assert len(report['items'])==1 and item['score']==95 and item['issue_bonus']==20
        assert len(item['evidence']['issues'])==2 and str(issue.id) in [i['id'] for i in item['evidence']['issues']]
        assert set(str(item[k]) for k in ['water_analysis_run_id','soil_analysis_run_id','temperature_analysis_run_id'])==set(ids)
        proof=item['evidence']['analysis']['water_level_pct']['findings']['daily']['evidence']['latest_usable']
        assert proof['id']==str(data.rows[-1].id)
        assert proof['measured_at']!=proof['received_at'] and proof['quality']=='valid'
        assert c.get(path(accounts)+'/'+payload['id'],headers=headers(settings,accounts.worker)).json()==report
        payload['analysis_run_ids']=list(reversed(ids))+[ids[0]]
        assert c.post(path(accounts),json=payload,headers=h).status_code==200
        assert c.post(path(accounts),json=payload,headers=h).json()==report
        changed={**payload,'expected_settings_version':1}
        assert c.post(path(accounts),json=changed,headers=h).status_code==409
    assert session.scalar(select(func.count()).select_from(InspectionPlanItem).where(InspectionPlanItem.farm_id==accounts.farm.id))==1
    assert session.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action=='planning.plan_create',AuditEvent.farm_id==accounts.farm.id))==1


def test_ties_are_uuid_order_not_request_order(database,session,settings,accounts):
    normal={'water_level_pct':[50]*3,'soil_moisture_pct':[50]*3,'air_temperature_c':[20]*3}
    a,b=prepare(session,accounts,normal),prepare(session,accounts,normal)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        ids=run_ids(c,settings,accounts,a)+run_ids(c,settings,accounts,b)
        one=c.post(path(accounts),json=body(ids),headers=headers(settings,accounts.admin))
        assert one.status_code==201,one.text
        two=c.post(path(accounts),json=body(list(reversed(ids))),headers=headers(settings,accounts.admin))
        assert one.json()['items']==two.json()['items']
        assert [i['object_id'] for i in one.json()['items']]==sorted([str(a.pasture.id),str(b.pasture.id)])
        assert all(i['score']==0 for i in one.json()['items'])


def test_no_data_real_runs_null_measurement_and_no_fabricated_proof(database,session,settings,accounts):
    data=seed(session,accounts,[])
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        result=c.post(path(accounts),json=body(run_ids(c,settings,accounts,data)),headers=headers(settings,accounts.admin))
        assert result.status_code==201,result.text
        item=result.json()['items'][0]
        assert item['score']==45 and item['priority']=='MEDIUM'
        assert all(source['findings']['daily']['evidence']['latest_usable'] is None for source in item['evidence']['analysis'].values())


def test_stale_real_findings_never_low_water_base(database,session,settings,accounts):
    data=prepare(session,accounts,ages=(300,240,120))
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.post(path(accounts),json=body(run_ids(c,settings,accounts,data)),headers=headers(settings,accounts.admin))
        assert response.status_code==201,response.text
        item=response.json()['items'][0]
        assert item['score']==40 and item['trend_bonus']==0 and item['base_score']==40


def test_access_history_and_bound_cursor(database,session,settings,accounts):
    data=prepare(session,accounts)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        payload=body(run_ids(c,settings,accounts,data));base=path(accounts)
        h=headers(settings,accounts.admin);worker=headers(settings,accounts.worker)
        assert c.post(base,json=payload).status_code==401
        assert c.post(base,json=payload,headers=worker).status_code==403
        assert c.post(base,json=payload,headers=headers(settings,accounts.operator)).status_code==404
        assert c.post(base,json=payload,headers=headers(settings,accounts.outsider)).status_code==404
        assert c.post(base,json=payload,headers=h).status_code==201
        assert c.get(base+'/'+payload['id'],headers=headers(settings,accounts.outsider)).status_code==404
        assert c.get(base+'/'+str(uuid4()),headers=h).status_code==404
        other=f'/api/v1/farms/{accounts.other_farm.id}/inspection-plans'
        assert c.get(other,headers=headers(settings,accounts.outsider)).json()['items']==[]
        assert c.get(other+'/'+payload['id'],headers=headers(settings,accounts.outsider)).status_code==404
        assert c.post(base,json={**payload,'id':str(uuid4())},headers=h).status_code==201
        page=c.get(base+'?limit=1',headers=worker).json()
        cursor=page['next_cursor'];assert cursor
        nextpage=c.get(base,params={'limit':1,'cursor':cursor},headers=worker)
        assert nextpage.status_code==200 and nextpage.json()['items'][0]['id']!=page['items'][0]['id']
        assert c.get(base,params={'limit':1,'cursor':cursor},headers=h).status_code==400
        for query,code in [('cursor=bad',400),('limit=101',422),('limit=1&limit=2',422),('extra=1',422)]:
            assert c.get(base+'?'+query,headers=h).status_code==code


def test_ambiguous_missing_foreign_and_outdated_analyses(database,session,settings,accounts):
    data=prepare(session,accounts)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        ids=run_ids(c,settings,accounts,data);h=headers(settings,accounts.admin)
        duplicate=analyze(c,settings,accounts,data.pasture.id).json()['id']
        for values,code in [(ids+[duplicate],409),([ids[0]]*3,409),([str(uuid4())]+ids[1:],404)]:
            assert c.post(path(accounts),json=body(values),headers=h).status_code==code
        response=c.post(path(accounts),json=body(ids,as_of=(ASOF+timedelta(minutes=1)).isoformat()),headers=h)
        assert response.status_code==409
        session.get(Farm,accounts.farm.id).sync_revision+=1;session.flush()
        response=c.post(path(accounts),json=body(ids),headers=h)
        assert response.status_code==409 and response.json()['error']['code']=='ANALYSIS_OUTDATED'


def test_setting_versions_snapshot_and_replay_after_changes(database,session,settings,accounts):
    data=prepare(session,accounts)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        payload=body(run_ids(c,settings,accounts,data));h=headers(settings,accounts.admin)
        result=c.post(path(accounts),json=payload,headers=h);assert result.status_code==201,result.text
        policy=c.get(path(accounts)+'/settings',headers=headers(settings,accounts.worker)).json()
        policy['parameters']['water_level_score']=10
        write=dict(expected_version=0,parameters=policy['parameters'])
        assert c.put(path(accounts)+'/settings',json=write,headers=headers(settings,accounts.worker)).status_code==403
        assert c.put(path(accounts)+'/settings',json=write,headers=h).json()['version']==1
        assert c.put(path(accounts)+'/settings',json=write,headers=h).status_code==409
        assert c.post(path(accounts),json={**payload,'id':str(uuid4())},headers=h).status_code==409
        assert c.post(path(accounts),json=payload,headers=h).json()==result.json()
        updated=c.post(path(accounts),json={**payload,'id':str(uuid4()),'expected_settings_version':1},headers=h)
        assert updated.status_code==201 and updated.json()['items'][0]['score']==25


def test_atomic_rollback_and_database_checks(database,session,settings,accounts):
    data=prepare(session,accounts)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        payload=PlanRequest.model_validate(body(run_ids(c,settings,accounts,data)))
    service=PlanningService(session,Access(accounts.farm.id,accounts.admin.id,'admin'))
    with pytest.raises(RuntimeError),session.begin_nested():
        report,created=service.create(payload)
        assert created
        raise RuntimeError('Помилка до commit')
    assert session.get(InspectionPlan,(accounts.farm.id,payload.id)) is None
    assert not session.scalars(select(InspectionPlanItem).where(InspectionPlanItem.plan_id==payload.id)).all()
    assert not session.scalars(select(AuditEvent).where(AuditEvent.target_id==payload.id)).all()
    report,_=service.create(payload)
    with pytest.raises(IntegrityError),session.begin_nested():
        session.execute(text('UPDATE inspection_plan_items SET score=1 WHERE plan_id=:id'),{'id':payload.id})
    with pytest.raises(IntegrityError),session.begin_nested():
        session.execute(text("UPDATE inspection_plan_items SET priority='LOW' WHERE plan_id=:id"),{'id':payload.id})


def test_plan_migration_preserves_analytics(engine):
    from conftest import migrate
    with engine.connect() as connection:
        tx=connection.begin()
        try:
            migrate(connection,'0003_lab3_analytics',downgrade=True)
            names=inspect(connection).get_table_names()
            assert len(names)==24 and 'analysis_runs' in names and 'inspection_plans' not in names
            migrate(connection)
            assert len(inspect(connection).get_table_names())==27
        finally: tx.rollback()


def test_trend_direction_uses_actual_threshold_snapshot():
    item=source(state='NORMAL',trend='DOWN')
    item['parameters']['thresholds']['air_temperature_c']={'minimum':'10','maximum':None}
    assert score_object({'air_temperature_c':item},[],PlanningParameters())['score']==15
    item['findings']['weekly']['trend']='UP'
    assert score_object({'air_temperature_c':item},[],PlanningParameters())['score']==0


def test_station_problem_follows_current_historical_deployment(database,session,settings,accounts):
    from pasture_db.models import StationDeployment
    now=datetime.now(timezone.utc)
    old=prepare(session,accounts,{'water_level_pct':[50]*3,'soil_moisture_pct':[50]*3,'air_temperature_c':[20]*3})
    new=prepare(session,accounts,{'water_level_pct':[50]*3,'soil_moisture_pct':[50]*3,'air_temperature_c':[20]*3})
    old.deployment.ends_at=now-timedelta(minutes=10);session.flush()
    placement=StationDeployment(farm_id=accounts.farm.id,station_id=old.station.id,pasture_id=new.pasture.id,
        starts_at=now-timedelta(minutes=10))
    session.add(placement);session.flush()
    problem=add_issue(session,accounts,old,pasture_id=None,station_id=old.station.id)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.post(path(accounts),json=body(run_ids(c,settings,accounts,old)+run_ids(c,settings,accounts,new)),headers=headers(settings,accounts.admin))
        assert response.status_code==201,response.text
        items={i['object_id']:i for i in response.json()['items']}
        assert items[str(old.pasture.id)]['score']==0
        assert items[str(new.pasture.id)]['score']==20
        evidence=items[str(new.pasture.id)]['evidence']['issues'][0]
        assert evidence['id']==str(problem.id) and evidence['deployment_id']==str(placement.id)


def test_quality_exclusions_action_without_fake_score(database,session,settings,accounts):
    normal={'water_level_pct':[50]*3,'soil_moisture_pct':[50]*3,'air_temperature_c':[20]*3}
    data=prepare(session,accounts,normal)
    seed(session,accounts,[{'age':1,'value':90,'quality':'suspect'}],pasture=data.pasture,
         station=data.station,deployment=data.deployment)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.post(path(accounts),json=body(run_ids(c,settings,accounts,data)),headers=headers(settings,accounts.admin))
        assert response.status_code==201,response.text
        item=response.json()['items'][0]
        assert item['score']==0
        assert any('якість' in action for action in item['recommended_actions'])


@pytest.mark.parametrize('parameters',[{'water_level_score':True},{'issue_bonus':-1},{'stale_score':101},{'unknown':1}])
def test_invalid_planning_settings(database,settings,accounts,parameters):
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.put(path(accounts)+'/settings',json=dict(expected_version=0,parameters=parameters),headers=headers(settings,accounts.admin))
        assert response.status_code==422


def test_corrupt_policy_and_archived_object_fail_closed(database,session,settings,accounts):
    data=prepare(session,accounts)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        ids=run_ids(c,settings,accounts,data);h=headers(settings,accounts.admin)
        row=SystemSetting(scope='farm',farm_id=accounts.farm.id,key=SETTING_KEY,value={'issue_bonus':False})
        session.add(row);session.flush()
        assert c.get(path(accounts)+'/settings',headers=h).status_code==503
        assert c.post(path(accounts),json=body(ids),headers=h).status_code==503
        response=c.put(path(accounts)+'/settings',headers=h,json=dict(expected_version=1,parameters=PlanningParameters().model_dump()))
        assert response.status_code==200
        data.pasture.archived_at=datetime.now(timezone.utc);session.flush()
        response=c.post(path(accounts),json=body(ids,expected_settings_version=2),headers=h)
        assert response.status_code==409 and response.json()['error']['code']=='OBJECT_UNAVAILABLE'


def test_water_point_separate_item_does_not_inherit_parent_issue(database,session,settings,accounts):
    from decimal import Decimal
    from pasture_db.models import WaterPoint
    data=prepare(session,accounts,{'water_level_pct':[50]*3,'soil_moisture_pct':[50]*3,'air_temperature_c':[20]*3})
    water=WaterPoint(farm_id=accounts.farm.id,pasture_id=data.pasture.id,name='Поїлка',code='W',latitude=Decimal('50'),longitude=Decimal('36'))
    session.add(water);session.flush()
    water_data=seed(session,accounts,[{'age':10,'value':10}],pasture=data.pasture,water=water)
    add_issue(session,accounts,data)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        ids=run_ids(c,settings,accounts,data)
        for metric in ['water_level_pct','soil_moisture_pct','air_temperature_c']:
            response=analyze(c,settings,accounts,water.id,metric,kind='water_point')
            assert response.status_code==201,response.text
            ids.append(response.json()['id'])
        response=c.post(path(accounts),json=body(ids),headers=headers(settings,accounts.admin))
        assert response.status_code==201,response.text
        items={i['object_type']:i for i in response.json()['items']}
        assert items['pasture']['score']==20
        assert items['water_point']['score']==60 and items['water_point']['issue_bonus']==0


def test_demo_and_concurrent_http_replay(engine,settings):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import UUID
    from pasture_db.database import Database
    from pasture_db.security import issue_user_token
    from pasture_lab3.planning.demo import run_demo
    with Database(engine.url) as db:
        with TestClient(create_app(settings,db),base_url='https://testserver') as c:
            result=run_demo(db,c,ASOF)
        assert [i['score'] for i in result['items']]==[95,60,45,40,20,0]
        farm_id=UUID(result['farm_id'])
        with db.sessions.begin() as session:
            original=session.get(InspectionPlan,(farm_id,UUID(result['plan_id'])))
            user_id=original.requested_by
            items=session.scalars(select(InspectionPlanItem).where(InspectionPlanItem.farm_id==farm_id)).all()
            ids=[str(getattr(item,column)) for item in items for column in
                 ['water_analysis_run_id','soil_analysis_run_id','temperature_analysis_run_id']]
        payload=body(ids);barrier=Barrier(2)
        token=issue_user_token(settings,user_id)
        concurrent_app=create_app(settings,db)
        def send(_):
            with TestClient(concurrent_app,base_url='https://testserver') as client:
                barrier.wait(timeout=10)
                response=client.post(f'/api/v1/farms/{farm_id}/inspection-plans',json=payload,
                                    headers={'Authorization':'Bearer '+token})
                return response.status_code,response.json()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(send,range(2)))
        assert sorted(code for code,_ in results)==[200,201],results
        assert results[0][1]==results[1][1]
        with db.sessions.begin() as session:
            assert session.scalar(select(func.count()).select_from(InspectionPlanItem).where(InspectionPlanItem.farm_id==farm_id,InspectionPlanItem.plan_id==UUID(payload['id'])))==6
            assert session.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.farm_id==farm_id,AuditEvent.target_id==UUID(payload['id'])))==1


def test_plan_uniqueness_and_cross_farm_source_fk(database,session,settings,accounts):
    data=prepare(session,accounts)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.post(path(accounts),json=body(run_ids(c,settings,accounts,data)),headers=headers(settings,accounts.admin))
        assert response.status_code==201,response.text
    item=session.scalar(select(InspectionPlanItem).where(InspectionPlanItem.farm_id==accounts.farm.id))
    values={column.name:getattr(item,column.name) for column in InspectionPlanItem.__table__.columns if column.name!='id'}
    with pytest.raises(IntegrityError),session.begin_nested():
        session.add(InspectionPlanItem(**values));session.flush()
    foreign=Pasture(farm_id=accounts.other_farm.id,code='FOREIGN',name='Чужа ділянка')
    session.add(foreign);session.flush()
    foreign_run=AnalysisRun(farm_id=accounts.other_farm.id,requested_by=accounts.outsider.id,pasture_id=foreign.id,
        metric_code='water_level_pct',as_of=ASOF,watermark=0,settings_version=0,
        parameters=AnalyticsParameters().model_dump(mode='json'),algorithm_version='hourly-median-ols-v1')
    session.add(foreign_run);session.flush()
    with pytest.raises(IntegrityError),session.begin_nested():
        session.execute(text('UPDATE inspection_plan_items SET water_analysis_run_id=:run WHERE id=:id'),{'run':foreign_run.id,'id':item.id})


def test_problem_limit_no_partial_plan(database,session,settings,accounts,monkeypatch):
    from pasture_lab3.planning import repository
    data=prepare(session,accounts)
    add_issue(session,accounts,data);add_issue(session,accounts,data)
    monkeypatch.setattr(repository,'MAX_ISSUES',1)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.post(path(accounts),json=body(run_ids(c,settings,accounts,data)),headers=headers(settings,accounts.admin))
        assert response.status_code==413,response.text
    assert not session.scalars(select(InspectionPlan).where(InspectionPlan.farm_id==accounts.farm.id)).all()


def test_analysis_parameter_change_requires_new_runs(database,session,settings,accounts):
    data=prepare(session,accounts)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        ids=run_ids(c,settings,accounts,data);h=headers(settings,accounts.admin)
        response=c.put(f'/api/v1/farms/{accounts.farm.id}/analytics/settings',headers=h,
            json=dict(expected_version=0,parameters=AnalyticsParameters().model_dump(mode='json')))
        assert response.status_code==200
        response=c.post(path(accounts),json=body(ids),headers=h)
        assert response.status_code==409 and response.json()['error']['code']=='ANALYSIS_OUTDATED'
