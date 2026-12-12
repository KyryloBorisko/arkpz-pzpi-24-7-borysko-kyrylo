"""B13–B37: окремі system/farm повноваження; жодних секретів у звичайних DTO."""
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from pasture_db.api.dependencies import SessionDep
from pasture_db.api.routes import ERROR_RESPONSES
from pasture_db.api_errors import ApiError
from pasture_db.models import User
from ..models import SystemRoleAssignment
from .access import OperatorDep, FarmAdminDep
from .service import AdminService, GLOBAL_SETTINGS
from .queries import AdminQueries
from . import schemas as s

router = APIRouter(prefix='/api/v1', tags=['Адміністративний Backend'], responses=ERROR_RESPONSES)


def query_once(request):
    if any(len(request.query_params.getlist(key)) != 1 for key in request.query_params):
        raise ApiError(422, 'VALIDATION_ERROR', 'Повторні query-параметри заборонені.')


@router.post('/admin/users', response_model=s.AdminUserRead, operation_id='B13', status_code=201,
             responses={200: {'model': s.AdminUserRead}})
def create_user(payload: s.UserCreate, response: Response, session: SessionDep, actor: OperatorDep):
    result, created = AdminService(session, actor).create_user(payload)
    response.status_code = 201 if created else 200
    return result


@router.get('/admin/users', response_model=s.AdminPage[s.AdminUserRead], operation_id='B14')
def users(request: Request, session: SessionDep, actor: OperatorDep, params: Annotated[s.UserQuery, Query()]):
    query_once(request)
    return AdminQueries(session, actor).users(params)


@router.get('/admin/users/{user_id}', response_model=s.AdminUserRead, operation_id='B15')
def user(user_id: UUID, session: SessionDep, actor: OperatorDep):
    service = AdminService(session, actor)
    return service.user_read(service.user(user_id))


@router.patch('/admin/users/{user_id}', response_model=s.AdminUserRead, operation_id='B16')
def patch_user(user_id: UUID, payload: s.UserPatch, session: SessionDep, actor: OperatorDep):
    return AdminService(session, actor).patch_user(user_id, payload)


@router.put('/admin/users/{user_id}/state', response_model=s.AdminUserRead, operation_id='B17')
def user_state(user_id: UUID, payload: s.StateWrite, session: SessionDep, actor: OperatorDep):
    return AdminService(session, actor).user_state(user_id, payload)


@router.post('/admin/users/{user_id}/password-reset', response_model=s.AdminUserRead, operation_id='B18')
def password_reset(user_id: UUID, payload: s.PasswordReset, session: SessionDep, actor: OperatorDep):
    return AdminService(session, actor).password_reset(user_id, payload)


@router.post('/admin/users/{user_id}/revoke-tokens', response_model=s.AdminUserRead, operation_id='B19')
def revoke(user_id: UUID, payload: s.Versioned, session: SessionDep, actor: OperatorDep):
    return AdminService(session, actor).revoke(user_id, payload)


@router.get('/admin/operators', response_model=s.AdminPage[s.AdminUserRead], operation_id='B20')
def operators(request: Request, session: SessionDep, actor: OperatorDep, params: Annotated[s.Paging, Query()]):
    query_once(request)
    statement = select(User).join(SystemRoleAssignment, SystemRoleAssignment.user_id == User.id).where(SystemRoleAssignment.is_active.is_(True))
    return AdminQueries(session, actor).page(statement, User, params, 'operators', 'system', AdminService(session, actor).user_read)


@router.put('/admin/operators/{user_id}', response_model=s.AdminUserRead, operation_id='B21')
def operator_role(user_id: UUID, payload: s.OperatorWrite, session: SessionDep, actor: OperatorDep):
    return AdminService(session, actor).operator_role(user_id, payload)


@router.get('/farms/{farm_id}/admin/memberships', response_model=s.AdminPage[s.MembershipRead], operation_id='B22')
def members(farm_id: UUID, request: Request, session: SessionDep, actor: FarmAdminDep, params: Annotated[s.MemberQuery, Query()]):
    query_once(request)
    return AdminQueries(session, actor).members(farm_id, params)


@router.put('/farms/{farm_id}/admin/memberships/{user_id}', response_model=s.MembershipRead, operation_id='B23')
def member(farm_id: UUID, user_id: UUID, payload: s.MembershipWrite, session: SessionDep, actor: FarmAdminDep):
    return AdminService(session, actor).membership(farm_id, user_id, payload)


@router.put('/admin/farms/{farm_id}/memberships/{user_id}', response_model=s.MembershipRead, operation_id='B24')
def global_member(farm_id: UUID, user_id: UUID, payload: s.MembershipWrite, session: SessionDep, actor: OperatorDep):
    return AdminService(session, actor).membership(farm_id, user_id, payload, global_scope=True)


@router.get('/farms/{farm_id}/admin/stations/{station_id}', response_model=s.StationStateRead, operation_id='B25')
def station(farm_id: UUID, station_id: UUID, session: SessionDep, actor: FarmAdminDep):
    return AdminQueries(session, actor).station(farm_id, station_id)


def station_secret(farm_id, station_id, payload, response, session, actor, operation):
    row, token = AdminService(session, actor).station_change(farm_id, station_id, payload, operation)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Pragma'] = 'no-cache'
    return s.StationTokenRead(station_id=row.id, version=row.version, token=token)


@router.post('/farms/{farm_id}/admin/stations/{station_id}/token', response_model=s.StationTokenRead, operation_id='B26')
def initial_token(farm_id: UUID, station_id: UUID, payload: s.Versioned, response: Response, session: SessionDep, actor: FarmAdminDep):
    return station_secret(farm_id, station_id, payload, response, session, actor, 'token')


@router.post('/farms/{farm_id}/admin/stations/{station_id}/rotate-token', response_model=s.StationTokenRead, operation_id='B27')
def rotate_token(farm_id: UUID, station_id: UUID, payload: s.Versioned, response: Response, session: SessionDep, actor: FarmAdminDep):
    return station_secret(farm_id, station_id, payload, response, session, actor, 'rotate-token')


@router.put('/farms/{farm_id}/admin/stations/{station_id}/state', response_model=s.StationStateRead, operation_id='B28')
def station_state(farm_id: UUID, station_id: UUID, payload: s.StateWrite, session: SessionDep, actor: FarmAdminDep):
    AdminService(session, actor).station_change(farm_id, station_id, payload, 'state')
    return AdminQueries(session, actor).station(farm_id, station_id)


@router.post('/farms/{farm_id}/admin/stations/{station_id}/revoke-key', response_model=s.StationStateRead, operation_id='B29')
def revoke_key(farm_id: UUID, station_id: UUID, payload: s.Versioned, session: SessionDep, actor: FarmAdminDep):
    AdminService(session, actor).station_change(farm_id, station_id, payload, 'revoke-key')
    return AdminQueries(session, actor).station(farm_id, station_id)


@router.get('/admin/settings', response_model=list[s.SettingRead], operation_id='B30')
def settings(session: SessionDep, actor: OperatorDep):
    return [AdminService(session, actor).setting_read(key) for key in sorted(GLOBAL_SETTINGS)]


@router.put('/admin/settings/{key}', response_model=s.SettingRead, operation_id='B31')
def setting(key: str, payload: s.GlobalSettingWrite, session: SessionDep, actor: OperatorDep):
    return AdminService(session, actor).put_setting(key, payload)


@router.get('/admin/monitoring', response_model=s.MonitoringRead, operation_id='B32')
def monitoring(session: SessionDep, actor: OperatorDep):
    return AdminQueries(session, actor).monitoring()


@router.get('/health/ready', response_model=s.ReadyRead, responses={503: {'model': s.ReadyRead}}, operation_id='B33')
def ready(request: Request, response: Response):
    status = 'available'
    try:
        with request.app.state.database.engine.connect() as connection:
            connection.execute(text('SELECT 1'))
    except SQLAlchemyError:
        status, response.status_code = 'unavailable', 503
    return s.ReadyRead(postgres=status, checked_at=datetime.now(timezone.utc))


@router.get('/farms/{farm_id}/admin/monitoring', response_model=s.MonitoringRead, operation_id='B34')
def farm_monitoring(farm_id: UUID, session: SessionDep, actor: FarmAdminDep):
    return AdminQueries(session, actor).monitoring(farm_id)


@router.get('/farms/{farm_id}/admin/stations', response_model=s.AdminPage[s.StationStateRead], operation_id='B35')
def stations(farm_id: UUID, request: Request, session: SessionDep, actor: FarmAdminDep, params: Annotated[s.AdminStationQuery, Query()]):
    query_once(request)
    return AdminQueries(session, actor).stations(farm_id, params)


@router.get('/admin/audit-events', response_model=s.AdminPage[s.AuditRead], operation_id='B36')
def audit(request: Request, session: SessionDep, actor: OperatorDep, params: Annotated[s.GlobalAuditQuery, Query()]):
    query_once(request)
    return AdminQueries(session, actor).audit(params)


@router.get('/farms/{farm_id}/admin/audit-events', response_model=s.AdminPage[s.AuditRead], operation_id='B37')
def farm_audit(farm_id: UUID, request: Request, session: SessionDep, actor: FarmAdminDep, params: Annotated[s.AuditQuery, Query()]):
    query_once(request)
    return AdminQueries(session, actor).audit(params, farm_id)
