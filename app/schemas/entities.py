"""Request/response models for entity management."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class EntitySummary(BaseModel):
    """One row of the portal's entity table."""
    slug: str
    entity_name: str
    category: str
    jurisdictions: str
    regulations: str
    risk: str
    enabled: bool
    # One realistic replacement value per line. What this entity is
    # anonymised to; empty means "generate one on demand".
    surrogate_bank: str = ""
    is_builtin: bool
    validator: str
    has_regex: bool
    updated_at: datetime


class EntityDetail(BaseModel):
    slug: str
    entity_name: str
    description: str
    regex_patterns: str
    validator: str
    context_keywords: str
    ner_labels: str
    layers: str
    llm_validated: bool
    label_required: bool
    score: float
    category: str
    jurisdictions: str
    regulations: str
    risk: str
    enabled: bool
    # One realistic replacement value per line. What this entity is
    # anonymised to; empty means "generate one on demand".
    surrogate_bank: str = ""
    is_builtin: bool
    created_at: datetime
    updated_at: datetime


class EntityPatch(BaseModel):
    """A partial update. Only the fields supplied are changed, which is what
    lets the portal save one edited field without having to send -- and risk
    clobbering -- every other one."""
    entity_name: str | None = None
    description: str | None = None
    regex_patterns: str | None = None
    validator: str | None = None
    context_keywords: str | None = None
    ner_labels: str | None = None
    layers: str | None = None
    llm_validated: bool | None = None
    label_required: bool | None = None
    score: float | None = Field(None, ge=0.0, le=1.0)
    category: str | None = None
    jurisdictions: str | None = None
    regulations: str | None = None
    risk: str | None = None
    enabled: bool | None = None
    surrogate_bank: str | None = None


class RevisionEntry(BaseModel):
    field: str
    old_value: str | None
    new_value: str | None
    changed_by: str
    changed_at: datetime


class PatternTestRequest(BaseModel):
    regex_patterns: str = Field(..., description="one pattern per line, as stored")
    text: str = Field(..., max_length=100_000)
    validator: str | None = None


class PatternMatch(BaseModel):
    value: str
    start: int
    end: int
    # None when no validator is configured -- distinct from False, which means
    # a validator ran and rejected the value.
    validator_passed: bool | None = None


class PatternTestResponse(BaseModel):
    matches: list[PatternMatch]
    pattern_count: int
