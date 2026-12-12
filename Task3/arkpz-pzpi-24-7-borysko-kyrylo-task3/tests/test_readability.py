"""Цільова перевірка представлення: вихідні дані й оцінки залишаються незмінними."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import os
from pathlib import Path
import secrets
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from pasture_db.models import Measurement
from pasture_lab3.app import create_app
from pasture_lab3.demo_seed import run_seed, EMAILS, FARM_ID, demo_id
from pasture_lab3.llm.config import LLMSettings
from pasture_lab3.planning.models import InspectionPlanItem
from pasture_lab3.web.formatting import number, measurement, map_markers, plan_warnings
from pasture_lab3.web.routes import templates
from test_web import token


@pytest.mark.parametrize('raw,expected', [
    (Decimal('12.345'), '12,35'), (Decimal('-0.001'), '0,00'),
    ('1234.5', '1\u00a0234,50'), (None, '—'), ('NaN', '—'), ('invalid', '—'),
])
def test_numbers_are_display_only(raw, expected):
    before = str(raw)
    assert number(raw) == expected
    assert str(raw) == before
    assert measurement(None, 'water_level_pct') == 'Немає даних'
    assert measurement('32', 'air_temperature_c') == '32,00 °C'


@pytest.mark.parametrize('raw,zone,expected', [
    ('2026-01-15T12:34:56Z', 'Europe/Kyiv', '15.01.2026, 14:34 (UTC+02:00)'),
    (datetime(2026,7,15,12,34,tzinfo=timezone.utc), 'Europe/Kyiv', '15.07.2026, 15:34 (UTC+03:00)'),
    ('2026-01-15T12:34:00Z', 'invalid-zone', '15.01.2026, 12:34 (UTC+00:00)'),
    (None, 'Europe/Kyiv', '—'), ('invalid', 'UTC', '—'),
])
def test_dates_use_farm_timezone(raw, zone, expected):
    template = templates.env.from_string('{{ value|localtime }}')
    assert template.render(value=raw, farm=SimpleNamespace(timezone=zone)) == expected


def test_markers_keep_coordinates_and_warnings_stay_visible():
    rows = [dict(kind='Станція',name='<Об’єкт>',lat=50.1234567,lon=36.1,
                 info='Рівень води, %: 19.345; Температура повітря, °C: немає даних')]
    before = deepcopy(rows)
    shown = map_markers(rows)
    assert rows == before and shown[0]['lat'] == rows[0]['lat']
    assert shown[0]['name'] == rows[0]['name']
    assert shown[0]['info'] == 'Рівень води: 19,35 %; Температура повітря: Немає даних'
    assert plan_warnings({'reasons':[{'code':'STALE'}], 'evidence':{}}) == ['Застарілі дані']


def test_real_pages_render_saved_evidence_without_mutating_data(database,settings,accounts,tmp_path):
    passwords={kind:secrets.token_urlsafe(24) for kind in EMAILS}
    run_seed(database,settings,accounts.operator.email,passwords,private_root=tmp_path/'simulator')
    def snapshot():
        with database.sessions() as session:
            measurements=[(r.id,r.value,r.measured_at,r.received_at) for r in session.scalars(
                select(Measurement).order_by(Measurement.id))]
            plans=[(r.id,r.score,r.priority,r.rank,deepcopy(r.evidence)) for r in session.scalars(
                select(InspectionPlanItem).order_by(InspectionPlanItem.id))]
            return measurements,plans
    before=snapshot()
    with TestClient(create_app(settings,database,llm_settings=LLMSettings()),base_url='https://testserver') as client:
        assert client.post('/login',data=dict(email=EMAILS['admin'],password=passwords['admin'],
            csrf_token=token(client.get('/login'))),follow_redirects=False).status_code==303
        pages={}
        for path in ['/', '/map', '/stations', '/stations/'+str(demo_id('station-0')), '/inspections', '/admin']:
            response=client.get(path,params={'farm_id':str(FARM_ID)})
            assert response.status_code==200,response.text
            assert 'Pasture Monitor' in response.text
            pages[path]=response.text
        plan=pages['/inspections']
        assert 'class="plan-card panel"' in plan and 'compact-table' in plan
        assert 'Причини нарахування балів' in plan and 'Рекомендовані дії' in plan
        assert 'Технічні ідентифікатори' in plan and 'Пов’язані проблеми' in plan
        assert 'UTC+0' in plan and 'Немає придатних даних' in plan and 'Застарілі дані' in plan
        assert 'None' not in plan and '>null<' not in plan
        assert 'data-markers' in pages['/map'] and '403 Access blocked' not in pages['/map']
        assert 'id="map-objects"' in pages['/map'] and 'map-symbol water' in pages['/map']
        if os.environ.get('READABILITY_CAPTURE_DIR'):
            folder=Path(os.environ['READABILITY_CAPTURE_DIR']);folder.mkdir(parents=True,exist_ok=True)
            for path,name in [('/', 'overview'),('/map','map'),('/inspections','inspections')]:
                (folder/(name+'.html')).write_text(pages[path],encoding='utf-8')
    assert snapshot()==before
