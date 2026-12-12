"""Версіонований предметний JSON без акаунтів, credentials або довільних settings."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from pasture_db.schemas import PastureCreate, WaterPointCreate
from pasture_db.field_schemas import InspectionCreate, IssueCreate
from ..analytics.schemas import AnalyticsParameters
from ..planning.schemas import PlanningParameters

MAX_JSON_BYTES = 524288


class OpsDTO(BaseModel):
    model_config = ConfigDict(extra='forbid', from_attributes=True)


class PortableIssue(IssueCreate):
    status: Literal['open', 'in_progress', 'resolved'] = 'open'
    resolved_at: AwareDatetime | None = None

    @model_validator(mode='after')
    def portable_target(self):
        if self.station_id is not None:
            raise ValueError('Ідентичності станцій не переносяться предметним JSON.')
        if (self.status == 'resolved') != (self.resolved_at is not None):
            raise ValueError('resolved_at має відповідати статусу.')
        if self.resolved_at is not None and self.resolved_at < self.opened_at:
            raise ValueError('resolved_at має бути після opened_at.')
        return self


class PortableSettings(OpsDTO):
    analytics: AnalyticsParameters | None = None
    planning: PlanningParameters | None = None


class DomainDocument(OpsDTO):
    format: Literal['pasture-domain-v1'] = 'pasture-domain-v1'
    source_farm_id: UUID
    exported_at: AwareDatetime
    pastures: Annotated[list[PastureCreate], Field(max_length=1000)]
    water_points: Annotated[list[WaterPointCreate], Field(max_length=1000)]
    inspections: Annotated[list[InspectionCreate], Field(max_length=1000)]
    issues: Annotated[list[PortableIssue], Field(max_length=1000)]
    settings: PortableSettings = Field(default_factory=PortableSettings)

    @model_validator(mode='after')
    def links(self):
        groups = [self.pastures, self.water_points, self.inspections, self.issues]
        if sum(map(len, groups)) > 1000 or any(len({r.id for r in rows}) != len(rows) for rows in groups):
            raise ValueError('До 1000 унікальних предметних записів.')
        p = {r.id: r for r in self.pastures}
        w = {r.id: r for r in self.water_points}
        ins = {r.id: r for r in self.inspections}
        for row in self.water_points+self.inspections:
            if row.pasture_id not in p:
                raise ValueError('Пасовище має бути в документі.')
        for row in self.inspections:
            if row.water_point_id and (row.water_point_id not in w or w[row.water_point_id].pasture_id != row.pasture_id):
                raise ValueError('Поїлка огляду належить іншому пасовищу.')
        for row in self.issues:
            if row.pasture_id and row.pasture_id not in p or row.water_point_id and row.water_point_id not in w:
                raise ValueError('Ціль проблеми має бути в документі.')
            if row.inspection_id:
                target = ins.get(row.inspection_id)
                if target is None or (row.pasture_id and target.pasture_id != row.pasture_id) or (row.water_point_id and target.water_point_id != row.water_point_id):
                    raise ValueError('Посилання проблеми на огляд некоректне.')
        return self


class OpsRequest(OpsDTO):
    request_id: UUID


# Окремі output DTO: інакше FastAPI перейменує старі request components у *-Input.
class ExportPastureRead(PastureCreate):
    pass


class ExportWaterPointRead(WaterPointCreate):
    pass


class ExportInspectionRead(InspectionCreate):
    pass


class DomainExportRead(DomainDocument):
    pastures: Annotated[list[ExportPastureRead], Field(max_length=1000)]
    water_points: Annotated[list[ExportWaterPointRead], Field(max_length=1000)]
    inspections: Annotated[list[ExportInspectionRead], Field(max_length=1000)]


class ImportRequest(OpsRequest):
    document: DomainDocument


class JobRead(OpsDTO):
    id: UUID
    farm_id: UUID | None
    job_type: str
    state: str
    attempts: int
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    error_code: str | None
    result: dict | None


class CertificateStatus(OpsDTO):
    installed: bool
    certificate_id: UUID | None = None
    subject: str | None = None
    issuer: str | None = None
    not_before: str | None = None
    not_after: str | None = None
    sha256: str | None = None
    key_matches: bool | None = None
    valid_now: bool | None = None
    strong_key: bool | None = None
    chain_length: int | None = None
