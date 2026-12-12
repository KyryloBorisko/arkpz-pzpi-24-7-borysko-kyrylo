"""П'ять нових операцій; права/відклик успадковано через залежності Task2/Task3."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter,Query,Request
from pasture_db.api.dependencies import SessionDep,AccessDep,AdminDep
from pasture_db.api.routes import ERROR_RESPONSES
from pasture_db.api_errors import ApiError
from .service import AnalyticsService
from .schemas import (AnalyticsRunRequest,AnalyticsRunRead,AnalyticsRunPage,
                      AnalyticsSettingsRead,AnalyticsSettingsWrite)

router=APIRouter(prefix='/api/v1/farms/{farm_id}/analytics',tags=['Аналітика ЛБ №3'],responses=ERROR_RESPONSES)


@router.get('/settings',response_model=AnalyticsSettingsRead,operation_id='B01')
def settings(session:SessionDep,access:AccessDep):
    return AnalyticsService(session,access).settings()


@router.put('/settings',response_model=AnalyticsSettingsRead,operation_id='B02')
def put_settings(payload:AnalyticsSettingsWrite,session:SessionDep,access:AdminDep):
    return AnalyticsService(session,access).put_settings(payload)


@router.post('/runs',response_model=AnalyticsRunRead,status_code=201,operation_id='B03')
def analyze(payload:AnalyticsRunRequest,session:SessionDep,access:AdminDep):
    return AnalyticsService(session,access).create(payload)


@router.get('/runs/{run_id}',response_model=AnalyticsRunRead,operation_id='B04')
def read(run_id:UUID,session:SessionDep,access:AccessDep):
    return AnalyticsService(session,access).read(run_id)


@router.get('/runs',response_model=AnalyticsRunPage,operation_id='B05')
def listing(request:Request,session:SessionDep,access:AccessDep,
            limit:Annotated[int,Query(ge=1,le=100)]=50,cursor:Annotated[str | None,Query(max_length=8192)]=None):
    if set(request.query_params)-{'limit','cursor'} or any(len(request.query_params.getlist(k))!=1 for k in request.query_params):
        raise ApiError(422,'VALIDATION_ERROR','Невідомі або повторні параметри сторінки.')
    return AnalyticsService(session,access).page(request.app.state.settings,limit,cursor)
