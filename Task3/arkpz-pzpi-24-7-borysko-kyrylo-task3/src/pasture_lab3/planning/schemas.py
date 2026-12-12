"""Контракти B06–B10; бали прототипу не є агрономічними нормами."""
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field, field_validator
from ..analytics.schemas import AnalyticsDTO, AnalyticsRunRequest

Score = Annotated[int, Field(strict=True, ge=0, le=100)]


class PlanningParameters(AnalyticsDTO):
    water_level_score: Score = 60
    soil_moisture_score: Score = 35
    air_temperature_score: Score = 30
    stale_score: Score = 40
    no_data_score: Score = 45
    trend_bonus: Score = 15
    issue_bonus: Score = 20


class PlanningSettingsWrite(AnalyticsDTO):
    expected_version: Annotated[int, Field(strict=True, ge=0, le=9223372036854775806)]
    parameters: PlanningParameters


class PlanningSettingsRead(AnalyticsDTO):
    version: int
    source: Literal['default', 'farm']
    parameters: PlanningParameters


class PlanRequest(AnalyticsDTO):
    id: UUID
    as_of: datetime
    expected_settings_version: Annotated[int, Field(strict=True, ge=0, le=9223372036854775806)]
    analysis_run_ids: Annotated[list[UUID], Field(min_length=3, max_length=150)]

    @field_validator('as_of', mode='before')
    @classmethod
    def utc(cls, value):
        # Повторне використання часового контракту аналітики без нового маршруту.
        return AnalyticsRunRequest(object_type='pasture', object_id=UUID(int=0),
                                   metric_code='water_level_pct', as_of=value).as_of

    @field_validator('analysis_run_ids')
    @classmethod
    def canonical_ids(cls, value):
        return sorted(set(value), key=lambda uid: uid.int)


class PlanItemRead(AnalyticsDTO):
    rank: int
    object_type: Literal['pasture', 'water_point']
    object_id: UUID
    object_snapshot: dict[str, Any]
    water_analysis_run_id: UUID
    soil_analysis_run_id: UUID
    temperature_analysis_run_id: UUID
    base_score: int
    trend_bonus: int
    issue_bonus: int
    score: int
    priority: Literal['NONE', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL']
    reasons: list[dict[str, Any]]
    evidence: dict[str, Any]
    recommended_actions: list[str]


class PlanSummary(AnalyticsDTO):
    id: UUID
    farm_id: UUID
    requested_by: UUID
    as_of: datetime
    created_at: datetime
    issues_as_of: datetime
    watermark: str
    settings_version: int
    algorithm_version: str


class PlanRead(PlanSummary):
    parameters: PlanningParameters
    items: list[PlanItemRead]


class PlanPage(AnalyticsDTO):
    items: list[PlanSummary]
    next_cursor: str | None
