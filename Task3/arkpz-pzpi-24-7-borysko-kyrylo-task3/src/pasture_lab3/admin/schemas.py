"""Allowlist полів, CAS без нових колонок і DTO без хешів/секретів."""
from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

Version = Annotated[int, Field(strict=True, ge=0, le=9223372036854775806)]
Name = Annotated[str, Field(min_length=1, max_length=120)]
Email = Annotated[str, Field(max_length=254, pattern=r'^[^@\s]+@[^@\s]+\.[^@\s]+$')]
Password = Annotated[SecretStr, Field(min_length=12, max_length=1024)]


class DTO(BaseModel):
    model_config = ConfigDict(extra='forbid', from_attributes=True)


class UserCreate(DTO):
    id: UUID
    email: Email
    display_name: Name
    locale: Literal['uk', 'en'] = 'uk'
    password: Password

    @field_validator('email', 'display_name', mode='before')
    @classmethod
    def trim(cls, value, info):
        if isinstance(value, str):
            return value.strip().lower() if info.field_name == 'email' else value.strip()
        return value


class UserPatch(DTO):
    expected_version: Version
    email: Email | None = None
    display_name: Name | None = None
    locale: Literal['uk', 'en'] | None = None
    trim = field_validator('email', 'display_name', mode='before')(UserCreate.trim.__func__)

    @model_validator(mode='after')
    def changed(self):
        keys = self.model_fields_set - {'expected_version'}
        if not keys or any(getattr(self, key) is None for key in keys):
            raise ValueError('Потрібне хоча б одне дозволене ненульове поле.')
        return self


class Versioned(DTO):
    expected_version: Version


class StateWrite(Versioned):
    is_active: Annotated[bool, Field(strict=True)]


class PasswordReset(Versioned):
    operator_password: Password
    new_password: Password


class OperatorWrite(StateWrite):
    operator_password: Password


class MembershipWrite(StateWrite):
    role: Literal['admin', 'worker']


class GlobalValue(DTO):
    value: Annotated[int, Field(strict=True, ge=1, le=1440)]


class GlobalSettingWrite(Versioned):
    value: GlobalValue


class AdminUserRead(DTO):
    id: UUID
    email: str
    display_name: str
    locale: str
    is_active: bool
    is_operator: bool
    version: int
    created_at: datetime


class MembershipRead(DTO):
    farm_id: UUID
    user_id: UUID
    role: str
    is_active: bool
    account_is_active: bool
    display_name: str
    version: int


class StationStateRead(DTO):
    id: UUID
    farm_id: UUID
    code: str
    is_active: bool
    has_token: bool
    key_revoked_at: datetime | None
    deactivated_at: datetime | None
    archived_at: datetime | None
    version: int
    as_of: datetime
    freshness: Literal['FRESH', 'STALE', 'NO_DATA']
    metrics: list[dict]


class StationTokenRead(DTO):
    station_id: UUID
    version: int
    token: str  # Лише одноразова відповідь видачі/ротації, ніколи журнал/стан.


class SettingRead(DTO):
    key: str
    version: int
    value: GlobalValue


class AuditRead(DTO):
    id: UUID
    farm_id: UUID | None
    actor_id: UUID | None
    action: str
    target_type: str
    target_id: UUID | None
    outcome: str
    details: dict
    created_at: datetime


T = TypeVar('T')
class AdminPage(DTO, Generic[T]):
    items: list[T]
    next_cursor: str | None


class Paging(DTO):
    limit: Annotated[int, Field(ge=1, le=100)] = 50
    cursor: Annotated[str | None, Field(max_length=8192)] = None


class UserQuery(Paging):
    q: Annotated[str | None, Field(max_length=100)] = None
    is_active: bool | None = None
    is_operator: bool | None = None
    farm_id: UUID | None = None


class MemberQuery(Paging):
    role: Literal['admin', 'worker'] | None = None
    is_active: bool | None = None


class AdminStationQuery(Paging):
    is_active: bool | None = None


class AuditQuery(Paging):
    actor_id: UUID | None = None
    action: Annotated[str | None, Field(max_length=80)] = None
    target_type: Annotated[str | None, Field(max_length=80)] = None
    outcome: Literal['success', 'failure'] | None = None
    from_time: AwareDatetime | None = None
    to_time: AwareDatetime | None = None

    @model_validator(mode='after')
    def ordered(self):
        if self.from_time and self.to_time and self.from_time >= self.to_time:
            raise ValueError('from_time має передувати to_time.')
        return self


class GlobalAuditQuery(AuditQuery):
    farm_id: UUID | None = None


class ReadyRead(DTO):
    server: Literal['up'] = 'up'
    postgres: Literal['available', 'unavailable']
    checked_at: datetime


class MonitoringRead(DTO):
    scope: Literal['system', 'farm']
    farm_id: UUID | None
    checked_at: datetime
    server: str
    postgres: str
    activity_window_hours: int
    users: dict
    stations: dict
    analysis_runs: int
    llm_generations: dict
    background_jobs: dict
