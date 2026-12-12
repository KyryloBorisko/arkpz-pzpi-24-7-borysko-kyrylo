"""Локальний override FastAPI, без зміни глобальних об'єктів Task2."""
from typing import Annotated
import jwt
from fastapi import Depends, Request
from pasture_db.api.dependencies import SessionDep, user_bearer
from pasture_db.api_errors import ApiError
from pasture_db.services import IdentityService
from .models import UserSecurityState
from .services import require_operator


def current_user(request: Request, session: SessionDep, token: Annotated[str | None, Depends(user_bearer)]):
    if token is None:
        raise ApiError(401, "AUTH_REQUIRED", "Потрібен токен користувача.")
    settings = request.app.state.settings
    user = IdentityService(session, settings).user(token)
    # Повторна криптографічна перевірка дає доступ до підписаного iat; дані клієнта не є доказом.
    claims = jwt.decode(token, settings.secret_key, algorithms=["HS256"], issuer=settings.issuer,
                        audience=settings.audience, options={"require":["sub","iat","exp","iss","aud","purpose"]})
    issued = claims["iat"]
    state = session.get(UserSecurityState, user.id, populate_existing=True)
    if type(issued) is not int or (state is not None and issued < state.token_cutoff):
        raise ApiError(401, "INVALID_CREDENTIALS", "Токен відкликано; увійдіть повторно після часової відсічки.")
    return user


def operator_access(session: SessionDep, user: Annotated[object, Depends(current_user)]):
    """Для майбутніх маршрутів Task3; не надає членства у чужих господарствах."""
    require_operator(session, user.id)
    return user
