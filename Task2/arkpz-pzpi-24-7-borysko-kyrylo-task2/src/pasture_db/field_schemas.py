"""HTTP DTO оглядів, приватних фото та ручного журналу проблем."""
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator
from .schemas import DTO, Patch, Paging, UtcInput, Latitude, Longitude

Result = Literal["ok", "attention", "unavailable"]
Status = Literal["open", "in_progress", "resolved"]
Comment = Annotated[str, Field(max_length=4000)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class InspectionCreateData(DTO):
    pasture_id: UUID
    water_point_id: UUID | None = None
    occurred_at: UtcInput
    result: Result
    comment: Comment | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None

    @model_validator(mode="after")
    def coordinates(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Координати задаються парою.")
        return self


class InspectionCreate(InspectionCreateData):
    id: UUID


class InspectionPatch(Patch):
    nullable_fields = {"comment", "latitude", "longitude"}
    result: Result | None = None
    comment: Comment | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None


class InspectionRead(DTO):
    id: UUID
    farm_id: UUID
    pasture_id: UUID
    water_point_id: UUID | None
    author_id: UUID
    occurred_at: datetime
    result: Result
    comment: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class InspectionFilter(Paging):
    pasture_id: UUID | None = None
    water_point_id: UUID | None = None


class PhotoCreate(DTO):
    id: UUID
    mime_type: Literal["image/jpeg", "image/png"]
    size_bytes: Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    captured_at: UtcInput | None = None


class PhotoRead(DTO):
    id: UUID
    farm_id: UUID
    inspection_id: UUID
    uploaded_by: UUID
    mime_type: str
    size_bytes: int
    sha256: str
    captured_at: datetime | None
    upload_state: Literal["pending", "ready", "failed"]
    version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class IssueCreateData(DTO):
    pasture_id: UUID | None = None
    water_point_id: UUID | None = None
    station_id: UUID | None = None
    inspection_id: UUID | None = None
    title: Title
    description: Annotated[str, Field(max_length=8000)] | None = None
    opened_at: UtcInput

    @model_validator(mode="after")
    def target(self):
        if sum(value is not None for value in (self.pasture_id, self.water_point_id, self.station_id)) != 1:
            raise ValueError("Потрібна рівно одна ціль проблеми.")
        return self


class IssueCreate(IssueCreateData):
    id: UUID


class IssuePatch(Patch):
    nullable_fields = {"description"}
    title: Title | None = None
    description: Annotated[str, Field(max_length=8000)] | None = None
    status: Status | None = None
    note: Note | None = None

    @model_validator(mode="after")
    def note_requires_status(self):
        if self.note is not None and self.status is None:
            raise ValueError("note супроводжує зміну status; коментар додається окремою операцією.")
        return self


class IssueRead(DTO):
    id: UUID
    farm_id: UUID
    pasture_id: UUID | None
    water_point_id: UUID | None
    station_id: UUID | None
    inspection_id: UUID | None
    reported_by: UUID | None
    source: Literal["manual", "rule"]
    status: Status
    title: str
    description: str | None
    opened_at: datetime
    resolved_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class IssueFilter(Paging):
    status: Status | None = None
    pasture_id: UUID | None = None
    water_point_id: UUID | None = None
    station_id: UUID | None = None

    @model_validator(mode="after")
    def one_target(self):
        if sum(v is not None for v in (self.pasture_id, self.water_point_id, self.station_id)) > 1:
            raise ValueError("Дозволено фільтр лише однієї цілі.")
        return self


class EventCreate(DTO):
    id: UUID
    note: Note


class EventRead(DTO):
    id: UUID
    farm_id: UUID
    issue_id: UUID
    actor_id: UUID | None
    event_kind: Literal["created", "status_changed", "commented"]
    old_status: Status | None
    new_status: Status
    note: str | None
    created_at: datetime


class EventCreated(EventRead):
    issue_version: int
