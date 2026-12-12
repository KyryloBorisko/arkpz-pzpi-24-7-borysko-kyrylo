"""Попередня перевірка без farm write lock; сервіс повторює її після guard."""
from dataclasses import dataclass, field
from typing import Annotated
from uuid import UUID
from fastapi import Depends, Request
from pasture_db.api.dependencies import SessionDep, user_bearer
from pasture_db.services import IdentityService, require_admin
from ..dependencies import current_user
from ..services import require_operator


@dataclass
class Actor:
    id: UUID
    request: Request = field(repr=False)
    token: str | None = field(repr=False)
    web_session: bool = False


def actor_user(actor, session):
    """Повторна автентифікація після guard: JWT API або наявна серверна сесія."""
    if actor.web_session:
        from ..web.security import authenticate, LoginRequired
        user, _, _ = authenticate(session, actor.request)
        if user.id != actor.id:
            raise LoginRequired()
        return user
    return current_user(actor.request, session, actor.token)


def operator(request: Request, session: SessionDep, token: Annotated[str | None, Depends(user_bearer)]):
    user = current_user(request, session, token)
    require_operator(session, user.id)
    return Actor(user.id, request, token)


def farm_admin(farm_id: UUID, request: Request, session: SessionDep, token: Annotated[str | None, Depends(user_bearer)]):
    user = current_user(request, session, token)
    require_admin(IdentityService(session, request.app.state.settings).membership(farm_id, user.id))
    return Actor(user.id, request, token)


OperatorDep = Annotated[Actor, Depends(operator)]
FarmAdminDep = Annotated[Actor, Depends(farm_admin)]
