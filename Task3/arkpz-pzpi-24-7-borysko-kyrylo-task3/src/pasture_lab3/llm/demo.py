"""Локальна ASGI-демонстрація Mock/fallback; жодного зовнішнього LLM виклику."""
import argparse
from datetime import datetime
import json
from uuid import UUID, uuid4
from fastapi.testclient import TestClient
from sqlalchemy import select
from pasture_db.database import Database
from pasture_db.models import Measurement
from pasture_db.security import issue_user_token
from pasture_db.telemetry import aware_utc
from pasture_db.web_config import WebSettings
from ..app import create_app
from ..config import configured_url
from ..planning.demo import run_demo as prepare_plan
from ..planning.models import InspectionPlan
from .config import LLMSettings
from .providers import MockProvider


def run_demo(database, settings, as_of):
    with TestClient(create_app(settings, database, llm_settings=LLMSettings()), base_url='https://testserver') as client:
        prepared = prepare_plan(database, client, as_of)
    farm_id, plan_id = UUID(prepared['farm_id']), UUID(prepared['plan_id'])
    with database.sessions.begin() as session:
        actor = session.get(InspectionPlan, (farm_id, plan_id)).requested_by
        before = [(row.id, row.value, row.measured_at, row.received_at) for row in session.scalars(
            select(Measurement).where(Measurement.farm_id == farm_id).order_by(Measurement.id)).all()]
    headers = {'Authorization': 'Bearer ' + issue_user_token(settings, actor)}
    base = f'/api/v1/farms/{farm_id}/inspection-plans/{plan_id}'
    scenarios = [(None, 'uk', 'OK'), (None, 'en', 'OK'), ('fabricated', 'uk', 'EVIDENCE_MISMATCH'),
                 ('error', 'uk', 'PROVIDER_ERROR'), ('disabled', 'uk', 'LLM_DISABLED')]
    results = []
    original = None
    for fault, language, expected in scenarios:
        config = LLMSettings(provider='disabled' if fault == 'disabled' else 'mock',
                             min_interval_seconds=0, plan_hourly_limit=10)
        provider = None if fault == 'disabled' else MockProvider(fault)
        app = create_app(settings, database, llm_settings=config, llm_provider=provider)
        with TestClient(app, base_url='https://testserver') as client:
            plan = client.get(base, headers=headers)
            plan.raise_for_status()
            original = original or plan.json()
            assert plan.json() == original
            payload = dict(id=str(uuid4()), language=language)
            response = client.post(base+'/llm-generations', headers=headers, json=payload)
            response.raise_for_status()
            supplement = response.json()
            assert supplement['validation']['code'] == expected
            assert [item['score'] for item in supplement['reference_items']] == [95, 60, 45, 40, 20, 0]
            read = client.get(base+'/llm-generations/'+payload['id'], headers=headers)
            read.raise_for_status()
            assert read.json() == supplement
            assert client.post(base+'/llm-generations', headers=headers, json=payload).status_code == 200
            assert client.get(base, headers=headers).json() == original
            results.append(dict(scenario=fault or 'valid_mock', language=language, provider=supplement['provider'],
                model=supplement['model'], status=supplement['status'], validation=supplement['validation'],
                example=supplement['result']['items'][0]))
    with database.sessions.begin() as session:
        after = [(row.id, row.value, row.measured_at, row.received_at) for row in session.scalars(
            select(Measurement).where(Measurement.farm_id == farm_id).order_by(Measurement.id)).all()]
    assert before == after
    return dict(mode='MOCK_ONLY_ASGI_NO_EXTERNAL_LLM', farm_id=str(farm_id), plan_id=str(plan_id),
                original_scores=[95, 60, 45, 40, 20, 0], plan_unchanged=True, measurements_unchanged=True,
                results=results)


def main():
    parser = argparse.ArgumentParser(description='Mock/fallback через TestClient ASGI; це не реальна мовна модель.')
    parser.add_argument('--as-of', required=True)
    args = parser.parse_args()
    as_of = aware_utc(datetime.fromisoformat(args.as_of.replace('Z', '+00:00')))
    settings = WebSettings.from_env()
    with Database(configured_url()) as database:
        print(json.dumps(run_demo(database, settings, as_of), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
