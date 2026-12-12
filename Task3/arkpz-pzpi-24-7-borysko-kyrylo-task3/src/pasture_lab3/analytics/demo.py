"""Синтетичний локальний стенд, нове господарство при кожному запуску; без очищення даних."""
import argparse
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import json
from uuid import uuid4
from urllib.parse import urlparse
import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from pasture_db.database import Database
from pasture_db.demo import prepare_identity,provision_station
from pasture_db.models import Pasture,Station,Measurement
from pasture_db.repositories import Repository,DeploymentRepository,lock_farm
from pasture_db.telemetry import canonical_measurement,aware_utc
from ..config import configured_url


def run_demo(database,client,as_of):
    as_of=aware_utc(as_of)
    if as_of>datetime.now(timezone.utc) or as_of.year<1971:
        raise ValueError('Демонстраційний as_of: 1971..поточний час, із часовим поясом.')
    identity=prepare_identity(database)
    targets=[]
    with database.transaction() as session:
        repo=Repository(session,Pasture,identity.farm_id,identity.user_id)
        for i,name in enumerate(['Свіжі показники','Застарілі показники','Без даних']):
            targets.append(repo.create(code=f'DEMO-{i}',name=name))
    for index,point in enumerate(targets[:2]):
        key=Ed25519PrivateKey.generate()
        with database.transaction() as session:
            station=Repository(session,Station,identity.farm_id,identity.user_id).create(
                hardware_uid='analytics-demo-'+uuid4().hex,code=f'AN-{index}',name='Синтетична станція',
                public_key=key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
            deployment=DeploymentRepository(session,identity.farm_id,identity.user_id).create(
                station_id=station.id,pasture_id=point.id,starts_at=as_of-timedelta(days=8))
            sid,did=station.id,deployment.id
        provision_station(database,identity,sid)
        series=(
            [('water_level_pct',[40,35,32,30,29]),('soil_moisture_pct',[40,30,28,26,24]),('air_temperature_c',[20,24,28,31,33])]
            if index==0 else [('water_level_pct',[55,54,53,52])])
        with database.transaction() as session:
            farm=lock_farm(session,identity.farm_id);farm.sync_revision+=1
            boot=uuid4();seq=0
            for metric,values in series:
                minutes=[9000,4320,180,120,10] if index==0 else [300,240,180,120]
                for age,value in zip(minutes,values):
                    row=dict(id=uuid4(),deployment_id=did,boot_id=boot,sample_seq=seq,metric_code=metric,
                             value=Decimal(value),measured_at=as_of-timedelta(minutes=age),quality='valid',time_quality='synced')
                    seq+=1
                    signature=key.sign(canonical_measurement(identity.farm_id,sid,row))
                    session.add(Measurement(farm_id=farm.id,station_id=sid,signature=signature,received_at=row['measured_at']+timedelta(seconds=5),
                                ingest_revision=farm.sync_revision,transport='direct',**row))
            session.flush()
    auth=client.post('/api/v1/auth/token',data={'username':identity.email,'password':identity.password})
    auth.raise_for_status();headers={'Authorization':'Bearer '+auth.json()['access_token']}
    base=f'/api/v1/farms/{identity.farm_id}/analytics'
    policy=client.get(base+'/settings',headers=headers);policy.raise_for_status()
    saved=client.put(base+'/settings',headers=headers,json={'expected_version':policy.json()['version'],'parameters':policy.json()['parameters']})
    saved.raise_for_status()
    scenarios=[(targets[0],'water_level_pct','NORMAL'),(targets[0],'soil_moisture_pct','WARNING'),
               (targets[0],'air_temperature_c','WARNING'),(targets[1],'water_level_pct','STALE'),
               (targets[2],'water_level_pct','NO_DATA')]
    results=[]
    for point,metric,expected in scenarios:
        response=client.post(base+'/runs',headers=headers,json={'object_type':'pasture','object_id':str(point.id),
            'metric_code':metric,'as_of':as_of.isoformat()})
        response.raise_for_status();report=response.json()
        reread=client.get(base+'/runs/'+report['id'],headers=headers);reread.raise_for_status()
        assert reread.json()==report
        assert all(item['state']==expected for item in report['findings'])
        results.append({'run_id':report['id'],'object_id':str(point.id),'metric_code':metric,'state':expected,
            'periods':[{k:item[k] for k in ['period','usable_count','minimum','maximum','mean','trend','state','reason_codes']} for item in report['findings']]})
    return {'farm_id':str(identity.farm_id),'as_of':as_of.isoformat(),'settings_version':saved.json()['version'],'results':results}


def main():
    parser=argparse.ArgumentParser(description='Синтетична HTTP-демонстрація аналітики ЛБ №3')
    parser.add_argument('--base-url',default='http://127.0.0.1:8003')
    parser.add_argument('--as-of',required=True,help='Фіксований RFC3339 час, наприклад 2026-12-10T12:00:00Z')
    args=parser.parse_args()
    parsed=urlparse(args.base_url)
    if (parsed.scheme not in {'http','https'} or parsed.hostname not in {'127.0.0.1','localhost','::1'}
            or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {'','/'}):
        parser.error('Демонстрація дозволена лише на локальному HTTP/HTTPS сервері без додаткового шляху чи credentials.')
    as_of=aware_utc(datetime.fromisoformat(args.as_of.replace('Z','+00:00')))
    with Database(configured_url()) as database,httpx.Client(base_url=args.base_url,timeout=30) as client:
        print(json.dumps(run_demo(database,client,as_of),ensure_ascii=False,indent=2))


if __name__=='__main__': main()
