"""Відтворювані синтетичні об’єкти; локальний HTTP, без очищення даних."""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pasture_db.database import Database
from pasture_db.demo import prepare_identity, provision_station
from pasture_db.models import Pasture, Station, Measurement
from pasture_db.repositories import Repository, DeploymentRepository, lock_farm
from pasture_db.telemetry import aware_utc, canonical_measurement
from ..config import configured_url


def run_demo(database, client, as_of):
    as_of = aware_utc(as_of)
    if as_of > datetime.now(timezone.utc) or as_of.year < 1971:
        raise ValueError('as_of має бути 1971..поточний час.')
    identity = prepare_identity(database)
    objects = []
    specs = [
        ('Низька вода, тенденція та проблема', [40, 30, 10], False, True),
        ('Низька вода без тенденції', [10, 10, 10], False, False),
        ('Без телеметрії', None, False, False),
        ('Застаріла телеметрія', [40, 40, 40], True, False),
        ('Лише нерозв’язана проблема', [50, 50, 50], False, True),
        ('Регулярний моніторинг', [50, 50, 50], False, False),
    ]
    for index, (name, water, stale, issue) in enumerate(specs):
        with database.transaction() as session:
            target = Repository(session, Pasture, identity.farm_id, identity.user_id).create(
                code=f'PLAN-{index}', name=name)
        objects.append((target.id, issue))
        if water is None:
            continue
        key = Ed25519PrivateKey.generate()
        with database.transaction() as session:
            station = Repository(session, Station, identity.farm_id, identity.user_id).create(
                hardware_uid='plan-demo-' + uuid4().hex, code=f'S-{index}', name='Синтетична станція',
                public_key=key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
            deployment = DeploymentRepository(session, identity.farm_id, identity.user_id).create(
                station_id=station.id, pasture_id=target.id, starts_at=as_of-timedelta(days=8))
        provision_station(database, identity, station.id)
        with database.transaction() as session:
            farm = lock_farm(session, identity.farm_id)
            farm.sync_revision += 1
            boot, sequence = uuid4(), 0
            series = [('water_level_pct', water), ('soil_moisture_pct', [50]*3), ('air_temperature_c', [20]*3)]
            for metric, values in series:
                for age, value in zip([300, 240, 120] if stale else [180, 120, 10], values):
                    row = dict(id=uuid4(), deployment_id=deployment.id, boot_id=boot, sample_seq=sequence,
                        metric_code=metric, value=Decimal(value), measured_at=as_of-timedelta(minutes=age),
                        quality='valid', time_quality='synced')
                    sequence += 1
                    session.add(Measurement(farm_id=farm.id, station_id=station.id,
                        signature=key.sign(canonical_measurement(farm.id, station.id, row)),
                        received_at=row['measured_at']+timedelta(seconds=5), ingest_revision=farm.sync_revision,
                        transport='direct', **row))
    login = client.post('/api/v1/auth/token', data={'username': identity.email, 'password': identity.password})
    login.raise_for_status()
    headers = {'Authorization': 'Bearer ' + login.json()['access_token']}
    farm_path = f'/api/v1/farms/{identity.farm_id}'
    # Проблеми записуємо через чинний API ДО знімків analysis_run, щоб W збігався.
    for target_id, issue in objects:
        if issue:
            response = client.post(farm_path+'/issues', headers=headers, json=dict(id=str(uuid4()),
                pasture_id=str(target_id), title='Синтетична проблема для огляду', opened_at=as_of.isoformat()))
            response.raise_for_status()
    ids = []
    for target_id, _ in objects:
        for metric in ['water_level_pct', 'soil_moisture_pct', 'air_temperature_c']:
            response = client.post(farm_path+'/analytics/runs', headers=headers, json=dict(
                object_type='pasture', object_id=str(target_id), metric_code=metric, as_of=as_of.isoformat()))
            response.raise_for_status()
            ids.append(response.json()['id'])
    base = farm_path+'/inspection-plans'
    policy = client.get(base+'/settings', headers=headers)
    policy.raise_for_status()
    payload = dict(id=str(uuid4()), as_of=as_of.isoformat(), expected_settings_version=policy.json()['version'],
                   analysis_run_ids=ids)
    response = client.post(base, headers=headers, json=payload)
    response.raise_for_status()
    report = response.json()
    repeated = client.post(base, headers=headers, json=payload)
    repeated.raise_for_status()
    assert repeated.status_code == 200 and repeated.json() == report
    reread = client.get(base+'/'+report['id'], headers=headers)
    reread.raise_for_status()
    assert reread.json() == report
    assert [item['score'] for item in report['items']] == [95, 60, 45, 40, 20, 0]
    return dict(farm_id=str(identity.farm_id), plan_id=report['id'], as_of=report['as_of'],
        issues_as_of=report['issues_as_of'], replay_status=repeated.status_code,
        items=[{k: item[k] for k in ['rank', 'object_type', 'object_id', 'score', 'priority', 'recommended_actions']}
               for item in report['items']])


def main():
    parser = argparse.ArgumentParser(description='Синтетична демонстрація планів оглядів B06–B10')
    parser.add_argument('--base-url', default='http://127.0.0.1:8003')
    parser.add_argument('--as-of', required=True)
    args = parser.parse_args()
    url = urlparse(args.base_url)
    if (url.scheme not in {'http', 'https'} or url.hostname not in {'127.0.0.1', 'localhost', '::1'}
            or url.username or url.password or url.query or url.fragment or url.path not in {'', '/'}):
        parser.error('Дозволено лише локальний HTTP/HTTPS сервер без credentials і додаткового шляху.')
    as_of = aware_utc(datetime.fromisoformat(args.as_of.replace('Z', '+00:00')))
    with Database(configured_url()) as database, httpx.Client(base_url=args.base_url, timeout=30) as client:
        print(json.dumps(run_demo(database, client, as_of), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
