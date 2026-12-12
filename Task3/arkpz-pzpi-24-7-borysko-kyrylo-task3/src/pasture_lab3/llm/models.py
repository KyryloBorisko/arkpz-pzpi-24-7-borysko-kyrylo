"""Одна таблиця окремих генерацій; незмінний план не перезаписується."""
from datetime import datetime
from typing import Any
from uuid import UUID
from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pasture_db.base import Base
from ..planning.models import InspectionPlan

LLM_TABLE_NAMES = frozenset({'llm_generations'})


class LLMGeneration(Base):
    __tablename__ = 'llm_generations'
    __table_args__ = (
        ForeignKeyConstraint(['farm_id', 'plan_id'], ['public.inspection_plans.farm_id', 'public.inspection_plans.id'], ondelete='RESTRICT'),
        ForeignKeyConstraint(['farm_id', 'requested_by'], ['public.farm_memberships.farm_id', 'public.farm_memberships.user_id'], ondelete='RESTRICT'),
        CheckConstraint("language IN ('uk','en')", name='language_values'),
        CheckConstraint("provider IN ('disabled','mock','openai-compatible')", name='provider_values'),
        CheckConstraint("status IN ('pending','succeeded','fallback')", name='status_values'),
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$' AND context_hash ~ '^[0-9a-f]{64}$'", name='hashes_hex'),
        CheckConstraint('isfinite(created_at) AND isfinite(expires_at) AND isfinite(completed_at) AND expires_at > created_at', name='finite_times'),
        CheckConstraint("(status='pending' AND completed_at IS NULL AND result IS NULL AND context IS NOT NULL) OR (status<>'pending' AND completed_at IS NOT NULL AND result IS NOT NULL)", name='completion_consistent'),
        CheckConstraint("(context IS NULL OR jsonb_typeof(context)='object') AND jsonb_typeof(reference_items)='array' AND jsonb_typeof(validation)='object' AND (result IS NULL OR jsonb_typeof(result)='object')", name='json_shapes'),
        Index('ix_llm_generations_farm_created', 'farm_id', 'created_at'),
        Index('ix_llm_generations_plan_created', 'farm_id', 'plan_id', 'created_at'),
        Index('uq_llm_generations_pending', 'farm_id', 'plan_id', unique=True, postgresql_where=text("status='pending'")),
    )
    farm_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    plan_id: Mapped[UUID]
    requested_by: Mapped[UUID]
    language: Mapped[str] = mapped_column(String(2))
    request_hash: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(16))
    context_version: Mapped[str] = mapped_column(String(64))
    context_hash: Mapped[str] = mapped_column(String(64))
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    reference_items: Mapped[list] = mapped_column(JSONB)
    validation: Mapped[dict[str, Any]] = mapped_column(JSONB)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    plan: Mapped[InspectionPlan] = relationship(viewonly=True)
