"""B06–B10: правила, генерація та історія планів без LLM."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Query, Request, Response
from pasture_db.api.dependencies import SessionDep, AccessDep, AdminDep
from pasture_db.api.routes import ERROR_RESPONSES
from pasture_db.api_errors import ApiError
from .schemas import PlanningSettingsRead, PlanningSettingsWrite, PlanRequest, PlanRead, PlanPage
from .service import PlanningService

router = APIRouter(prefix='/api/v1/farms/{farm_id}/inspection-plans',
                   tags=['Плани оглядів ЛБ №3'], responses=ERROR_RESPONSES)


@router.get('/settings', response_model=PlanningSettingsRead, operation_id='B06')
def settings(session: SessionDep, access: AccessDep):
    return PlanningService(session, access).settings()


@router.put('/settings', response_model=PlanningSettingsRead, operation_id='B07')
def put_settings(payload: PlanningSettingsWrite, session: SessionDep, access: AdminDep):
    return PlanningService(session, access).put_settings(payload)


@router.post('', response_model=PlanRead, operation_id='B08', status_code=201, responses={200: {'model': PlanRead}})
def create(payload: PlanRequest, response: Response, session: SessionDep, access: AdminDep):
    result, created = PlanningService(session, access).create(payload)
    response.status_code = 201 if created else 200
    return result


@router.get('', response_model=PlanPage, operation_id='B10')
def listing(request: Request, session: SessionDep, access: AccessDep,
            limit: Annotated[int, Query(ge=1, le=100)] = 50,
            cursor: Annotated[str | None, Query(max_length=8192)] = None):
    if set(request.query_params) - {'limit', 'cursor'} or any(len(request.query_params.getlist(k)) != 1 for k in request.query_params):
        raise ApiError(422, 'VALIDATION_ERROR', 'Невідомі або повторні параметри сторінки.')
    return PlanningService(session, access).page(request.app.state.settings, limit, cursor)


@router.get('/{plan_id}', response_model=PlanRead, operation_id='B09')
def read(plan_id: UUID, session: SessionDep, access: AccessDep):
    return PlanningService(session, access).read(plan_id)
