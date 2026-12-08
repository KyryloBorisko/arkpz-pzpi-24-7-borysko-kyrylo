"""DTO першого етапу: UUID, UTC, Decimal-рядки, без серверних секретів."""
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Generic, TypeVar, ClassVar, Literal
from uuid import UUID
import base64
import binascii
import re

from pydantic import (BaseModel, ConfigDict, Field, BeforeValidator, AfterValidator,
    PlainSerializer, WithJsonSchema, AwareDatetime, StringConstraints, model_validator)

from .telemetry import aware_utc


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


def decimal_string(value):
    if not isinstance(value, str) or not re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", value):
        raise ValueError("Потрібен десятковий рядок із крапкою.")
    return value


def counter_string(value):
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]{0,18}", value) or int(value) > 9223372036854775807:
        raise ValueError("Потрібен невід'ємний bigint як десятковий рядок.")
    return int(value)


def timestamp_string(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})", value):
        raise ValueError("Потрібен час RFC 3339 з часовим поясом.")
    return value


def b64_length(length):
    def decode(value):
        if not isinstance(value, str):
            raise ValueError("Потрібен Base64-рядок.")
        try:
            result = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("Некоректний Base64.") from None
        if len(result) != length or base64.b64encode(result).decode("ascii") != value:
            raise ValueError(f"Base64 має кодувати рівно {length} байтів.")
        return result
    return decode


def precise_scale(places):
    def check(value):
        if value.as_tuple().exponent < -places:
            raise ValueError(f"Дозволено не більше {places} знаків після крапки, без округлення.")
        return value
    return check


CounterInput = Annotated[int, BeforeValidator(counter_string), PlainSerializer(str, return_type=str, when_used="json"), WithJsonSchema({"type": "string", "pattern": "^(0|[1-9][0-9]{0,18})$"})]
CounterOutput = Annotated[int, PlainSerializer(str, return_type=str, when_used="json"), WithJsonSchema({"type": "string"}, mode="serialization")]
UtcInput = Annotated[AwareDatetime, BeforeValidator(timestamp_string), AfterValidator(aware_utc)]
DecimalInput = Annotated[Decimal, BeforeValidator(decimal_string)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Latitude = Annotated[DecimalInput, Field(ge=-90, le=90, max_digits=9, decimal_places=6), AfterValidator(precise_scale(6))]
Longitude = Annotated[DecimalInput, Field(ge=-180, le=180, max_digits=9, decimal_places=6), AfterValidator(precise_scale(6))]
Area = Annotated[DecimalInput, Field(gt=0, lt=1000000000000, max_digits=14, decimal_places=2), AfterValidator(precise_scale(2))]
Capacity = Annotated[DecimalInput, Field(gt=0, lt=1000000000, max_digits=12, decimal_places=3), AfterValidator(precise_scale(3))]
PublicKeyInput = Annotated[bytes, BeforeValidator(b64_length(32)), PlainSerializer(lambda b: base64.b64encode(b).decode("ascii"), return_type=str, when_used="json"), WithJsonSchema({"type": "string", "format": "byte"})]
SignatureInput = Annotated[bytes, BeforeValidator(b64_length(64)), PlainSerializer(lambda b: base64.b64encode(b).decode("ascii"), return_type=str, when_used="json"), WithJsonSchema({"type": "string", "format": "byte"})]
BytesOutput = Annotated[bytes, PlainSerializer(lambda b: base64.b64encode(b).decode("ascii"), return_type=str, when_used="json"), WithJsonSchema({"type": "string", "format": "byte"}, mode="serialization")]


class Patch(DTO):
    nullable_fields: ClassVar[set[str]] = set()

    @model_validator(mode="after")
    def provided_values(self):
        if not self.model_fields_set:
            raise ValueError("PATCH має містити хоча б одне поле.")
        for name in self.model_fields_set:
            if getattr(self, name) is None and name not in self.nullable_fields:
                raise ValueError("NULL дозволений лише для необов'язкових полів.")
        return self


class PastureCreate(DTO):
    id: UUID
    code: Code
    name: Name
    area_m2: Area | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None

    @model_validator(mode="after")
    def pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Широта й довгота задаються разом.")
        return self


class PasturePatch(Patch):
    nullable_fields = {"area_m2", "latitude", "longitude"}
    code: Code | None = None
    name: Name | None = None
    area_m2: Area | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None


class WaterPointCreate(DTO):
    id: UUID
    pasture_id: UUID
    code: Code
    name: Name
    capacity_l: Capacity | None = None
    latitude: Latitude
    longitude: Longitude


class WaterPointPatch(Patch):
    nullable_fields = {"capacity_l"}
    code: Code | None = None
    name: Name | None = None
    capacity_l: Capacity | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None


class StationCreate(DTO):
    id: UUID
    hardware_uid: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    code: Code
    name: Name
    public_key: PublicKeyInput


class StationPatch(Patch):
    code: Code | None = None
    name: Name | None = None


class DeploymentCreate(DTO):
    id: UUID
    pasture_id: UUID
    water_point_id: UUID | None = None
    starts_at: UtcInput
    previous_deployment_id: UUID | None = None
    previous_version: Annotated[int, Field(strict=True, ge=1)] | None = None

    @model_validator(mode="after")
    def previous_pair(self):
        if (self.previous_deployment_id is None) != (self.previous_version is None):
            raise ValueError("Попереднє розміщення та його версія задаються разом.")
        return self


class DeploymentClose(DTO):
    ends_at: UtcInput


class MeasurementInput(DTO):
    id: UUID
    deployment_id: UUID
    boot_id: UUID
    sample_seq: CounterInput
    metric_code: Literal["water_level_pct", "soil_moisture_pct", "air_temperature_c"]
    value: Annotated[DecimalInput, Field(max_digits=9, decimal_places=3), AfterValidator(precise_scale(3))]
    measured_at: UtcInput
    quality: Literal["valid", "suspect"]
    time_quality: Literal["synced", "estimated"]
    signature: SignatureInput

    @model_validator(mode="after")
    def technical_range(self):
        lower, upper = (-80, 100) if self.metric_code == "air_temperature_c" else (0, 100)
        if not lower <= self.value <= upper:
            raise ValueError("Показник поза технічним діапазоном.")
        return self


class DirectBatch(DTO):
    station_id: UUID
    items: Annotated[list[MeasurementInput], Field(min_length=1, max_length=500)]


class RelayBatch(DirectBatch):
    recovery_mode: Annotated[bool, Field(strict=True)] = False


class UserRead(DTO):
    id: UUID
    display_name: str
    locale: str


class FarmRead(DTO):
    id: UUID
    name: str
    timezone: str
    created_at: AwareDatetime


class FarmListItem(FarmRead):
    role: Literal["admin", "worker"]


class MetricRead(DTO):
    code: str
    unit: str
    name_uk: str
    name_en: str


class ResourceRead(DTO):
    id: UUID
    farm_id: UUID
    version: int
    created_at: AwareDatetime
    updated_at: AwareDatetime


class PastureRead(ResourceRead):
    code: str
    name: str
    area_m2: Decimal | None
    latitude: Decimal | None
    longitude: Decimal | None
    archived_at: AwareDatetime | None


class WaterPointRead(ResourceRead):
    pasture_id: UUID
    code: str
    name: str
    capacity_l: Decimal | None
    latitude: Decimal
    longitude: Decimal
    archived_at: AwareDatetime | None


class StationRead(ResourceRead):
    hardware_uid: str
    code: str
    name: str
    public_key: BytesOutput
    is_active: bool
    deactivated_at: AwareDatetime | None
    key_revoked_at: AwareDatetime | None
    archived_at: AwareDatetime | None
    current_deployment_id: UUID | None = None


class DeploymentRead(ResourceRead):
    station_id: UUID
    pasture_id: UUID
    water_point_id: UUID | None
    starts_at: AwareDatetime
    ends_at: AwareDatetime | None


class DeploymentCreated(DeploymentRead):
    closed_deployment_id: UUID | None = None


class MeasurementRead(DTO):
    id: UUID
    farm_id: UUID
    station_id: UUID
    deployment_id: UUID
    metric_code: str
    unit: str
    boot_id: UUID
    sample_seq: CounterOutput
    value: Decimal
    measured_at: AwareDatetime
    received_at: AwareDatetime
    ingest_revision: CounterOutput
    quality: str
    time_quality: str
    transport: str
    submitted_by: UUID | None
    signature: BytesOutput


class MeasurementReceipt(DTO):
    id: UUID
    status: Literal["accepted", "duplicate"]


class BatchResult(DTO):
    accepted: int
    duplicates: int
    ingest_revision: CounterOutput | None
    items: list[MeasurementReceipt]


Item = TypeVar("Item")


class Page(DTO, Generic[Item]):
    items: list[Item]
    next_cursor: str | None = None


class Items(DTO, Generic[Item]):
    items: list[Item]


class MeasurementPage(Page[MeasurementRead]):
    mode: Literal["history", "sync"]
    watermark: CounterOutput | None = None
    completed_ingest_revision: CounterOutput | None = None


class TokenRead(DTO):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = 900


class ErrorBody(DTO):
    code: str
    message: str
    details: dict = Field(default_factory=dict)


class ErrorRead(DTO):
    error: ErrorBody
    request_id: str


class Paging(DTO):
    limit: Annotated[int, Field(ge=1, le=200)] = 50
    cursor: Annotated[str, Field(max_length=8192)] | None = None


class PastureFilter(Paging):
    pasture_id: UUID | None = None


class MeasurementQuery(DTO):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    limit: Annotated[int, Field(ge=1, le=500)] = 100
    cursor: Annotated[str, Field(max_length=8192)] | None = None
    station_id: UUID | None = None
    deployment_id: UUID | None = None
    metric_code: Literal["water_level_pct", "soil_moisture_pct", "air_temperature_c"] | None = None
    from_time: UtcInput | None = Field(default=None, alias="from")
    to_time: UtcInput | None = Field(default=None, alias="to")
    after_ingest_revision: CounterInput | None = None
    until_revision: CounterInput | None = None

    @model_validator(mode="after")
    def mode_parameters(self):
        if self.cursor is not None:
            return self
        if self.after_ingest_revision is not None:
            if any(v is not None for v in (self.from_time, self.to_time, self.station_id, self.deployment_id, self.metric_code)):
                raise ValueError("Режим sync не поєднується з предметними/часовими фільтрами.")
        elif self.from_time is None or self.to_time is None or self.until_revision is not None:
            raise ValueError("Для історії потрібні from/to, для sync — after_ingest_revision.")
        return self
