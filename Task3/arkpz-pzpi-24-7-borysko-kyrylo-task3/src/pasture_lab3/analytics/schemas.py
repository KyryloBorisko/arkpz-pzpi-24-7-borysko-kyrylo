"""Контракти B01–B05: UTC, десяткові рядки й три наявні величини."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID
from pydantic import (AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field,
                      field_validator, model_validator)

MetricCode = Literal['water_level_pct','soil_moisture_pct','air_temperature_c']
ObjectType = Literal['pasture','water_point']
METRICS = {'water_level_pct','soil_moisture_pct','air_temperature_c'}


def decimal_string(value):
    if value is not None and not isinstance(value,(str,Decimal)):
        raise ValueError('Десяткове значення передавайте рядком.')
    return value


Number = Annotated[Decimal, BeforeValidator(decimal_string), Field(max_digits=9,decimal_places=3,allow_inf_nan=False)]


class AnalyticsDTO(BaseModel):
    model_config = ConfigDict(extra='forbid')


class AnalyticsThreshold(AnalyticsDTO):
    minimum: Number | None = None
    maximum: Number | None = None
    trend_epsilon: Number = Decimal('0.100')

    @model_validator(mode='after')
    def ordered(self):
        if self.minimum is None and self.maximum is None:
            raise ValueError('Потрібна хоча б одна порогова межа.')
        if self.minimum is not None and self.maximum is not None and self.minimum>self.maximum:
            raise ValueError('Мінімум не може перевищувати максимум.')
        if not 0<=self.trend_epsilon<=1000:
            raise ValueError('trend_epsilon має бути 0..1000.')
        return self


class AnalyticsParameters(AnalyticsDTO):
    max_age_minutes: Annotated[int,Field(strict=True,ge=1,le=1440)] = 60
    thresholds: dict[MetricCode,AnalyticsThreshold] = Field(default_factory=lambda:{
        'water_level_pct':AnalyticsThreshold(minimum='20'),
        'soil_moisture_pct':AnalyticsThreshold(minimum='25'),
        'air_temperature_c':AnalyticsThreshold(maximum='32'),
    })

    @model_validator(mode='after')
    def metric_ranges(self):
        if set(self.thresholds)!=METRICS:
            raise ValueError('Потрібні параметри всіх трьох величин.')
        for metric,rule in self.thresholds.items():
            low=Decimal('-80') if metric=='air_temperature_c' else Decimal('0')
            for value in (rule.minimum,rule.maximum):
                if value is not None and not low<=value<=100:
                    raise ValueError('Поріг поза технічним діапазоном величини.')
        return self


class AnalyticsSettingsWrite(AnalyticsDTO):
    expected_version: Annotated[int,Field(strict=True,ge=0,le=9223372036854775806)]
    parameters: AnalyticsParameters


class AnalyticsSettingsRead(AnalyticsDTO):
    version: int
    source: Literal['default','farm']
    parameters: AnalyticsParameters


class AnalyticsRunRequest(AnalyticsDTO):
    object_type: ObjectType
    object_id: UUID
    metric_code: MetricCode
    as_of: AwareDatetime

    @field_validator('as_of')
    @classmethod
    def utc(cls,value):
        value=value.astimezone(timezone.utc)
        if value<datetime(1970,1,8,tzinfo=timezone.utc):
            raise ValueError('as_of має бути не раніше 1970-01-08 UTC.')
        return value


class AnalyticsFindingRead(AnalyticsDTO):
    period: Literal['daily','weekly']
    window_start: datetime
    window_end: datetime
    usable_count: int
    excluded_count: int
    minimum: Decimal | None
    maximum: Decimal | None
    mean: Decimal | None
    slope_per_hour: Decimal | None
    trend_delta: Decimal | None
    trend: Literal['UP','DOWN','FLAT','INSUFFICIENT_DATA']
    state: Literal['NORMAL','WARNING','STALE','NO_DATA']
    reason_codes: list[str]
    evidence: dict[str,Any]


class AnalyticsRunSummary(AnalyticsDTO):
    id: UUID
    farm_id: UUID
    object_type: ObjectType
    object_id: UUID
    metric_code: MetricCode
    as_of: datetime
    watermark: str
    settings_version: int
    algorithm_version: str
    created_at: datetime


class AnalyticsRunRead(AnalyticsRunSummary):
    parameters: AnalyticsParameters
    findings: list[AnalyticsFindingRead]


class AnalyticsRunPage(AnalyticsDTO):
    items: list[AnalyticsRunSummary]
    next_cursor: str | None
