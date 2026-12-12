"""Строгий контракт: жодних балів, координат, нових об’єктів чи інструментів."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field

Language = Literal['uk', 'en']
Text = Annotated[str, Field(strict=True, min_length=1, max_length=2000)]


class DTO(BaseModel):
    model_config = ConfigDict(extra='forbid')


class GenerationRequest(DTO):
    id: UUID
    language: Language = 'uk'
    allow_external: Annotated[bool, Field(strict=True)] = False


class ItemSupplement(DTO):
    item_id: UUID
    explanation: Text
    recommended_actions: Annotated[list[Text], Field(min_length=1, max_length=16)]
    evidence_ids: Annotated[list[UUID], Field(max_length=128)]
    warnings: Annotated[list[Text], Field(max_length=16)]


class LLMReply(DTO):
    language: Language
    items: Annotated[list[ItemSupplement], Field(min_length=1, max_length=50)]


class ReferenceItem(DTO):
    item_id: UUID
    object_id: UUID
    object_type: Literal['pasture', 'water_point']
    rank: int
    score: int
    priority: str


class GenerationRead(DTO):
    id: UUID
    plan_id: UUID
    language: Language
    provider: str
    model: str
    status: Literal['pending', 'succeeded', 'fallback']
    context_version: str
    context_hash: str
    created_at: datetime
    expires_at: datetime
    completed_at: datetime | None
    validation: dict
    reference_items: list[ReferenceItem]
    result: LLMReply | None
