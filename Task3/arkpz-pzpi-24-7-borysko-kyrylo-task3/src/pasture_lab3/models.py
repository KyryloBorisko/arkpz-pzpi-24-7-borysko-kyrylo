"""Шість додаткових таблиць; спільний Base та незмінні сутності Task2."""
from __future__ import annotations
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, Boolean, CHAR, CheckConstraint, DateTime, ForeignKey,
                        Index, SmallInteger, String, UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pasture_db.base import Base
from pasture_db.models import User, Farm  # реєстрація вихідних 15 таблиць

NEW_TABLE_NAMES = frozenset({"system_role_assignments", "user_security_state", "admin_web_sessions",
                            "system_settings", "audit_events", "maintenance_jobs"})


def user_fk():
    return ForeignKey("public.users.id", ondelete="RESTRICT", onupdate="RESTRICT")


def farm_fk():
    return ForeignKey("public.farms.id", ondelete="RESTRICT", onupdate="RESTRICT")


class SystemRoleAssignment(Base):
    __tablename__ = "system_role_assignments"
    __table_args__ = (
        CheckConstraint("role = 'operator'", name="role_values"),
        CheckConstraint("isfinite(granted_at)", name="finite_granted_at"),
    )
    user_id: Mapped[UUID] = mapped_column(user_fk(), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), primary_key=True)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    granted_by: Mapped[UUID | None] = mapped_column(user_fk())
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    user: Mapped[User] = relationship(foreign_keys=[user_id], viewonly=True)
    grantor: Mapped[User | None] = relationship(foreign_keys=[granted_by], viewonly=True)


class UserSecurityState(Base):
    __tablename__ = "user_security_state"
    __table_args__ = (
        CheckConstraint("token_cutoff >= 0 AND security_version >= 0", name="nonnegative_counters"),
        CheckConstraint("isfinite(updated_at)", name="finite_updated_at"),
    )
    user_id: Mapped[UUID] = mapped_column(user_fk(), primary_key=True)
    token_cutoff: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    security_version: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    user: Mapped[User] = relationship(viewonly=True)


class AdminWebSession(Base):
    __tablename__ = "admin_web_sessions"
    __table_args__ = (
        UniqueConstraint("token_digest"),
        CheckConstraint("token_digest ~ '^[0-9a-f]{64}$'", name="digest_format"),
        CheckConstraint("security_version >= 0", name="nonnegative_version"),
        CheckConstraint("expires_at > created_at", name="expiry_order"),
        CheckConstraint("revoked_at IS NULL OR revoked_at >= created_at", name="revocation_order"),
        CheckConstraint("isfinite(created_at) AND isfinite(expires_at) AND (revoked_at IS NULL OR isfinite(revoked_at))", name="finite_times"),
        Index("ix_admin_web_sessions_user_expiry", "user_id", "expires_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    token_digest: Mapped[str] = mapped_column(CHAR(64))
    user_id: Mapped[UUID] = mapped_column(user_fk())
    security_version: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user: Mapped[User] = relationship(viewonly=True)


class SystemSetting(Base):
    __tablename__ = "system_settings"
    __table_args__ = (
        UniqueConstraint("scope", "farm_id", "key", postgresql_nulls_not_distinct=True),
        CheckConstraint("(scope = 'system' AND farm_id IS NULL) OR (scope = 'farm' AND farm_id IS NOT NULL)", name="scope_target"),
        CheckConstraint("length(btrim(key)) > 0", name="nonempty_key"),
        CheckConstraint("jsonb_typeof(value) = 'object'", name="value_object"),
        CheckConstraint("version >= 1", name="positive_version"),
        CheckConstraint("isfinite(updated_at)", name="finite_updated_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    scope: Mapped[str] = mapped_column(String(16))
    farm_id: Mapped[UUID | None] = mapped_column(farm_fk())
    key: Mapped[str] = mapped_column(String(96))
    value: Mapped[dict[str, Any]] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(BigInteger, server_default=text("1"))
    changed_by: Mapped[UUID | None] = mapped_column(user_fk())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    farm: Mapped[Farm | None] = relationship(viewonly=True)
    author: Mapped[User | None] = relationship(viewonly=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("outcome IN ('success','failure')", name="outcome_values"),
        CheckConstraint("length(btrim(action)) > 0 AND length(btrim(target_type)) > 0", name="nonempty_labels"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_object"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        Index("ix_audit_events_farm_time", "farm_id", "created_at", "id"),
        Index("ix_audit_events_actor_time", "actor_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    farm_id: Mapped[UUID | None] = mapped_column(farm_fk())
    actor_id: Mapped[UUID | None] = mapped_column(user_fk())
    action: Mapped[str] = mapped_column(String(80))
    target_type: Mapped[str] = mapped_column(String(80))
    target_id: Mapped[UUID | None]
    outcome: Mapped[str] = mapped_column(String(16))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    actor: Mapped[User | None] = relationship(viewonly=True)
    farm: Mapped[Farm | None] = relationship(viewonly=True)


class MaintenanceJob(Base):
    __tablename__ = "maintenance_jobs"
    __table_args__ = (
        CheckConstraint("job_type IN ('analysis','plan','backup','restore','import','export','certificate')", name="type_values"),
        CheckConstraint("state IN ('pending','running','succeeded','failed','cancelled')", name="state_values"),
        CheckConstraint("attempts >= 0 AND max_attempts BETWEEN 1 AND 10 AND attempts <= max_attempts", name="attempt_limits"),
        CheckConstraint("priority BETWEEN 0 AND 100", name="priority_range"),
        CheckConstraint("jsonb_typeof(payload) = 'object' AND (result IS NULL OR jsonb_typeof(result) = 'object')", name="json_objects"),
        CheckConstraint("(state = 'running' AND lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL) OR (state <> 'running' AND lease_owner IS NULL AND lease_expires_at IS NULL)", name="running_lease"),
        CheckConstraint("state <> 'running' OR started_at IS NOT NULL", name="running_start"),
        CheckConstraint("(completed_at IS NOT NULL) = (state IN ('succeeded','failed','cancelled'))", name="terminal_completion"),
        CheckConstraint("idempotency_key IS NULL OR length(btrim(idempotency_key)) > 0", name="nonempty_key"),
        CheckConstraint("isfinite(created_at) AND isfinite(available_at) AND (started_at IS NULL OR isfinite(started_at)) AND (completed_at IS NULL OR isfinite(completed_at)) AND (lease_expires_at IS NULL OR isfinite(lease_expires_at))", name="finite_times"),
        CheckConstraint("(started_at IS NULL OR started_at >= created_at) AND (completed_at IS NULL OR completed_at >= created_at)", name="time_order"),
        Index("ix_maintenance_jobs_pending", "available_at", "priority", postgresql_where=text("state = 'pending'")),
        Index("uq_maintenance_jobs_idempotency", "job_type", "farm_id", "requested_by", "idempotency_key", unique=True,
              postgresql_where=text("idempotency_key IS NOT NULL"), postgresql_nulls_not_distinct=True),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    farm_id: Mapped[UUID | None] = mapped_column(farm_fk())
    requested_by: Mapped[UUID | None] = mapped_column(user_fk())
    job_type: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16), server_default=text("'pending'"))
    priority: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("3"))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(96))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requester: Mapped[User | None] = relationship(viewonly=True)
    farm: Mapped[Farm | None] = relationship(viewonly=True)


# Реєстрація розширення без зміни початкових моделей Task2.
from .analytics.models import ANALYTIC_TABLE_NAMES  # noqa: E402
from .planning.models import PLANNING_TABLE_NAMES  # noqa: E402
from .llm.models import LLM_TABLE_NAMES  # noqa: E402
ALL_EXTENSION_TABLE_NAMES = NEW_TABLE_NAMES | ANALYTIC_TABLE_NAMES | PLANNING_TABLE_NAMES | LLM_TABLE_NAMES
