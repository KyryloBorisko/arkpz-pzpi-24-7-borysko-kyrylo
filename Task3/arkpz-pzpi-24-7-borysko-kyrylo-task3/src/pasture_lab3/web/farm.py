"""Карта, станції й огляди: read-only SQL та наявні транзакційні сервіси."""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from urllib.parse import urlencode
import json

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select, and_, or_
from sqlalchemy.exc import IntegrityError
from pasture_db.models import (Farm, FarmMembership, Pasture, WaterPoint, Station,
    StationDeployment as D, Measurement as M, Inspection, Issue)
from pasture_db.services import IdentityService, require_admin, CatalogService
from pasture_db.field_services import FieldService
from pasture_db import schemas as s, field_schemas as fs
from pasture_db.api_errors import ApiError
from pasture_db.security import verify_password
from ..admin.access import Actor
from ..admin.service import AdminService
from ..admin.station_status import station_states
from ..analytics.models import AnalysisRun, AnalysisFinding
from ..analytics.schemas import AnalyticsRunRequest
from ..analytics.service import AnalyticsService
from ..planning.models import InspectionPlan
from ..planning.schemas import PlanRequest
from ..planning.service import PlanningService
from ..llm.models import LLMGeneration
from ..llm.schemas import GenerationRequest
from ..llm.service import LLMService
from .routes import render
from . import security as auth

router = APIRouter(include_in_schema=False)
METRICS = {'water_level_pct':'Рівень води, %','soil_moisture_pct':'Вологість ґрунту, %','air_temperature_c':'Температура повітря, °C'}
KINDS = {'pastures':Pasture,'water-points':WaterPoint,'stations':Station}
CREATE = {'pastures':s.PastureCreate,'water-points':s.WaterPointCreate,'stations':s.StationCreate,
          'inspection':fs.InspectionCreate,'issue':fs.IssueCreate,'deployment':s.DeploymentCreate}
PATCH = {'pastures':s.PasturePatch,'water-points':s.WaterPointPatch,'stations':s.StationPatch,
         'inspection':fs.InspectionPatch,'issue':fs.IssuePatch,'deployment':s.DeploymentClose}
LABELS = {'code':'Код','name':'Назва','area_m2':'Площа, м²','latitude':'Широта','longitude':'Довгота',
 'pasture_id':'UUID пасовища','water_point_id':'UUID поїлки','station_id':'UUID станції','inspection_id':'UUID огляду',
 'hardware_uid':'Ідентифікатор обладнання','public_key':'Відкритий ключ Ed25519, Base64',
 'capacity_l':'Місткість, л','occurred_at':'Час огляду UTC, ISO 8601','opened_at':'Час виявлення UTC, ISO 8601',
 'starts_at':'Початок розміщення UTC, ISO 8601','ends_at':'Кінець розміщення UTC, ISO 8601',
 'previous_deployment_id':'UUID попереднього розміщення','previous_version':'Версія попереднього розміщення',
 'result':'Результат огляду','comment':'Коментар','title':'Назва проблеми','description':'Опис','status':'Стан проблеми','note':'Пояснення зміни стану'}
CHOICES = {'result':{'ok':'Без зауважень','attention':'Потребує уваги','unavailable':'Недоступно'},
           'status':{'open':'Відкрита','in_progress':'У роботі','resolved':'Вирішена'}}


def navigation(session, request):
    user, _, raw = auth.authenticate(session, request)
    farms = session.execute(select(Farm,FarmMembership.role).join(FarmMembership).where(
        FarmMembership.user_id==user.id,FarmMembership.is_active.is_(True)).order_by(Farm.name,Farm.id)).all()
    fid = request.query_params.get('farm_id')
    if not fid and farms: fid=str(farms[0][0].id)
    if not fid: raise auth.WebError(403,'Для цієї сторінки потрібне активне членство в господарстві.')
    access=IdentityService(session,request.app.state.settings).membership(UUID(fid),user.id)
    farm=next((f for f,_ in farms if f.id==access.farm_id),None)
    if farm is None: raise auth.WebError(404,'Господарство недоступне.')
    from ..models import SystemRoleAssignment
    op=session.get(SystemRoleAssignment,(user.id,'operator'))
    return access, dict(user=user,farms=farms,farm=farm,role=access.role,operator=bool(op and op.is_active),
        csrf=auth.signed(request.app.state.settings,'web-csrf',raw),fresh_id=str(uuid4()),metrics=METRICS)


def fields(model, row=None):
    result=[]
    for key, definition in model.model_fields.items():
        if key=='id': continue
        value=getattr(row,key,None) if row is not None else None
        if value is None and key in {'occurred_at','opened_at','starts_at','ends_at'}:
            value=datetime.now(timezone.utc).isoformat().replace('+00:00','Z')
        result.append(dict(name=key,label=LABELS[key],required=definition.is_required(),
            value='' if value is None else value,choices=CHOICES.get(key)))
    return result


def records(session, model, farm_id):
    deleted=model.deleted_at if model is Inspection else model.archived_at
    return session.scalars(select(model).where(model.farm_id==farm_id,deleted.is_(None))
        .order_by(model.id).limit(201)).all()


def page(request, section, station_id=None):
    try:
        with request.app.state.database.sessions.begin() as session:
            access, values=navigation(session,request)
            fid=access.farm_id; now=datetime.now(timezone.utc)
            pastures=records(session,Pasture,fid); water=records(session,WaterPoint,fid); stations=records(session,Station,fid)
            if any(len(rows)>200 for rows in [pastures,water,stations]):
                raise auth.WebError(413,'Сторінка MVP підтримує до 200 об’єктів кожного типу; звузьте набір через API.')
            data=dict(section=section,pastures=pastures,water=water,stations=stations,
                kinds={'pastures':'Пасовища','water-points':'Поїлки','stations':'Станції'},choices=CHOICES)
            states=station_states(session,fid,stations)
            data['snapshots']={str(row.id):row for row in states}
            if section=='map':
                markers=[]; missing=0
                for kind, rows in [('Пасовище',pastures),('Поїлка',water)]:
                    for row in rows:
                        if row.latitude is None or row.longitude is None: missing+=1; continue
                        markers.append(dict(kind=kind,name=row.name,lat=float(row.latitude),lon=float(row.longitude),info=row.code))
                for row in stations:
                    dep=session.scalar(select(D).where(D.farm_id==fid,D.station_id==row.id,D.starts_at<=now,
                        or_(D.ends_at.is_(None),D.ends_at>now)).order_by(D.starts_at.desc()).limit(1))
                    target=session.get(WaterPoint,dep.water_point_id) if dep and dep.water_point_id else session.get(Pasture,dep.pasture_id) if dep else None
                    if not target or target.latitude is None: missing+=1; continue
                    state=data['snapshots'][str(row.id)]
                    summary='; '.join(METRICS[m['metric_code']]+': '+(m['value'] or 'немає даних') for m in state.metrics)
                    markers.append(dict(kind='Станція',name=row.name,lat=float(target.latitude),lon=float(target.longitude),info=summary))
                data.update(markers=markers,missing=missing)
            if section=='stations':
                kind=request.query_params.get('kind','pastures')
                if kind not in KINDS: raise ValueError()
                edit_id=request.query_params.get('edit')
                row=CatalogService(session,access).get(kind,UUID(edit_id)) if edit_id else None
                data.update(kind=kind,edit=row,form_fields=fields(PATCH[kind] if row else CREATE[kind],row))
            if station_id:
                station=CatalogService(session,access).get('stations',UUID(station_id))
                metric=request.query_params.get('metric','water_level_pct');hours=int(request.query_params.get('hours',24))
                if metric not in METRICS or hours not in {24,168}: raise ValueError()
                samples=session.scalars(select(M).join(D,and_(M.farm_id==D.farm_id,M.station_id==D.station_id,M.deployment_id==D.id)).where(
                    M.farm_id==fid,M.station_id==station.id,M.metric_code==metric,M.measured_at>=now-timedelta(hours=hours),
                    M.measured_at<=now,M.received_at<=now,M.measured_at>=D.starts_at,or_(D.ends_at.is_(None),M.measured_at<D.ends_at))
                    .order_by(M.measured_at.desc(),M.id.desc()).limit(1001)).all()
                history=samples[:1000]
                points=[dict(at=r.measured_at.isoformat(),value=str(r.value)) for r in reversed(history) if r.quality=='valid' and r.time_quality=='synced']
                deps=session.scalars(select(D).where(D.farm_id==fid,D.station_id==station.id).order_by(D.starts_at.desc()).limit(50)).all()
                # Аналізи стосуються об’єкта розміщення, а не довільно приписуються станції.
                target=next((d for d in deps if d.starts_at<=now and (d.ends_at is None or d.ends_at>now)),None)
                run=session.scalar(select(AnalysisRun).where(AnalysisRun.farm_id==fid,AnalysisRun.pasture_id==target.pasture_id,
                    AnalysisRun.water_point_id==target.water_point_id,AnalysisRun.metric_code==metric).order_by(AnalysisRun.created_at.desc()).limit(1)) if target else None
                findings=session.scalars(select(AnalysisFinding).where(AnalysisFinding.farm_id==fid,AnalysisFinding.run_id==run.id)).all() if run else []
                data.update(station=station,history=history,chart_points=points,metric=metric,hours=hours,truncated=len(samples)>1000,
                    deployments=deps,analysis=run,findings=findings,deployment_fields=fields(s.DeploymentCreate),close_fields=fields(s.DeploymentClose))
            if section=='inspections':
                plans=session.scalars(select(InspectionPlan).where(InspectionPlan.farm_id==fid).order_by(InspectionPlan.created_at.desc(),InspectionPlan.id.desc()).limit(50)).all()
                plan_id=UUID(request.query_params['plan']) if request.query_params.get('plan') else plans[0].id if plans else None
                plan=PlanningService(session,access).read(plan_id) if plan_id else None
                llm=session.scalar(select(LLMGeneration).where(LLMGeneration.farm_id==fid,LLMGeneration.plan_id==plan_id,LLMGeneration.language=='uk').order_by(LLMGeneration.created_at.desc()).limit(1)) if plan else None
                data.update(planning_version=PlanningService(session,access).settings().version,plans=plans,plan=plan,llm=llm,inspections=records(session,Inspection,fid),issues=records(session,Issue,fid),
                    inspection_fields=fields(fs.InspectionCreate),issue_fields=fields(fs.IssueCreate),
                    external_llm_enabled=request.app.state.llm_settings.allow_external and request.app.state.llm_settings.provider=='openai-compatible')
            return render(request,'farm.html',**values,**data)
    except ApiError as error: raise auth.WebError(error.status,error.message) from None
    except (ValueError,KeyError): raise auth.WebError(400,'Некоректні параметри сторінки.') from None


@router.get('/map')
def map_page(request:Request): return page(request,'map')

@router.get('/stations')
def stations_page(request:Request): return page(request,'stations')

@router.get('/stations/{station_id}')
def station_page(request:Request,station_id:str): return page(request,'station',station_id)

@router.get('/inspections')
def inspections_page(request:Request): return page(request,'inspections')


def payload(form, schema):
    values={k:form[k] for k in schema.model_fields if k in form and form[k]!=''}
    if 'previous_version' in values: values['previous_version']=int(values['previous_version'])
    return schema.model_validate(values)


def process(request, action, form):
    try:
        if len(form)>64 or any(len(form.getlist(k))!=1 for k in form): raise ValueError()
        # Той самий farm_id використано у перевірці та у сервісах; не request.query override.
        fid=UUID(form['farm_id'])
        with request.app.state.database.sessions.begin() as session:
            user,_,raw=auth.authenticate(session,request);auth.csrf(request,form.get('csrf_token'),session_token=raw)
            access=IdentityService(session,request.app.state.settings).membership(fid,user.id)
            if action not in {'inspection-create','issue-create','inspection-update','issue-update'}:
                require_admin(access)
                AdminService(session,Actor(user.id,request,None,web_session=True)).guard(farm_id=fid)
            else:
                access=IdentityService(session,request.app.state.settings).membership(fid,user.id,write=True)
                auth.authenticate(session,request)
            catalog=CatalogService(session,access)
            if action.startswith('catalog-'):
                kind=form['kind']
                if kind not in KINDS: raise ValueError()
                if action=='catalog-create': catalog.create(kind,payload(form,CREATE[kind]))
                elif action=='catalog-update': catalog.update(kind,UUID(form['record_id']),payload(form,PATCH[kind]),int(form['expected_version']))
                elif action=='catalog-archive':
                    password=form.get('operator_password','')
                    if not 12<=len(password)<=1024 or not verify_password(user.password_hash,password):
                        raise ApiError(403,'REAUTH_REQUIRED','Підтвердіть власний пароль перед архівуванням.')
                    catalog.archive(kind,UUID(form['record_id']),int(form['expected_version']))
                else: raise ValueError()
            elif action=='deployment-create': catalog.create_deployment(UUID(form['station_id']),payload(form,s.DeploymentCreate))
            elif action=='deployment-close': catalog.close_deployment(UUID(form['record_id']),payload(form,s.DeploymentClose),int(form['expected_version']))
            elif action in {'inspection-create','issue-create','inspection-update','issue-update'}:
                service=FieldService(session,access,settings=request.app.state.settings,storage=request.app.state.photos)
                kind=action.split('-')[0]
                if action.endswith('create'): getattr(service,'create_'+kind)(payload(form,CREATE[kind]))
                else: getattr(service,'update_'+kind)(UUID(form['record_id']),payload(form,PATCH[kind]),int(form['expected_version']))
            elif action=='plan':
                policy=PlanningService(session,access).settings()
                if int(form['expected_version'])!=policy.version: raise ApiError(409,'VERSION_CONFLICT','Параметри планування змінилися. Оновіть сторінку.')
                now=datetime.now(timezone.utc); ids=[]
                targets=[(p.id,None) for p in records(session,Pasture,fid)]+[(w.pasture_id,w.id) for w in records(session,WaterPoint,fid)]
                if not targets: raise ApiError(409,'NO_OBJECTS','Спочатку створіть об’єкти господарства.')
                if len(targets)>50: raise ApiError(413,'PLAN_LIMIT','До 50 об’єктів на план у навчальному прототипі.')
                existing=session.get(InspectionPlan,(fid,UUID(form['id'])))
                if existing:
                    original=PlanningService(session,access).read(existing.id)
                    original_ids=[run_id for item in original.items for run_id in
                        (item.water_analysis_run_id,item.soil_analysis_run_id,item.temperature_analysis_run_id)]
                    PlanningService(session,access).create(PlanRequest(id=existing.id,as_of=existing.as_of,
                        expected_settings_version=existing.settings_version,analysis_run_ids=original_ids))
                else:
                    for pasture, water in targets:
                        for metric in METRICS:
                            run=AnalyticsService(session,access).create(AnalyticsRunRequest(object_type='water_point' if water else 'pasture',object_id=water or pasture,metric_code=metric,as_of=now))
                            ids.append(run.id)
                    PlanningService(session,access).create(PlanRequest(id=UUID(form['id']),as_of=now,expected_settings_version=policy.version,analysis_run_ids=ids))
            elif action!='llm': raise ValueError()
        # Зовнішній провайдер не викликається всередині транзакції або автоматично.
        if action=='llm':
            external = form.get('allow_external', '0')
            if external not in {'0', '1'}: raise ValueError()
            config = request.app.state.llm_settings
            if external == '1' and (not config.allow_external or config.provider != 'openai-compatible'):
                raise auth.WebError(403,'Зовнішня LLM вимкнена в конфігурації сервера.')
            def authorizer(session,settings,token,farm_id,*,write=False):
                u,_,_=auth.authenticate(session,request)
                a=IdentityService(session,settings).membership(farm_id,u.id,write=write)
                if write:
                    auth.authenticate(session,request)
                    require_admin(a)
                return a
            state=request.app.state
            LLMService(state.database,state.settings,state.llm_settings,state.llm_provider,authorizer=authorizer).generate(
                fid,UUID(form['plan_id']),GenerationRequest(id=UUID(form['id']),language='uk',allow_external=external=='1'),None)
        section='inspections' if action in {'plan','llm','inspection-create','issue-create','inspection-update','issue-update'} else 'stations'
        return RedirectResponse('/'+section+'?'+urlencode({'farm_id':str(fid)}),status_code=303)
    except ApiError as error: raise auth.WebError(error.status,error.message) from None
    except IntegrityError: raise auth.WebError(409,'Дані конфліктують з наявними записами. Зміни відкочено.') from None
    except (ValueError,KeyError,TypeError,ValidationError): raise auth.WebError(400,'Перевірте поля форми, UUID, UTC та версію запису.') from None


@router.post('/farm-actions/{action}')
async def farm_action(request:Request,action:str):
    from starlette.concurrency import run_in_threadpool
    from starlette.exceptions import HTTPException
    try: form=await request.form(max_fields=64,max_files=0)
    except HTTPException: raise auth.WebError(400,'Некоректна форма.') from None
    return await run_in_threadpool(process,request,action,form)
