"""Обчислення та PostgreSQL/HTTP: межі часу, якість, історія й ізоляція."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import secrets
from types import SimpleNamespace
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,text
from sqlalchemy.exc import IntegrityError
from pasture_db.models import Pasture,WaterPoint,Station,StationDeployment,Measurement,Farm
from pasture_db.security import issue_user_token
from pasture_lab3.app import create_app
from pasture_lab3.analytics.calculations import calculate
from pasture_lab3.analytics.schemas import AnalyticsParameters,AnalyticsThreshold
from pasture_lab3.analytics.models import AnalysisRun,AnalysisFinding
from pasture_lab3.analytics.demo import run_demo
from pasture_lab3.models import SystemSetting,AuditEvent
from pasture_lab3.analytics.service import AnalyticsService,SETTING_KEY
from pasture_db.services import Access

ASOF=datetime(2026,12,1,12,tzinfo=timezone.utc)


def point(age,value,**kw):
    return dict(id=uuid4(),station_id=uuid4(),deployment_id=uuid4(),value=Decimal(str(value)),
        measured_at=ASOF-timedelta(minutes=age),received_at=ASOF-timedelta(minutes=age)+timedelta(seconds=1),
        quality='valid',time_quality='synced',placement_valid=True,**kw)


def calc(rows,**kw):
    return calculate(rows,rows[-1] if rows else None,bool(rows),as_of=ASOF,hours=24,
        rule=AnalyticsThreshold(minimum='0'),max_age_minutes=60,**kw)


@pytest.mark.parametrize('values,direction,slope',[
    ([10,20,30],'UP','10'),([30,20,10],'DOWN','-10'),([20,20,20],'FLAT','0'),
    ([20,Decimal('20.05'),Decimal('20.10')],'FLAT','0.05'),
])
def test_exact_statistics_and_ols(values,direction,slope):
    rows=[point(age,value) for age,value in zip([180,120,10],values)]
    result=calc(rows)
    assert result['usable_count']==3 and result['excluded_count']==0
    assert result['minimum']==min(values) and result['maximum']==max(values)
    assert result['mean']==sum(Decimal(str(v)) for v in values)/3
    assert result['slope_per_hour']==Decimal(slope) and result['trend']==direction


@pytest.mark.parametrize('ages',[[10],[20,10],[30,20,10],[90,80,30]])
def test_insufficient_hourly_coverage(ages):
    result=calc([point(a,30) for a in ages])
    assert result['trend']=='INSUFFICIENT_DATA'
    assert result['slope_per_hour'] is None and result['trend_delta'] is None
    assert result['state']=='NORMAL'


def test_hourly_median_is_not_sampling_frequency_weighted():
    rows=[point(a,v) for a,v in [(180,0),(175,0),(170,100),(120,10),(10,20)]]
    result=calc(rows)
    assert result['mean']==26 and result['slope_per_hour']==10 and result['trend_delta']==20


@pytest.mark.parametrize('age,state',[(60,'NORMAL'),(61,'STALE')])
def test_freshness_inclusive_boundary(age,state):
    assert calc([point(age,50)])['state']==state


def test_determinism_with_shuffled_input_and_mean_rounding():
    rows=[point(180,'1'),point(120,'1'),point(10,'2')]
    a=calc(rows)
    b=calculate(list(reversed(rows)),rows[-1],True,as_of=ASOF,hours=24,
        rule=AnalyticsThreshold(minimum='0'),max_age_minutes=60)
    assert a==b and a['mean']==Decimal('1.333333')


def seed(session,accounts,points,*,metric='water_level_pct',pasture=None,water=None,station=None,
         deployment=None,starts=None,ends=None):
    farm=session.get(Farm,accounts.farm.id)
    if pasture is None:
        pasture=Pasture(farm_id=farm.id,code=uuid4().hex,name='Ділянка')
        session.add(pasture);session.flush()
    if station is None:
        station=Station(farm_id=farm.id,code=uuid4().hex,hardware_uid=uuid4().hex,name='Станція',public_key=secrets.token_bytes(32))
        session.add(station);session.flush()
    if deployment is None:
        deployment=StationDeployment(farm_id=farm.id,station_id=station.id,pasture_id=pasture.id,
            water_point_id=water.id if water else None,starts_at=starts or ASOF-timedelta(days=10),ends_at=ends)
        session.add(deployment);session.flush()
    farm.sync_revision+=1
    rows=[]
    for seq,item in enumerate(points):
        spec=dict(item);age=spec.pop('age');value=spec.pop('value')
        row=Measurement(farm_id=farm.id,station_id=station.id,deployment_id=deployment.id,metric_code=metric,
            id=uuid4(),boot_id=uuid4(),sample_seq=seq,value=Decimal(str(value)),measured_at=ASOF-timedelta(minutes=age),
            received_at=spec.pop('received_at',ASOF-timedelta(seconds=1)),ingest_revision=farm.sync_revision,
            signature=b'x'*64,quality=spec.pop('quality','valid'),time_quality=spec.pop('time_quality','synced'),transport='direct',**spec)
        session.add(row);rows.append(row)
    session.flush()
    return SimpleNamespace(pasture=pasture,water=water,station=station,deployment=deployment,rows=rows)


def headers(settings,user): return {'Authorization':'Bearer '+issue_user_token(settings,user.id)}


def analyze(client,settings,accounts,target,metric='water_level_pct',as_of=ASOF,kind='pasture',user=None):
    return client.post(f'/api/v1/farms/{accounts.farm.id}/analytics/runs',headers=headers(settings,user or accounts.admin),
        json={'object_type':kind,'object_id':str(target),'metric_code':metric,'as_of':as_of.isoformat()})


def findings(response):
    assert response.status_code==201,response.text
    return {f['period']:f for f in response.json()['findings']}


@pytest.mark.parametrize('metric,value,expected',[
    ('water_level_pct','19.999','WARNING'),('water_level_pct','20.000','NORMAL'),('water_level_pct','20.001','NORMAL'),
    ('soil_moisture_pct','24.999','WARNING'),('soil_moisture_pct','25.000','NORMAL'),
    ('air_temperature_c','32.000','NORMAL'),('air_temperature_c','32.001','WARNING'),
])
def test_demo_threshold_boundaries(database,session,settings,accounts,metric,value,expected):
    data=seed(session,accounts,[{'age':10,'value':value}],metric=metric)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        result=findings(analyze(c,settings,accounts,data.pasture.id,metric))
        assert result['daily']['state']==expected
        assert result['daily']['minimum']==str(Decimal(value).quantize(Decimal('.000001')))
        assert result['daily']['trend']=='INSUFFICIENT_DATA'


def test_quality_and_time_excluded_and_stale_not_hidden(database,session,settings,accounts):
    data=seed(session,accounts,[{'age':180,'value':10},{'age':120,'value':15},
        {'age':5,'value':100,'quality':'suspect'},{'age':1,'value':90,'time_quality':'estimated'}])
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        result=findings(analyze(c,settings,accounts,data.pasture.id))['daily']
        assert result['usable_count']==2 and result['excluded_count']==2
        assert result['mean']=='12.500000' and result['state']=='STALE'
        assert result['evidence']['latest_usable']['id']==str(data.rows[1].id)
        assert set(result['evidence']['exclusion_counts'])=={'SUSPECT_QUALITY','ESTIMATED_TIME'}


@pytest.mark.parametrize('samples,reason',[
    ([], 'NO_MEASUREMENTS'),([{'age':5,'value':80,'quality':'suspect'}],'NO_USABLE_MEASUREMENTS'),
    ([{'age':5,'value':80,'time_quality':'estimated'}],'NO_USABLE_MEASUREMENTS'),
])
def test_no_usable_data_never_normal(database,session,settings,accounts,samples,reason):
    data=seed(session,accounts,samples)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        for result in findings(analyze(c,settings,accounts,data.pasture.id)).values():
            assert result['state']=='NO_DATA' and reason in result['reason_codes']
            assert result['usable_count']==0 and result['mean'] is None


def test_old_history_is_stale_even_outside_week(database,session,settings,accounts):
    data=seed(session,accounts,[{'age':9*1440,'value':50}])
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        result=findings(analyze(c,settings,accounts,data.pasture.id))
        assert all(f['state']=='STALE' and f['usable_count']==0 for f in result.values())


def test_half_open_windows_utc_received_at_and_watermark(database,session,settings,accounts):
    data=seed(session,accounts,[{'age':7*1440,'value':1},{'age':1440,'value':10},{'age':10,'value':30},
        {'age':0,'value':100},{'age':1,'value':99,'received_at':ASOF+timedelta(seconds=1)}])
    # Точка, що ще не входить у ревізію господарства, не має потрапити у знімок.
    data.rows[-1].received_at=ASOF-timedelta(seconds=1)
    data.rows[-1].ingest_revision=session.get(Farm,accounts.farm.id).sync_revision+1
    session.flush()
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        first=analyze(c,settings,accounts,data.pasture.id)
        f=findings(first)
        assert f['daily']['usable_count']==2 and f['daily']['mean']=='20.000000'
        assert f['weekly']['usable_count']==3
        shifted=ASOF.astimezone(timezone(timedelta(hours=3)))
        second=findings(analyze(c,settings,accounts,data.pasture.id,as_of=shifted))
        assert f==second
        assert first.json()['as_of'].endswith('Z')


def test_late_delivery_is_not_fresh_or_known_before_receipt(database,session,settings,accounts):
    data=seed(session,accounts,[{'age':180,'value':40,'received_at':ASOF-timedelta(seconds=2)},
                              {'age':1,'value':90,'received_at':ASOF+timedelta(seconds=1)}])
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        result=findings(analyze(c,settings,accounts,data.pasture.id))['daily']
        assert result['state']=='STALE' and result['usable_count']==1 and result['mean']=='40.000000'


def test_historical_movement_and_exclusive_deployment_end(database,session,settings,accounts):
    first=seed(session,accounts,[{'age':120,'value':30},{'age':60,'value':99}],ends=ASOF-timedelta(minutes=60))
    other=Pasture(farm_id=accounts.farm.id,code=uuid4().hex,name='Нова ділянка');session.add(other);session.flush()
    second=seed(session,accounts,[{'age':50,'value':80}],pasture=other,station=first.station,starts=ASOF-timedelta(minutes=60))
    first.station.deactivated_at=datetime.now(timezone.utc)
    first.station.archived_at=first.station.deactivated_at;session.flush()
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        old=findings(analyze(c,settings,accounts,first.pasture.id))['daily']
        new=findings(analyze(c,settings,accounts,other.id))['daily']
        assert old['usable_count']==1 and old['maximum']=='30.000000'
        assert old['excluded_count']==1 and 'INVALID_PLACEMENT_INTERVAL' in old['reason_codes']
        assert new['maximum']=='80.000000' and new['usable_count']==1


def test_objects_and_metric_types_never_mixed(database,session,settings,accounts):
    base=seed(session,accounts,[{'age':10,'value':30}])
    water=WaterPoint(farm_id=accounts.farm.id,pasture_id=base.pasture.id,code=uuid4().hex,name='Поїлка',latitude=Decimal('50'),longitude=Decimal('36'))
    session.add(water);session.flush()
    seed(session,accounts,[{'age':10,'value':5}],pasture=base.pasture,water=water)
    seed(session,accounts,[{'age':10,'value':90}],pasture=base.pasture,metric='soil_moisture_pct')
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        field=findings(analyze(c,settings,accounts,base.pasture.id))['daily']
        trough=findings(analyze(c,settings,accounts,water.id,kind='water_point'))['daily']
        assert field['mean']=='30.000000' and field['usable_count']==1
        assert trough['mean']=='5.000000' and trough['state']=='WARNING'


def test_policy_versioning_snapshots_permissions_and_reads(database,session,settings,accounts):
    data=seed(session,accounts,[{'age':70,'value':30}])
    base=f'/api/v1/farms/{accounts.farm.id}/analytics'
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        initial=analyze(c,settings,accounts,data.pasture.id); assert findings(initial)['daily']['state']=='STALE'
        policy=c.get(base+'/settings',headers=headers(settings,accounts.worker)).json()
        policy['parameters']['max_age_minutes']=120
        policy['parameters']['thresholds']['water_level_pct']['minimum']='35'
        body={'expected_version':0,'parameters':policy['parameters']}
        assert c.put(base+'/settings',json=body,headers=headers(settings,accounts.worker)).status_code==403
        saved=c.put(base+'/settings',json=body,headers=headers(settings,accounts.admin));assert saved.status_code==200,saved.text
        assert saved.json()['version']==1
        assert c.put(base+'/settings',json=body,headers=headers(settings,accounts.admin)).status_code==409
        latest=analyze(c,settings,accounts,data.pasture.id);assert findings(latest)['daily']['state']=='WARNING'
        reread=c.get(base+'/runs/'+initial.json()['id'],headers=headers(settings,accounts.worker))
        assert reread.json()==initial.json() and reread.json()['settings_version']==0
        assert c.get(base+'/runs/'+initial.json()['id'],headers=headers(settings,accounts.outsider)).status_code==404
        assert analyze(c,settings,accounts,data.pasture.id,user=accounts.worker).status_code==403
        assert analyze(c,settings,accounts,data.pasture.id,user=accounts.outsider).status_code==404
        assert c.get(base+'/settings').status_code==401
        page=c.get(base+'/runs?limit=1',headers=headers(settings,accounts.worker))
        assert page.status_code==200 and page.json()['next_cursor']
        cursor=page.json()['next_cursor']
        rest=c.get(base+'/runs',params={'limit':1,'cursor':cursor},headers=headers(settings,accounts.worker))
        assert rest.status_code==200 and rest.json()['items'][0]['id']!=page.json()['items'][0]['id']
        assert c.get(base+'/runs',params={'limit':1,'cursor':cursor},headers=headers(settings,accounts.admin)).status_code==400
        assert c.get(base+'/runs?limit=101',headers=headers(settings,accounts.admin)).status_code==422
        assert c.get(base+'/runs?cursor=bad',headers=headers(settings,accounts.admin)).status_code==400


@pytest.mark.parametrize('change',[
    {'max_age_minutes':0},{'max_age_minutes':True},{'max_age_minutes':1441},
    {'thresholds':{}},{'extra':'forbidden'},
])
def test_invalid_policy(change,database,settings,accounts):
    parameters=AnalyticsParameters().model_dump(mode='json');parameters.update(change)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.put(f'/api/v1/farms/{accounts.farm.id}/analytics/settings',headers=headers(settings,accounts.admin),
            json={'expected_version':0,'parameters':parameters})
        assert response.status_code==422,response.text


@pytest.mark.parametrize('bad',['2026-12-01T12:00:00','9999-01-01T00:00:00Z','0001-01-01T00:00:00Z'])
def test_invalid_analysis_time(bad,database,settings,accounts):
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=c.post(f'/api/v1/farms/{accounts.farm.id}/analytics/runs',headers=headers(settings,accounts.admin),
            json={'object_type':'pasture','object_id':str(uuid4()),'metric_code':'water_level_pct','as_of':bad})
        assert response.status_code==422,response.text


def test_synthetic_http_demo(database,settings):
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        result=run_demo(database,c,ASOF)
    assert [r['state'] for r in result['results']]==['NORMAL','WARNING','WARNING','STALE','NO_DATA']


def test_findings_cross_farm_fk_and_shape_constraints(session,accounts):
    with pytest.raises(IntegrityError),session.begin_nested():
        session.execute(text("INSERT INTO analysis_findings(id,farm_id,run_id,period,window_start,window_end,usable_count,excluded_count,trend,state,reason_codes,evidence) VALUES (:id,:farm,:run,'daily',now()-interval '1 day',now(),0,0,'INSUFFICIENT_DATA','NO_DATA','[]','{}')"),
                        {'id':uuid4(),'farm':accounts.farm.id,'run':uuid4()})


def test_snapshot_transaction_rolls_back_with_audit(session,accounts):
    data=seed(session,accounts,[{'age':10,'value':30}])
    from pasture_lab3.analytics.schemas import AnalyticsRunRequest
    service=AnalyticsService(session,Access(accounts.farm.id,accounts.admin.id,'admin'))
    request=AnalyticsRunRequest(object_type='pasture',object_id=data.pasture.id,metric_code='water_level_pct',as_of=ASOF)
    with pytest.raises(RuntimeError),session.begin_nested():
        run_id=service.create(request).id
        assert session.get(AnalysisRun,run_id) is not None
        raise RuntimeError('Синтетична помилка до commit')
    assert session.get(AnalysisRun,run_id) is None
    assert not session.scalars(select(AnalysisFinding).where(AnalysisFinding.run_id==run_id)).all()
    assert not session.scalars(select(AuditEvent).where(AuditEvent.target_id==run_id)).all()


def test_scan_limit_rejects_without_partial_result(database,session,settings,accounts,monkeypatch):
    from pasture_lab3.analytics import repository
    data=seed(session,accounts,[{'age':20,'value':30},{'age':10,'value':40}])
    # Зменшуємо тільки константу ліміту; SQL і відбір залишаються реальними.
    monkeypatch.setattr(repository,'MAX_ROWS',1)
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        response=analyze(c,settings,accounts,data.pasture.id)
        assert response.status_code==413 and response.json()['error']['code']=='ANALYTICS_LIMIT_EXCEEDED'
    assert not session.scalars(select(AnalysisRun).where(AnalysisRun.farm_id==accounts.farm.id)).all()


def test_corrupt_settings_fail_closed_and_can_be_repaired(database,session,settings,accounts):
    data=seed(session,accounts,[{'age':10,'value':30}])
    session.add(SystemSetting(scope='farm',farm_id=accounts.farm.id,key=SETTING_KEY,version=1,
                              value={'max_age_minutes':False},changed_by=accounts.admin.id));session.flush()
    base=f'/api/v1/farms/{accounts.farm.id}/analytics'
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        assert c.get(base+'/settings',headers=headers(settings,accounts.admin)).status_code==503
        assert analyze(c,settings,accounts,data.pasture.id).status_code==503
        response=c.put(base+'/settings',headers=headers(settings,accounts.admin),json={
            'expected_version':1,'parameters':AnalyticsParameters().model_dump(mode='json')})
        assert response.status_code==200 and response.json()['version']==2


def test_foreign_targets_and_foreign_farm_results_not_disclosed(database,session,settings,accounts):
    foreign=Pasture(farm_id=accounts.other_farm.id,code=uuid4().hex,name='Чуже пасовище')
    session.add(foreign);session.flush()
    data=seed(session,accounts,[{'age':10,'value':30}])
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        assert analyze(c,settings,accounts,foreign.id).status_code==404
        assert analyze(c,settings,accounts,uuid4()).status_code==404
        run=analyze(c,settings,accounts,data.pasture.id).json()
        other=f'/api/v1/farms/{accounts.other_farm.id}/analytics'
        h=headers(settings,accounts.outsider)
        assert c.get(other+'/runs/'+run['id'],headers=h).status_code==404
        assert c.get(other+'/runs',headers=h).json()['items']==[]
        assert c.get(other+'/settings',headers=h).json()['version']==0
    # Композитний FK не дозволяє приєднати чужі findings навіть прямим SQL.
    with pytest.raises(IntegrityError),session.begin_nested():
        session.add(AnalysisFinding(farm_id=accounts.other_farm.id,run_id=run['id'],period='daily',
            window_start=ASOF-timedelta(days=1),window_end=ASOF,usable_count=0,excluded_count=0,
            trend='INSUFFICIENT_DATA',state='NO_DATA',reason_codes=[],evidence={}));session.flush()


def test_history_before_placement_and_archived_target(database,session,settings,accounts):
    data=seed(session,accounts,[{'age':120,'value':90},{'age':10,'value':30}],starts=ASOF-timedelta(minutes=60))
    data.pasture.archived_at=datetime.now(timezone.utc);session.flush()
    with TestClient(create_app(settings,database),base_url='https://testserver') as c:
        result=findings(analyze(c,settings,accounts,data.pasture.id))['daily']
        assert result['mean']=='30.000000' and result['excluded_count']==1
        assert result['state']=='NORMAL'


@pytest.mark.parametrize('value',['NaN','Infinity','-1',20.5])
def test_invalid_threshold_values(value):
    from pydantic import ValidationError
    parameters=AnalyticsParameters().model_dump(mode='json')
    parameters['thresholds']['water_level_pct']['minimum']=value
    with pytest.raises(ValidationError): AnalyticsParameters.model_validate(parameters)


def test_analytics_migration_preserves_foundation_and_setting(engine):
    from conftest import migrate
    from sqlalchemy import inspect
    with engine.connect() as connection:
        transaction=connection.begin()
        try:
            connection.execute(text("INSERT INTO system_settings(id,scope,key,value) VALUES (:id,'system','analytics-migration-test','{}')"),{'id':uuid4()})
            migrate(connection,'0002_lab3_foundation',downgrade=True)
            names=inspect(connection).get_table_names()
            assert 'analysis_runs' not in names and 'analysis_findings' not in names and len(names)==22
            assert connection.scalar(text("SELECT count(*) FROM system_settings WHERE key='analytics-migration-test'"))==1
            migrate(connection)
            assert len(inspect(connection).get_table_names())==27
            assert connection.scalar(text("SELECT count(*) FROM system_settings WHERE key='analytics-migration-test'"))==1
        finally: transaction.rollback()
