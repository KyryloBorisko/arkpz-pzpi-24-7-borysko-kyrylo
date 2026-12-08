"""A45/A46: окремі транзакції команд і журнал господарства."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter,Query,Request
from .dependencies import SessionDep,UserDep,AccessDep
from .routes import ERROR_RESPONSES
from ..services import IdentityService
from ..sync_services import OperationsService,ChangesService
from ..sync_schemas import OperationsRequest,OperationsResponse,ChangesQuery,ChangesResponse

router=APIRouter(prefix="/api/v1/farms/{farm_id}/sync",responses=ERROR_RESPONSES,tags=["Offline sync"])


@router.post("/operations",response_model=OperationsResponse,response_model_exclude_none=True,operation_id="A45",
    description="До 100 команд/1 MiB. Кожна команда має окремий commit; status у results не є статусом всього batch.")
def operations(farm_id: UUID,payload: OperationsRequest,request: Request,session: SessionDep,user: UserDep):
    # AccessDep для POST заблокував би farm на весь запит і завадив незалежним
    # Session команд. Початкова перевірка тут read-only, кожна команда блокує сама.
    IdentityService(session,request.app.state.settings).membership(farm_id,user.id)
    return OperationsService(request.app.state.database.sessions,request.app.state.settings,farm_id,user.id).batch(payload)


@router.get("/changes",response_model=ChangesResponse,operation_id="A46",
    description="Історичні об'єктні проєкції до фіксованої W. Телеметрію дочитувати окремо A25 до тієї самої W.")
def changes(request: Request,session: SessionDep,access: AccessDep,params: Annotated[ChangesQuery,Query()]):
    return ChangesService(session,request.app.state.settings,access).page(params,request.query_params.keys())
