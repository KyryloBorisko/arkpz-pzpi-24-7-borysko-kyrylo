"""Дві таблиці результатів. Політики не дублюють system_settings."""
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4
from sqlalchemy import (BigInteger,CheckConstraint,DateTime,ForeignKeyConstraint,Index,Integer,
                        Numeric,String,UniqueConstraint,text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped,mapped_column,relationship
from pasture_db.base import Base

ANALYTIC_TABLE_NAMES=frozenset({'analysis_runs','analysis_findings'})


class AnalysisRun(Base):
    __tablename__='analysis_runs'
    __table_args__=(
        UniqueConstraint('farm_id','id'),
        ForeignKeyConstraint(['farm_id'],['public.farms.id'],ondelete='RESTRICT',onupdate='RESTRICT'),
        ForeignKeyConstraint(['requested_by'],['public.users.id'],ondelete='RESTRICT',onupdate='RESTRICT'),
        ForeignKeyConstraint(['farm_id','requested_by'],['public.farm_memberships.farm_id','public.farm_memberships.user_id'],ondelete='RESTRICT',onupdate='RESTRICT'),
        ForeignKeyConstraint(['farm_id','pasture_id'],['public.pastures.farm_id','public.pastures.id'],ondelete='RESTRICT',onupdate='RESTRICT'),
        ForeignKeyConstraint(['farm_id','pasture_id','water_point_id'],['public.water_points.farm_id','public.water_points.pasture_id','public.water_points.id'],ondelete='RESTRICT',onupdate='RESTRICT'),
        ForeignKeyConstraint(['metric_code'],['public.measurement_types.code'],ondelete='RESTRICT',onupdate='RESTRICT'),
        CheckConstraint('watermark >= 0 AND settings_version >= 0',name='nonnegative_versions'),
        CheckConstraint("jsonb_typeof(parameters) = 'object'",name='parameters_object'),
        CheckConstraint('isfinite(as_of) AND isfinite(created_at)',name='finite_times'),
        CheckConstraint("length(btrim(algorithm_version)) > 0",name='nonempty_algorithm'),
        Index('ix_analysis_runs_farm_created','farm_id','created_at','id'),
    )
    id: Mapped[UUID]=mapped_column(primary_key=True,default=uuid4)
    farm_id: Mapped[UUID]
    requested_by: Mapped[UUID]
    pasture_id: Mapped[UUID]
    water_point_id: Mapped[UUID | None]
    metric_code: Mapped[str]=mapped_column(String(32))
    as_of: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    watermark: Mapped[int]=mapped_column(BigInteger)
    settings_version: Mapped[int]=mapped_column(BigInteger)
    parameters: Mapped[dict[str,Any]]=mapped_column(JSONB)
    algorithm_version: Mapped[str]=mapped_column(String(64))
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),server_default=text('CURRENT_TIMESTAMP'))
    findings: Mapped[list['AnalysisFinding']]=relationship(viewonly=True,order_by='AnalysisFinding.period')


class AnalysisFinding(Base):
    __tablename__='analysis_findings'
    __table_args__=(
        ForeignKeyConstraint(['farm_id','run_id'],['public.analysis_runs.farm_id','public.analysis_runs.id'],ondelete='RESTRICT',onupdate='RESTRICT'),
        UniqueConstraint('run_id','period'),
        CheckConstraint("period IN ('daily','weekly')",name='period_values'),
        CheckConstraint("state IN ('NORMAL','WARNING','STALE','NO_DATA')",name='state_values'),
        CheckConstraint("trend IN ('UP','DOWN','FLAT','INSUFFICIENT_DATA')",name='trend_values'),
        CheckConstraint('usable_count >= 0 AND excluded_count >= 0',name='nonnegative_counts'),
        CheckConstraint('isfinite(window_start) AND isfinite(window_end) AND window_start < window_end',name='window_order'),
        CheckConstraint("jsonb_typeof(reason_codes) = 'array' AND jsonb_typeof(evidence) = 'object'",name='json_shapes'),
        CheckConstraint('(usable_count = 0 AND minimum IS NULL AND maximum IS NULL AND mean IS NULL) OR (usable_count > 0 AND minimum IS NOT NULL AND maximum IS NOT NULL AND mean IS NOT NULL AND minimum <= mean AND mean <= maximum)',name='statistics_shape'),
        CheckConstraint("(trend = 'INSUFFICIENT_DATA' AND slope_per_hour IS NULL AND trend_delta IS NULL) OR (trend <> 'INSUFFICIENT_DATA' AND slope_per_hour IS NOT NULL AND trend_delta IS NOT NULL)",name='trend_shape'),
        Index('ix_analysis_findings_farm_run','farm_id','run_id'),
    )
    id: Mapped[UUID]=mapped_column(primary_key=True,default=uuid4)
    farm_id: Mapped[UUID]
    run_id: Mapped[UUID]
    period: Mapped[str]=mapped_column(String(8))
    window_start: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    usable_count: Mapped[int]=mapped_column(Integer)
    excluded_count: Mapped[int]=mapped_column(Integer)
    minimum: Mapped[Decimal | None]=mapped_column(Numeric(14,6))
    maximum: Mapped[Decimal | None]=mapped_column(Numeric(14,6))
    mean: Mapped[Decimal | None]=mapped_column(Numeric(14,6))
    slope_per_hour: Mapped[Decimal | None]=mapped_column(Numeric(24,9))
    trend_delta: Mapped[Decimal | None]=mapped_column(Numeric(24,9))
    trend: Mapped[str]=mapped_column(String(24))
    state: Mapped[str]=mapped_column(String(8))
    reason_codes: Mapped[list[str]]=mapped_column(JSONB)
    evidence: Mapped[dict[str,Any]]=mapped_column(JSONB)
    run: Mapped[AnalysisRun]=relationship(viewonly=True)
