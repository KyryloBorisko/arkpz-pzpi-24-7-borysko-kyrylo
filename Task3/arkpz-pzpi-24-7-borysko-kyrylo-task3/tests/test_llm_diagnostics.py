"""Причини відмови — тільки локальні фікстури Chat Completions, без мережі."""
import json
from uuid import uuid4, UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pasture_lab3.app import create_app
from pasture_lab3.llm.context import fallback, validate_reply
from pasture_lab3.llm.models import LLMGeneration
from pasture_lab3.llm.providers import OpenAICompatibleProvider, ProviderFailure
from pasture_lab3.llm.schemas import LLMReply
from test_llm import saved_plan
from test_openrouter_web import config
from test_web import login, token


PRIVATE = 'PRIVATE_RESPONSE_MUST_NOT_BE_STORED'


def context():
    return {'language':'uk','items':[dict(reference={'item_id':str(uuid4())},
        allowed_explanations=['Дані відсутні.'],required_actions=['Оглянути.'],allowed_actions=['Оглянути.'],
        evidence_ids=[],required_warnings=['Немає даних.'])]}


def envelope():
    return {'model':'synthetic/free-model:free','choices':[{'finish_reason':'stop',
        'message':{'content':'{}','reasoning':PRIVATE}}],
        'usage':{'completion_tokens':4096,'completion_tokens_details':{'reasoning_tokens':4000}}}


@pytest.mark.parametrize('mode,reason', [
    ('length','OUTPUT_TOKEN_LIMIT'),('content_filter','CONTENT_FILTER'),('error','PROVIDER_FINISH_ERROR'),
    ('tool_calls','TOOL_CALLS'),('unknown_finish','FINISH_REASON_UNSUPPORTED'),
    ('refusal','MODEL_REFUSAL'),('function','TOOL_CALLS'),('null','CONTENT_EMPTY'),('empty','CONTENT_EMPTY'),
    ('parts','CONTENT_NOT_TEXT'),('array','CONTENT_NOT_OBJECT'),('broken','CONTENT_JSON_INVALID'),
    ('fenced','CONTENT_JSON_INVALID'),('duplicate','CONTENT_JSON_INVALID'),
    ('no_choices','CHOICES_NOT_ARRAY'),('empty_choices','CHOICES_COUNT_INVALID'),
    ('no_message','MESSAGE_NOT_OBJECT'),('choice_error','PROVIDER_CHOICE_ERROR'),
    ('envelope_error','PROVIDER_ENVELOPE_ERROR'),('bad_envelope','ENVELOPE_JSON_INVALID'),
])
def test_specific_rejection_is_safe(mode,reason):
    data=envelope(); choice=data['choices'][0]; message=choice['message']
    if mode in {'length','content_filter','error','tool_calls'}: choice['finish_reason']=mode
    if mode=='unknown_finish': choice['finish_reason']=PRIVATE
    if mode=='refusal': message['refusal']=PRIVATE
    if mode=='function': message['function_call']={'name':PRIVATE}
    if mode=='null': message['content']=None
    if mode=='empty': message['content']='  '
    if mode=='parts': message['content']=[{'type':'text','text':PRIVATE}]
    if mode=='array': message['content']='[]'
    if mode=='broken': message['content']='{"items":['
    if mode=='fenced': message['content']='```json\n{}\n```'
    if mode=='duplicate': message['content']='{"items":[],"items":[]}'
    if mode=='no_choices': data.pop('choices')
    if mode=='empty_choices': data['choices']=[]
    if mode=='no_message': choice.pop('message')
    if mode=='choice_error': choice['error']={'message':PRIVATE}
    if mode=='envelope_error': data['error']={'message':PRIVATE}
    response=httpx.Response(200,content=b'not-json' if mode=='bad_envelope' else json.dumps(data).encode())
    cfg=config(allow_external=True)
    provider=OpenAICompatibleProvider(cfg,transport=httpx.MockTransport(lambda _:response))
    with pytest.raises(ProviderFailure) as caught: provider.generate(context())
    error=caught.value
    assert error.code=='PROVIDER_INVALID_RESPONSE' and error.diagnostics['reason']==reason
    diagnostic=json.dumps(error.diagnostics)+str(error)
    assert PRIVATE not in diagnostic and cfg.api_key.get_secret_value() not in diagnostic
    if mode=='length':
        assert error.diagnostics['finish_reason']=='length'
        assert error.diagnostics['completion_tokens']==4096 and error.diagnostics['reasoning_tokens']==4000


def test_schema_and_prompt_match_local_validation():
    source=context()
    def handler(request):
        payload=json.loads(request.content)
        assert payload['model']=='openrouter/free' and payload['max_tokens']==8192
        assert payload['provider']=={'require_parameters':True}
        structured=payload['response_format']['json_schema']
        assert structured['strict'] is True and structured['schema']==LLMReply.model_json_schema()
        assert structured['schema']['additionalProperties'] is False
        assert 'reference.item_id' in payload['messages'][0]['content']
        data=envelope();data['choices'][0]['message']['content']=json.dumps(fallback(source).model_dump(mode='json'))
        return httpx.Response(200,json=data)
    reply=OpenAICompatibleProvider(config(allow_external=True),transport=httpx.MockTransport(handler)).generate(source)
    assert validate_reply(reply,source)==fallback(source)
    assert reply.response_model=='synthetic/free-model:free'
    # HTTP 200 / JSON Schema не замінюють локальну перевірку доказів чи extra-полів.
    reply['items'][0]['evidence_ids']=[str(uuid4())]
    with pytest.raises(ValueError,match='EVIDENCE_MISMATCH'): validate_reply(reply,source)
    reply['items'][0]['score']=100
    with pytest.raises(ValidationError): validate_reply(reply,source)


@pytest.mark.parametrize('mode,reason',[('length','OUTPUT_TOKEN_LIMIT'),('null','CONTENT_EMPTY')])
def test_diagnostic_saved_and_visible_without_private_body(database,settings,accounts,saved_plan,mode,reason):
    calls=[]
    def handler(request):
        calls.append(request)
        data=envelope()
        data['choices'][0]['finish_reason']='length' if mode=='length' else 'stop'
        data['choices'][0]['message']['content']=None
        return httpx.Response(200,json=data)
    cfg=config(allow_external=True)
    provider=OpenAICompatibleProvider(cfg,transport=httpx.MockTransport(handler))
    with TestClient(create_app(settings,database,llm_settings=cfg,llm_provider=provider),base_url='https://testserver') as client:
        login(client,accounts,accounts.admin)
        data=dict(farm_id=str(accounts.farm.id),plan_id=saved_plan['id'],id=str(uuid4()),allow_external='1',
            csrf_token=token(client.get('/inspections')))
        for _ in range(2):
            assert client.post('/farm-actions/llm',data=data,follow_redirects=False).status_code==303
        assert len(calls)==1
        page=client.get('/inspections').text
        assert 'Резервний режим за правилами' in page and reason in page
        assert PRIVATE not in page and cfg.api_key.get_secret_value() not in page
        with database.sessions() as session:
            row=session.get(LLMGeneration,(accounts.farm.id,UUID(data['id'])))
            assert row.status=='fallback' and row.validation['code']=='PROVIDER_INVALID_RESPONSE'
            assert row.validation['provider_diagnostics']['reason']==reason
            assert row.model=='synthetic/free-model:free'
            assert PRIVATE not in json.dumps(row.validation)
