from __future__ import annotations

from pydantic import BaseModel, Field


class EntitySummary(BaseModel):
    entity_type: str
    count: int
    entity_value: list[str]
    # Index-aligned with entity_value: the surrounding-text quote captured for
    # an entity the llm layer found directly, or that went through precision
    # control (confirmed or rejected alike) — None where neither applies, so
    # a plain regex+ner agreement the llm layer never had to look at.
    # Additive field — existing consumers reading entity_value are unaffected.
    context: list[str | None] = Field(default_factory=list)


class SensitivityScanResponse(BaseModel):
    ok: bool = True
    has_sensitive_data: bool
    entities: list[EntitySummary] = Field(default_factory=list)


class ScanMaskResponse(BaseModel):
    ok: bool = True
    has_sensitive_data: bool
    masked_text: str
    entities: list[EntitySummary] = Field(default_factory=list)


class MaskResponse(BaseModel):
    ok: bool = True
    masked_text: str
    entities: list[EntitySummary] = Field(default_factory=list)


class EntityScanResponse(BaseModel):
    ok: bool = True
    has_sensitive_data: bool
    entities: list[EntitySummary] = Field(default_factory=list)


class AnonymiseResponse(BaseModel):
    ok: bool = True
    anonymised_value: str
    pool_key: str
    entities: list[EntitySummary] = Field(default_factory=list)
    # original -> replacement, so a caller (jarvis_server) can persist the pairs
    # for its own de-anonymisation record and audit log.
    mapping: dict[str, str] = Field(default_factory=dict)


class DeanonymiseResponse(BaseModel):
    ok: bool = True
    text: str


class RegisterAppResponse(BaseModel):
    ok: bool = True
    app_name: str
    app_key: str
    app_secret: str    # shown exactly once — not recoverable after this response
    expiry_days: int
    expires_at: int
    created_at: int


# ── Guardian (credential/secret gate) ────────────────────────────────────────

class GuardianScanResponse(BaseModel):
    ok: bool = True
    blocked: bool
    reason: str = ""
    backend_ok: bool = True


class GuardianExtractResponse(BaseModel):
    ok: bool = True
    literals: list[str] = Field(default_factory=list)
    backend_ok: bool = True


class GuardianMaskResponse(BaseModel):
    ok: bool = True
    masked: str
    backend_ok: bool = True
