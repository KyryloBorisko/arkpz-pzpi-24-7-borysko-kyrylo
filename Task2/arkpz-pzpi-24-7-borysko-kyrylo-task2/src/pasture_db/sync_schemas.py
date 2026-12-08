"""Типізовані команди offline-v1 і сторінки незмінного журналу."""
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID
from pydantic import Field
from .schemas import DTO, CounterInput, CounterOutput
from .field_schemas import InspectionCreateData, InspectionPatch, IssueCreateData, IssuePatch

Version = Annotated[int, Field(strict=True, ge=1, le=9223372036854775807)]


class Command(DTO):
    operation_id: UUID
    resource_id: UUID


class InspectionCreateCommand(Command):
    resource_type: Literal["inspection"]
    action: Literal["create"]
    data: InspectionCreateData


class InspectionUpdateCommand(Command):
    resource_type: Literal["inspection"]
    action: Literal["update"]
    base_version: Version
    data: InspectionPatch


class EmptyData(DTO):
    pass


class InspectionDeleteCommand(Command):
    resource_type: Literal["inspection"]
    action: Literal["delete"]
    base_version: Version
    data: EmptyData


class IssueCreateCommand(Command):
    resource_type: Literal["issue"]
    action: Literal["create"]
    data: IssueCreateData


class IssueUpdateCommand(Command):
    resource_type: Literal["issue"]
    action: Literal["update"]
    base_version: Version
    data: IssuePatch


OfflineCommand = InspectionCreateCommand | InspectionUpdateCommand | InspectionDeleteCommand | IssueCreateCommand | IssueUpdateCommand


class OperationsRequest(DTO):
    operations: Annotated[list[OfflineCommand], Field(min_length=1, max_length=100)]


class OperationError(DTO):
    code: str
    message: str
    current_version: int | None = None


class OperationResult(DTO):
    operation_id: UUID
    status: int
    replayed: bool = False
    body: dict[str, Any] | None = None
    error: OperationError | None = None


class OperationsResponse(DTO):
    results: list[OperationResult]


class Tombstone(DTO):
    id: UUID
    version: int
    deleted_at: datetime


class ChangesQuery(DTO):
    after_revision: CounterInput = 0
    limit: Annotated[int, Field(ge=1, le=500)] = 100
    cursor: Annotated[str, Field(min_length=1, max_length=8192)] | None = None


class ChangeRead(DTO):
    revision: CounterOutput
    resource_type: str
    resource_id: UUID
    operation: Literal["upsert", "delete"]
    payload: dict[str, Any]


class ChangesResponse(DTO):
    items: list[ChangeRead]
    watermark: CounterOutput
    next_cursor: str | None = None
    last_revision: CounterOutput
