"""План та елементи; три явні FK до аналізів замість неявних JSON-зв’язків."""
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, CheckConstraint, DateTime, ForeignKeyConstraint,
                        Index, Integer, String, UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pasture_db.base import Base

PLANNING_TABLE_NAMES = frozenset({'inspection_plans', 'inspection_plan_items'})


class InspectionPlan(Base):
    __tablename__ = 'inspection_plans'
    __table_args__ = (
        ForeignKeyConstraint(['farm_id'], ['public.farms.id'], ondelete='RESTRICT'),
        ForeignKeyConstraint(['farm_id', 'requested_by'], ['public.farm_memberships.farm_id', 'public.farm_memberships.user_id'], ondelete='RESTRICT'),
        CheckConstraint('watermark >= 0 AND settings_version >= 0', name='nonnegative_versions'),
        CheckConstraint('isfinite(as_of) AND isfinite(created_at) AND isfinite(issues_as_of)', name='finite_times'),
        CheckConstraint("jsonb_typeof(parameters)='object'", name='parameters_object'),
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name='request_hash_hex'),
        CheckConstraint("length(btrim(algorithm_version))>0", name='nonempty_algorithm'),
        Index('ix_inspection_plans_farm_created', 'farm_id', 'created_at', 'id'),
    )
    farm_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    requested_by: Mapped[UUID]
    request_hash: Mapped[str] = mapped_column(String(64))
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    issues_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    watermark: Mapped[int] = mapped_column(BigInteger)
    settings_version: Mapped[int] = mapped_column(BigInteger)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB)
    algorithm_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text('CURRENT_TIMESTAMP'))
    items: Mapped[list['InspectionPlanItem']] = relationship(viewonly=True, order_by='InspectionPlanItem.rank')


class InspectionPlanItem(Base):
    __tablename__ = 'inspection_plan_items'
    __table_args__ = (
        ForeignKeyConstraint(['farm_id', 'plan_id'], ['public.inspection_plans.farm_id', 'public.inspection_plans.id'], ondelete='RESTRICT'),
        ForeignKeyConstraint(['farm_id', 'pasture_id'], ['public.pastures.farm_id', 'public.pastures.id'], ondelete='RESTRICT'),
        ForeignKeyConstraint(['farm_id', 'pasture_id', 'water_point_id'], ['public.water_points.farm_id', 'public.water_points.pasture_id', 'public.water_points.id'], ondelete='RESTRICT'),
        ForeignKeyConstraint(['farm_id', 'water_analysis_run_id'], ['public.analysis_runs.farm_id', 'public.analysis_runs.id'], ondelete='RESTRICT'),
        ForeignKeyConstraint(['farm_id', 'soil_analysis_run_id'], ['public.analysis_runs.farm_id', 'public.analysis_runs.id'], ondelete='RESTRICT'),
        ForeignKeyConstraint(['farm_id', 'temperature_analysis_run_id'], ['public.analysis_runs.farm_id', 'public.analysis_runs.id'], ondelete='RESTRICT'),
        UniqueConstraint('farm_id', 'plan_id', 'rank'),
        UniqueConstraint('farm_id', 'plan_id', 'pasture_id', 'water_point_id', postgresql_nulls_not_distinct=True),
        CheckConstraint('rank BETWEEN 1 AND 50', name='rank_range'),
        CheckConstraint('base_score BETWEEN 0 AND 100 AND trend_bonus BETWEEN 0 AND 100 AND issue_bonus BETWEEN 0 AND 100', name='score_components'),
        CheckConstraint('score = LEAST(100, base_score + trend_bonus + issue_bonus)', name='score_formula'),
        CheckConstraint("priority = CASE WHEN score=0 THEN 'NONE' WHEN score<30 THEN 'LOW' WHEN score<60 THEN 'MEDIUM' WHEN score<80 THEN 'HIGH' ELSE 'CRITICAL' END", name='priority_matches_score'),
        CheckConstraint("jsonb_typeof(object_snapshot)='object' AND jsonb_typeof(reasons)='array' AND jsonb_typeof(evidence)='object' AND jsonb_typeof(recommended_actions)='array'", name='json_shapes'),
        Index('ix_inspection_plan_items_farm_plan', 'farm_id', 'plan_id'),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    farm_id: Mapped[UUID]
    plan_id: Mapped[UUID]
    rank: Mapped[int] = mapped_column(Integer)
    pasture_id: Mapped[UUID]
    water_point_id: Mapped[UUID | None]
    object_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    water_analysis_run_id: Mapped[UUID]
    soil_analysis_run_id: Mapped[UUID]
    temperature_analysis_run_id: Mapped[UUID]
    base_score: Mapped[int] = mapped_column(Integer)
    trend_bonus: Mapped[int] = mapped_column(Integer)
    issue_bonus: Mapped[int] = mapped_column(Integer)
    score: Mapped[int] = mapped_column(Integer)
    priority: Mapped[str] = mapped_column(String(8))
    reasons: Mapped[list] = mapped_column(JSONB)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB)
    recommended_actions: Mapped[list[str]] = mapped_column(JSONB)
    plan: Mapped[InspectionPlan] = relationship(viewonly=True)
