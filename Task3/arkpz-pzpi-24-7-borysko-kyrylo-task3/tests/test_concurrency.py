"""Гонки перевіряються незалежними PostgreSQL-з'єднаннями, не mock-сесіями."""
from concurrent.futures import ThreadPoolExecutor
import secrets
import time
from uuid import uuid4
from sqlalchemy import select, update
from sqlalchemy.orm import sessionmaker
from pasture_db.models import User
from pasture_db.security import hash_password
from pasture_lab3.models import SystemRoleAssignment, UserSecurityState, AuditEvent
from pasture_lab3.services import bootstrap_operator, revoke_user_tokens


def test_concurrent_first_operator(engine):
    sessions=sessionmaker(engine,expire_on_commit=False)
    password=secrets.token_urlsafe(20)

    def create_one(_):
        try:
            with sessions.begin() as session:
                user,created=bootstrap_operator(session,email=f'{uuid4()}@example.invalid',display_name='Оператор',password=password)
                return user.id if created else None
        except ValueError:
            return None

    winner=None
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(create_one,range(2)))
        winners=[r for r in results if r is not None]
        assert len(winners)==1
        winner=winners[0]
        with sessions.begin() as session:
            assert len(session.scalars(select(SystemRoleAssignment).where(SystemRoleAssignment.is_active.is_(True))).all())==1
    finally:
        if winner:
            with sessions.begin() as session:
                session.execute(update(SystemRoleAssignment).where(SystemRoleAssignment.user_id==winner).values(is_active=False))


def test_concurrent_first_revocation(engine):
    sessions=sessionmaker(engine,expire_on_commit=False)
    with sessions.begin() as session:
        password_hash=hash_password(secrets.token_urlsafe(20))
        actor=User(email=f'{uuid4()}@example.invalid',display_name='Оператор',password_hash=password_hash)
        target=User(email=f'{uuid4()}@example.invalid',display_name='Користувач',password_hash=password_hash)
        session.add_all([actor,target]);session.flush()
        actor_id,target_id=actor.id,target.id
        session.add(SystemRoleAssignment(user_id=actor_id,role='operator'))
    now=time.time()

    def revoke(_):
        with sessions.begin() as session:
            revoke_user_tokens(session,actor_id=actor_id,user_id=target_id,clock=lambda:now)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool: list(pool.map(revoke,range(2)))
        with sessions.begin() as session:
            state=session.get(UserSecurityState,target_id)
            assert state.security_version==2 and state.token_cutoff==int(now)+1
            assert len(session.scalars(select(AuditEvent).where(AuditEvent.target_id==target_id)).all())==2
    finally:
        with sessions.begin() as session:
            session.execute(update(SystemRoleAssignment).where(SystemRoleAssignment.user_id==actor_id).values(is_active=False))
