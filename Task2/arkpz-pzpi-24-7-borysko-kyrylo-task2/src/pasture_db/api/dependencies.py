"""Одна транзакція на запит; автентифікація й поточні права з БД."""
from typing import Annotated
from uuid import UUID
import re

from fastapi import Depends, Header, Request
from fastapi.security import OAuth2PasswordBearer, HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from ..api_errors import ApiError
from ..services import IdentityService, require_admin

user_bearer = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False, scheme_name="UserBearer")
station_bearer = HTTPBearer(auto_error=False, scheme_name="StationBearer", description="Індивідуальний непрозорий iot_-токен станції; не JWT користувача.")


def get_session(request: Request):
    # scope=function нижче забезпечує commit/rollback до надсилання відповіді.
    with request.app.state.database.sessions.begin() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session, scope="function")]


def current_user(request: Request, session: SessionDep, token: Annotated[str | None, Depends(user_bearer)]):
    if token is None:
        raise ApiError(401, "AUTH_REQUIRED", "Потрібен токен користувача.")
    return IdentityService(session, request.app.state.settings).user(token)


UserDep = Annotated[object, Depends(current_user)]


def farm_access(farm_id: UUID, request: Request, session: SessionDep, user: UserDep):
    return IdentityService(session, request.app.state.settings).membership(
        farm_id, user.id, write=request.method not in {"GET", "HEAD", "OPTIONS"})


AccessDep = Annotated[object, Depends(farm_access)]


def admin_access(access: AccessDep):
    require_admin(access)
    return access


AdminDep = Annotated[object, Depends(admin_access)]


def station_identity(request: Request, session: SessionDep,
                     credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(station_bearer)]):
    if credentials is None:
        raise ApiError(401, "AUTH_REQUIRED", "Потрібен токен станції.")
    return IdentityService(session, request.app.state.settings).device(credentials.credentials)


DeviceDep = Annotated[object, Depends(station_identity)]


def if_match(value: Annotated[str | None, Header(alias="If-Match")] = None):
    if value is None:
        raise ApiError(428, "VERSION_REQUIRED", "Потрібен заголовок If-Match із версією.")
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"', value) or int(value[1:-1]) > 9223372036854775807:
        raise ApiError(422, "VALIDATION_ERROR", 'If-Match має містити додатну версію у подвійних лапках.')
    return int(value[1:-1])


VersionDep = Annotated[int, Depends(if_match)]
