"""OpenRouter перевіряється виключно через MockTransport, без зовнішньої мережі."""
import json
import secrets
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from pasture_lab3.app import create_app
from pasture_lab3.llm.config import LLMSettings
from pasture_lab3.llm.context import fallback
from pasture_lab3.llm.models import LLMGeneration
from pasture_lab3.llm.providers import OpenAICompatibleProvider
from pasture_lab3.planning.models import InspectionPlanItem
from test_llm import saved_plan
from test_web import login,token


def config(**extra):
    return LLMSettings(provider='openai-compatible',base_url='https://openrouter.ai/api/v1',
        model='openrouter/free',timeout_seconds=60,api_key=secrets.token_urlsafe(24),
        min_interval_seconds=0,**extra)


def test_exact_config_and_free_model_guard(monkeypatch):
    for name,value in dict(LLM_PROVIDER='openai-compatible',LLM_MODEL='openrouter/free',
            LLM_BASE_URL='https://openrouter.ai/api/v1',LLM_TIMEOUT_SECONDS='60',LLM_ALLOW_EXTERNAL='1').items():
        monkeypatch.setenv(name,value)
    cfg=LLMSettings.from_env()
    assert cfg.provider=='openai-compatible' and cfg.timeout_seconds==60 and cfg.allow_external
    for options in [dict(provider='openrouter'),dict(timeout_seconds=61),
                    dict(base_url=cfg.base_url,model='paid/model')]:
        with pytest.raises(ValidationError): LLMSettings(**options)


@pytest.mark.parametrize('mode,expected', [('success','OK'),('fabricated','EVIDENCE_MISMATCH'),
    ('timeout','PROVIDER_TIMEOUT'),('rate','PROVIDER_ERROR')])
def test_manual_web_consent_evidence_and_real_model(database,settings,accounts,saved_plan,mode,expected):
    calls=[]
    cfg=config(allow_external=True,plan_hourly_limit=10)
    def handler(request):
        calls.append(request)
        assert str(request.url)=='https://openrouter.ai/api/v1/chat/completions'
        assert request.headers['authorization']=='Bearer '+cfg.api_key.get_secret_value()
        payload=json.loads(request.content)
        assert payload['model']=='openrouter/free' and payload['max_tokens']==8192
        assert payload['response_format']['type']=='json_schema' and 'tools' not in payload
        assert payload['response_format']['json_schema']['strict'] is True
        assert payload['provider']=={'require_parameters':True}
        assert request.extensions['timeout']['read']==60
        context=json.loads(payload['messages'][1]['content'])
        assert 'secret@example.invalid' not in json.dumps(context)
        if mode=='timeout': raise httpx.ReadTimeout('synthetic-error')
        if mode=='rate': return httpx.Response(429,json={'error':{'message':'synthetic-error'}})
        reply=fallback(context).model_dump(mode='json')
        if mode=='fabricated': reply['items'][0]['evidence_ids'].append(str(uuid4()))
        return httpx.Response(200,json={'model':'synthetic/free-model:free',
            'choices':[{'finish_reason':'stop','message':{'content':json.dumps(reply)}}]})
    provider=OpenAICompatibleProvider(cfg,transport=httpx.MockTransport(handler))
    def scores():
        with database.sessions() as session:
            return [(r.id,r.rank,r.score,r.priority) for r in session.scalars(select(InspectionPlanItem).order_by(InspectionPlanItem.id))]
    before=scores()
    with TestClient(create_app(settings,database,llm_settings=cfg,llm_provider=provider),base_url='https://testserver') as client:
        login(client,accounts,accounts.admin)
        page=client.get('/inspections')
        assert page.status_code==200 and 'name="allow_external"' in page.text and not calls
        data=dict(farm_id=str(accounts.farm.id),plan_id=saved_plan['id'],id=str(uuid4()))
        assert client.post('/farm-actions/llm',data={**data,'allow_external':'1'},follow_redirects=False).status_code==403
        data['csrf_token']=token(page)
        # Немає checkbox — немає мережевого запиту навіть із налаштованим ключем.
        assert client.post('/farm-actions/llm',data=data,follow_redirects=False).status_code==303 and not calls
        data.update(id=str(uuid4()),allow_external='1')
        for _ in range(2):
            assert client.post('/farm-actions/llm',data=data,follow_redirects=False).status_code==303
        assert len(calls)==1
        with database.sessions() as session:
            row=session.get(LLMGeneration,(accounts.farm.id,data['id']))
            assert row.validation['code']==expected
            assert row.status==('succeeded' if mode=='success' else 'fallback')
            if mode in {'success','fabricated'}:
                assert row.model=='synthetic/free-model:free'
                assert row.validation['requested_model']=='openrouter/free'
        shown=client.get('/inspections').text
        assert ('Доповнення реальної LLM' if mode=='success' else 'Резервний режим за правилами') in shown
        assert cfg.api_key.get_secret_value() not in shown
        login(client,accounts,accounts.worker)
        data.update(csrf_token=token(client.get('/inspections')),id=str(uuid4()))
        assert client.post('/farm-actions/llm',data=data,follow_redirects=False).status_code==403
        login(client,accounts,accounts.admin)
        data.update(csrf_token=token(client.get('/inspections')),farm_id=str(accounts.other_farm.id))
        assert client.post('/farm-actions/llm',data=data,follow_redirects=False).status_code==404
        assert len(calls)==1
    assert scores()==before


def test_disabled_server_rejects_forged_web_consent(database,settings,accounts,saved_plan):
    cfg=config(allow_external=False)
    provider=OpenAICompatibleProvider(cfg,transport=httpx.MockTransport(lambda _:pytest.fail('Заборонений виклик')))
    with TestClient(create_app(settings,database,llm_settings=cfg,llm_provider=provider),base_url='https://testserver') as client:
        login(client,accounts,accounts.admin)
        page=client.get('/inspections')
        assert 'name="allow_external"' not in page.text
        result=client.post('/farm-actions/llm',data=dict(csrf_token=token(page),farm_id=str(accounts.farm.id),
            plan_id=saved_plan['id'],id=str(uuid4()),allow_external='1'),follow_redirects=False)
        assert result.status_code==403


def test_launcher_preserves_explicit_llm_settings(tmp_path,monkeypatch):
    from pasture_lab3 import dev
    from dotenv import dotenv_values
    monkeypatch.setattr(dev,'load_local_env',lambda:None)
    values=dict(DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5434/pasture_lab3',
        PGPASSWORD=secrets.token_urlsafe(24),API_SECRET_KEY=secrets.token_urlsafe(48),
        LLM_PROVIDER='openai-compatible',LLM_ALLOW_EXTERNAL='1',LLM_MODEL='openrouter/free')
    for key,value in values.items(): monkeypatch.setenv(key,value)
    content=''.join(key+'='+value+'\n' for key,value in values.items())
    (tmp_path/'.env').write_text(content,encoding='utf-8')
    (tmp_path/'.env.example').write_text('',encoding='utf-8')
    dev.setup(root=tmp_path,reader=lambda _:pytest.fail('Непотрібний запит секрету'))
    result=dotenv_values(tmp_path/'.env')
    assert all(result[key]==value for key,value in values.items())
    monkeypatch.setattr(dev,'ROOT',tmp_path)
    import uvicorn
    monkeypatch.setattr(uvicorn,'run',lambda *args,**kwargs:None)
    assert dev.main(['serve','--instance','a'*32])==0
    import os
    assert os.environ['LLM_PROVIDER']=='openai-compatible' and os.environ['LLM_ALLOW_EXTERNAL']=='1'
