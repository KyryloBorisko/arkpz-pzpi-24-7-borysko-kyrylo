"""Системні дозволи та атомарний відклик користувацьких токенів."""
from datetime import datetime, timezone
import time

from sqlalchemy import select, text, update
from pasture_db.api_errors import ApiError
from pasture_db.models import User
from .models import SystemRoleAssignment, UserSecurityState, AdminWebSession, AuditEvent


def require_operator(session, user_id):
    active = session.scalar(select(User.id).where(User.id == user_id, User.is_active.is_(True)))
    role = session.scalar(select(SystemRoleAssignment).where(SystemRoleAssignment.user_id == user_id,
        SystemRoleAssignment.role == "operator", SystemRoleAssignment.is_active.is_(True)))
    if active is None or role is None or not role.is_active:
        raise ApiError(403, "FORBIDDEN", "Потрібні чинні системні повноваження оператора.")
    return role


def bootstrap_operator(session, *, email, display_name=None, password=None):
    """Лише локальний bootstrap; повтор тієї самої активної ролі ідемпотентний."""
    session.execute(text("SELECT pg_advisory_xact_lock(73100301)"))
    email = email.strip().lower()
    if len(email) > 254 or not email or "@" not in email:
        raise ValueError("Некоректна адреса користувача.")
    existing = session.scalar(select(User).where(User.email == email).with_for_update())
    if existing is not None and not existing.is_active:
        raise ValueError("Неактивного користувача не можна зробити оператором.")
    active_roles = session.scalars(select(SystemRoleAssignment).where(SystemRoleAssignment.is_active.is_(True))).all()
    if active_roles:
        if existing is not None and any(r.user_id == existing.id for r in active_roles):
            return existing, False
        raise ValueError("Першого оператора вже створено; bootstrap не є засобом додавання наступних операторів.")
    if existing is None:
        from pasture_db.security import hash_password
        if password is None or not display_name or not display_name.strip() or len(display_name) > 120:
            raise ValueError("Для нового користувача потрібні ім'я та приватно введений пароль.")
        existing = User(email=email, display_name=display_name.strip(), password_hash=hash_password(password), locale="uk")
        session.add(existing)
        session.flush()
    role = session.get(SystemRoleAssignment, (existing.id, "operator"))
    if role is None:
        session.add(SystemRoleAssignment(user_id=existing.id, role="operator", granted_by=existing.id))
    else:
        role.is_active = True
        role.granted_by = existing.id
        role.granted_at = datetime.now(timezone.utc)
    session.add(AuditEvent(actor_id=existing.id, action="operator.bootstrap", target_type="user",
                           target_id=existing.id, outcome="success", details={}))
    session.flush()
    return existing, True


def revoke_user_tokens(session, *, actor_id, user_id, clock=time.time):
    require_operator(session, actor_id)
    # Рядок users існує раніше за security_state: блокування серіалізує перший відклик теж.
    user = session.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise ApiError(404, "NOT_FOUND", "Користувача не знайдено.")
    state = session.get(UserSecurityState, user_id, populate_existing=True)
    if state is None:
        state = UserSecurityState(user_id=user_id, token_cutoff=0, security_version=0)
        session.add(state)
    state.token_cutoff = max(state.token_cutoff, int(clock())+1)
    state.security_version += 1
    state.updated_at = datetime.now(timezone.utc)
    session.execute(update(AdminWebSession).where(AdminWebSession.user_id == user_id,
        AdminWebSession.revoked_at.is_(None)).values(revoked_at=state.updated_at))
    session.add(AuditEvent(actor_id=actor_id, action="user.tokens_revoke", target_type="user",
        target_id=user_id, outcome="success", details={"cutoff":state.token_cutoff, "security_version":state.security_version}))
    session.flush()
    return state
