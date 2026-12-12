"""Тонкий HTML-адаптер наявних сервісів; не HTTP-клієнт власного REST API."""
import json
from uuid import UUID, uuid4
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from pasture_db.api_errors import ApiError
from pasture_db.models import Farm, FarmMembership, User
from pasture_db.services import IdentityService, require_admin
from pasture_db.security import verify_password
from ..models import SystemRoleAssignment, MaintenanceJob
from ..services import require_operator
from ..admin.access import Actor
from ..admin.service import AdminService, GLOBAL_SETTINGS
from ..admin.queries import AdminQueries
from ..admin import schemas as s
from ..analytics.service import AnalyticsService
from ..analytics.schemas import AnalyticsSettingsWrite
from ..planning.service import PlanningService
from ..planning.schemas import PlanningSettingsWrite, PlanningParameters
from ..operations.jobs import enqueue, VERSION
from ..operations.routes import configured, get_job
from ..operations.jobs import export_artifact
from ..operations.schemas import DomainDocument, MAX_JSON_BYTES
from ..operations.tls import current_metadata
from ..operations.files import OperationError
from . import security as auth
from .routes import render

router = APIRouter(include_in_schema=False)
TABS = {'users': 'Користувачі', 'access': 'Ролі та доступ', 'stations': 'Станції',
        'settings': 'Налаштування', 'audit': 'Журнал', 'maintenance': 'Обслуговування'}
GLOBAL_LABELS = {'monitoring.activity_window_hours': 'Період активності, год',
                 'monitoring.job_overdue_minutes': 'Граничний час очікування завдання, хв'}
METRIC_LABELS = {'water_level_pct': 'Рівень води, %', 'soil_moisture_pct': 'Вологість ґрунту, %',
                 'air_temperature_c': 'Температура повітря, °C'}
SCORE_LABELS = dict(zip(PlanningParameters.model_fields, ['Низька вода', 'Низька вологість ґрунту',
    'Висока температура', 'Застарілі дані', 'Немає даних', 'Несприятлива тенденція', 'Невирішена проблема']))
SENSITIVE = {'user-create', 'user-state', 'password-reset', 'revoke', 'operator', 'membership',
             'station-token', 'station-rotate-token', 'station-revoke-key', 'station-state', 'backup', 'import'}
ACTION_TABS = {
    **{k: 'users' for k in ['user-create', 'user-edit', 'user-state', 'password-reset', 'revoke']},
    'operator': 'access', 'membership': 'access',
    **{'station-' + k: 'stations' for k in ['token', 'rotate-token', 'revoke-key', 'state']},
    **{k: 'settings' for k in ['global-setting', 'analytics', 'planning']},
    **{k: 'maintenance' for k in ['backup', 'export', 'import']}}


def uid(value):
    return UUID(str(value))


def boolean(value):
    if value not in {'true', 'false'}:
        raise ValueError()
    return value == 'true'


def version(form):
    return int(form['expected_version'])


def web_error(error):
    message = error.message
    if error.code == 'VERSION_CONFLICT':
        message += f' Поточна версія: {error.details["current_version"]}. Оновіть форму.'
    return auth.WebError(error.status, message)


def scope(session, request, user, farm_id):
    farms = session.execute(select(Farm, FarmMembership.role).join(FarmMembership).where(
        FarmMembership.user_id == user.id, FarmMembership.is_active.is_(True))
        .order_by(Farm.name, Farm.id)).all()
    operator = session.scalar(select(SystemRoleAssignment.user_id).where(
        SystemRoleAssignment.user_id == user.id, SystemRoleAssignment.role == 'operator',
        SystemRoleAssignment.is_active.is_(True))) is not None
    farm = None
    role = None
    if farm_id:
        selected = uid(farm_id)
        access = IdentityService(session, request.app.state.settings).membership(selected, user.id)
        farm = next((f for f, _ in farms if f.id == selected), None)
        role = access.role
    elif farms:
        farm, role = farms[0]
    farm_admin = farm is not None and role == 'admin'
    if not operator and not farm_admin:
        raise auth.WebError(403, 'Потрібні повноваження системного оператора або адміністратора обраного господарства.')
    tabs = {key: label for key, label in TABS.items()
            if (key != 'users' or operator) and (key != 'stations' or farm_admin)}
    return dict(user=user, farms=farms, farm=farm, role=role, operator=operator,
                farm_admin=farm_admin, tabs=tabs, admin_active=True,
                system_view=operator and request.query_params.get('scope') == 'system')


def authorize(session, actor, values, *, global_scope=False):
    if global_scope:
        require_operator(session, actor.id)
    else:
        farm = values['farm']
        if farm is None:
            raise auth.WebError(403, 'Оберіть господарство з чинною роллю адміністратора.')
        require_admin(IdentityService(session, actor.request.app.state.settings).membership(farm.id, actor.id))


def page(session, request, actor, values, tab, **extra):
    if tab not in values['tabs']:
        raise auth.WebError(403, 'Ця вкладка недоступна для ваших повноважень.')
    q = request.query_params
    queries, service = AdminQueries(session, actor), AdminService(session, actor)
    limit = int(q.get('limit', 20))
    common = dict(limit=limit, cursor=q.get('cursor'))
    data = dict(tab=tab, query=q.get('q', ''), filter_action=q.get('action', ''),
                filter_outcome=q.get('outcome', ''), next_cursor=None)
    farm = values['farm']
    if tab == 'users':
        authorize(session, actor, values, global_scope=True)
        data.update(queries.users(s.UserQuery(**common, q=q.get('q') or None)))
        data['edit'] = service.user_read(service.user(uid(q['edit']))) if q.get('edit') else None
    elif tab == 'access':
        if values['operator']:
            authorize(session, actor, values, global_scope=True)
            data['operators'] = queries.page(select(User)
                .join(SystemRoleAssignment, SystemRoleAssignment.user_id == User.id).where(SystemRoleAssignment.is_active.is_(True)),
                User, s.Paging(limit=20), 'operators', 'system', service.user_read)
        if values['farm_admin']:
            authorize(session, actor, values)
            data.update(queries.members(farm.id, s.MemberQuery(**common)))
    elif tab == 'stations':
        authorize(session, actor, values)
        data.update(queries.stations(farm.id, s.AdminStationQuery(**common)))
    elif tab == 'settings':
        if values['operator']:
            authorize(session, actor, values, global_scope=True)
            data['globals'] = [service.setting_read(key) for key in sorted(GLOBAL_SETTINGS)]
        if values['farm_admin']:
            authorize(session, actor, values)
            access = IdentityService(session, request.app.state.settings).membership(farm.id, actor.id)
            data['analytics'] = AnalyticsService(session, access).settings()
            data['planning'] = PlanningService(session, access).settings()
    elif tab == 'audit':
        params = dict(**common, action=q.get('action') or None, outcome=q.get('outcome') or None)
        # Типово журнал господарства; явний system scope доступний лише operator.
        if values['farm_admin'] and not values['system_view']:
            authorize(session, actor, values)
            data.update(queries.audit(s.AuditQuery(**params), farm.id))
        elif values['operator']:
            authorize(session, actor, values, global_scope=True)
            data.update(queries.audit(s.GlobalAuditQuery(**params)))
    elif tab == 'maintenance':
        farm_view = values['farm_admin'] and not values['system_view']
        data['farm_view'] = farm_view
        authorize(session, actor, values, global_scope=not farm_view)
        data['monitoring'] = queries.monitoring(farm.id if farm_view else None)
        # Немає payload/document/raw stderr у списку завдань.
        jobs = select(MaintenanceJob).where(MaintenanceJob.payload['ops_version'].astext == VERSION)
        if farm_view:
            jobs = jobs.where(MaintenanceJob.farm_id == farm.id)
        data['jobs'] = session.scalars(jobs.order_by(MaintenanceJob.created_at.desc(), MaintenanceJob.id).limit(20)).all()
        data['ops_available'] = request.app.state.ops_config is not None
        if values['operator'] and data['ops_available']:
            try:
                data['tls'] = current_metadata(configured(request))
            except OperationError:
                data['tls_error'] = 'Метадані сертифіката тимчасово недоступні.'
    if data.get('next_cursor'):
        params = dict(q)
        params['cursor'] = data['next_cursor']
        data['next_url'] = '/admin?' + urlencode(params)
    data.update(extra)
    return render(request, 'admin.html', csrf=auth.signed(request.app.state.settings, 'web-csrf',
        request.cookies[auth.SESSION_COOKIE]), fresh_id=str(uuid4()), global_labels=GLOBAL_LABELS,
        metric_labels=METRIC_LABELS, score_labels=SCORE_LABELS, sensitive=SENSITIVE, **values, **data)


def perform(session, request, actor, values, action, form):
    service = AdminService(session, actor)
    farm = values['farm']
    # Повторна перевірка після advisory lock, до підтвердження пароля й запису.
    global_action = action.startswith('user-') or action in {'password-reset', 'revoke', 'operator', 'global-setting', 'backup'}
    global_member = action == 'membership' and values['operator'] and form.get('scope') == 'system'
    target_farm = uid(form['target_farm']) if global_member else (farm.id if farm else None)
    authorize(session, actor, values, global_scope=global_action or global_member)
    service.guard(farm_id=None if global_action else target_farm, global_scope=global_action or global_member)
    if action in SENSITIVE:
        password = form.get('operator_password', '')
        if not 12 <= len(password) <= 1024 or not verify_password(service.user(actor.id).password_hash, password):
            raise ApiError(403, 'REAUTH_REQUIRED', 'Підтвердіть власний пароль для цієї операції.')
    if action == 'user-create':
        service.create_user(s.UserCreate(id=uid(form['id']), email=form['email'], display_name=form['display_name'], password=form['password']))
    elif action == 'user-edit':
        service.patch_user(uid(form['user_id']), s.UserPatch(expected_version=version(form), email=form['email'], display_name=form['display_name']))
    elif action == 'user-state':
        service.user_state(uid(form['user_id']), s.StateWrite(expected_version=version(form), is_active=boolean(form['is_active'])))
    elif action == 'password-reset':
        service.password_reset(uid(form['user_id']), s.PasswordReset(expected_version=version(form), operator_password=form['operator_password'], new_password=form['new_password']))
    elif action == 'revoke':
        service.revoke(uid(form['user_id']), s.Versioned(expected_version=version(form)))
    elif action == 'operator':
        service.operator_role(uid(form['user_id']), s.OperatorWrite(expected_version=version(form), is_active=boolean(form['is_active']), operator_password=form['operator_password']))
    elif action == 'membership':
        service.membership(target_farm, uid(form['user_id']), s.MembershipWrite(expected_version=version(form),
            role=form['role'], is_active=boolean(form['is_active'])), global_scope=global_member)
    elif action.startswith('station-'):
        operation = action.removeprefix('station-')
        payload = (s.StateWrite(expected_version=version(form), is_active=boolean(form['is_active'])) if operation == 'state'
                   else s.Versioned(expected_version=version(form)))
        row, token = service.station_change(farm.id, uid(form['station_id']), payload, operation)
        if token:
            return dict(credential=token, credential_station=str(row.id))
    elif action == 'global-setting':
        service.put_setting(form['key'], s.GlobalSettingWrite(expected_version=version(form), value=s.GlobalValue(value=int(form['value']))))
    elif action in {'analytics', 'planning'}:
        access = IdentityService(session, request.app.state.settings).membership(farm.id, actor.id)
        if action == 'analytics':
            parameters = {'max_age_minutes': int(form['max_age_minutes']), 'thresholds': {}}
            for metric in METRIC_LABELS:
                parameters['thresholds'][metric] = {key: form.get(metric + '_' + key) or None for key in ['minimum', 'maximum']}
                parameters['thresholds'][metric]['trend_epsilon'] = form[metric + '_trend_epsilon']
            AnalyticsService(session, access).put_settings(AnalyticsSettingsWrite(expected_version=version(form), parameters=parameters))
        else:
            PlanningService(session, access).put_settings(PlanningSettingsWrite(expected_version=version(form),
                parameters={key: int(form[key]) for key in SCORE_LABELS}))
    elif action in {'backup', 'export', 'import'}:
        configured(request)
        document = None
        if action == 'import':
            raw = form['document']
            if len(raw.encode('utf-8')) > MAX_JSON_BYTES:
                raise ApiError(413, 'IMPORT_LIMIT', 'Документ JSON перевищує 512 КіБ.')
            document = DomainDocument.model_validate_json(raw)
        enqueue(session, actor, action, uid(form['request_id']), document, farm_id=farm.id if action != 'backup' else None)
        return dict(queued=True)
    return {}


@router.get('/admin')
def administration(request: Request):
    try:
        if len(request.query_params) > 16 or any(len(request.query_params.getlist(k)) != 1 for k in request.query_params):
            raise ValueError()
        with request.app.state.database.sessions.begin() as session:
            user, _, _ = auth.authenticate(session, request)
            values = scope(session, request, user, request.query_params.get('farm_id'))
            tab = request.query_params.get('tab') or next(iter(values['tabs']))
            return page(session, request, Actor(user.id, request, None, web_session=True), values, tab)
    except ApiError as error:
        raise web_error(error) from None
    except (ValueError, KeyError):
        raise auth.WebError(400, 'Некоректні параметри сторінки. Оновіть сторінку та перевірте фільтри.') from None


@router.post('/admin/{action}')
async def administration_post(request: Request, action: str):
    # Межа тіла успадкована; кількість urlencoded-полів додатково обмежено нижче.
    from starlette.exceptions import HTTPException
    try:
        form = await request.form(max_fields=64, max_files=0)
    except HTTPException:
        raise auth.WebError(400, 'Некоректна або завелика форма.') from None
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(process_post, request, action, form)


def process_post(request, action, form):
    try:
        if action not in ACTION_TABS or len(form) > 64 or any(len(form.getlist(k)) != 1 for k in form):
            raise ValueError()
        with request.app.state.database.sessions.begin() as session:
            user, _, raw = auth.authenticate(session, request)
            auth.csrf(request, form.get('csrf_token'), session_token=raw)
            values = scope(session, request, user, form.get('farm_id'))
            tab = ACTION_TABS[action]
            if tab not in values['tabs']:
                raise auth.WebError(403, 'Операція недоступна для ваших повноважень.')
            actor = Actor(user.id, request, None, web_session=True)
            extra = perform(session, request, actor, values, action, form)
            if extra.get('credential'):
                # Рендер до commit, відповідь надсилається лише після успішного commit.
                response = page(session, request, actor, values, tab, **extra)
                response.headers['Pragma'] = 'no-cache'
                return response
        params = {'tab': tab, 'notice': 'queued' if extra.get('queued') else 'saved'}
        if values['farm']:
            params['farm_id'] = str(values['farm'].id)
        if action == 'backup':
            params['scope'] = 'system'
        return RedirectResponse('/admin?' + urlencode(params), status_code=303)
    except ApiError as error:
        raise web_error(error) from None
    except IntegrityError:
        raise auth.WebError(409, 'Запис конфліктує з наявними даними. Оновіть сторінку; зміни не збережено.') from None
    except (ValidationError, ValueError, KeyError, TypeError):
        raise auth.WebError(400, 'Некоректні поля форми. Перевірте значення й версію; зміни не збережено.') from None


@router.get('/admin/exports/{job_id}')
def download_export(request: Request, job_id: str):
    try:
        with request.app.state.database.sessions.begin() as session:
            user, _, _ = auth.authenticate(session, request)
            values = scope(session, request, user, request.query_params.get('farm_id'))
            actor = Actor(user.id, request, None, web_session=True)
            authorize(session, actor, values)
            document = export_artifact(get_job(session, uid(job_id), values['farm'].id), configured(request))
            return Response(json.dumps(document, ensure_ascii=False), media_type='application/json',
                headers={'Content-Disposition': 'attachment; filename="pasture-export.json"'})
    except ApiError as error:
        raise web_error(error) from None
    except ValueError:
        raise auth.WebError(400, 'Некоректний ідентифікатор завдання.') from None
    except (OperationError, OSError):
        raise auth.WebError(503, 'Файл експорту тимчасово недоступний.') from None
