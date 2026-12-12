"""Без SessionDep: транзакція автентифікації завершується до виклику LLM."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Request, Response
from pasture_db.api.dependencies import user_bearer
from pasture_db.api.routes import ERROR_RESPONSES
from pasture_db.schemas import ErrorRead
from .schemas import GenerationRequest, GenerationRead
from .service import LLMService, authorize

router = APIRouter(prefix='/api/v1/farms/{farm_id}/inspection-plans/{plan_id}/llm-generations',
                   tags=['Рекомендативні LLM-доповнення'], responses={**ERROR_RESPONSES,
                   429: {'model': ErrorRead, 'description': 'Ліміт генерацій'}})


def actor(farm_id: UUID, request: Request, token: Annotated[str | None, Depends(user_bearer)]):
    with request.app.state.database.sessions.begin() as session:
        authorize(session, request.app.state.settings, token, farm_id, write=request.method == 'POST')
    return token


ActorDep = Annotated[str, Depends(actor)]


def service(request):
    state = request.app.state
    return LLMService(state.database, state.settings, state.llm_settings, state.llm_provider)


@router.post('', response_model=GenerationRead, status_code=201, operation_id='B11',
             responses={200: {'model': GenerationRead}, 202: {'model': GenerationRead}})
def generate(farm_id: UUID, plan_id: UUID, payload: GenerationRequest, request: Request, response: Response, token: ActorDep):
    result, status = service(request).generate(farm_id, plan_id, payload, token)
    response.status_code = status
    return result


@router.get('/{generation_id}', response_model=GenerationRead, operation_id='B12')
def read(farm_id: UUID, plan_id: UUID, generation_id: UUID, request: Request, token: ActorDep):
    return service(request).read(farm_id, plan_id, generation_id, token)
