from __future__ import annotations

from pydantic import BaseModel, Field


class ScanRequest(BaseModel):
    text: str


class MaskEntityIn(BaseModel):
    entity_type: str
    entity_value: str


class MaskRequest(BaseModel):
    text: str
    entities: list[MaskEntityIn] = Field(default_factory=list)


class AnonymiseRequest(BaseModel):
    text: str
    pool_key: str = ""     # caller-controlled identity for the reversible pool; auto-generated if omitted


class DeanonymiseRequest(BaseModel):
    text: str
    pool_key: str


class RegisterAppRequest(BaseModel):
    app_name: str
    expiry_days: int | None = None    # falls back to apps.default_expiry_days


# ── Guardian (credential/secret gate) ────────────────────────────────────────

class GuardianScanRequest(BaseModel):
    content: str


class GuardianExtractRequest(BaseModel):
    content: str
    reason: str = ""       # the verdict text from a prior /guardian/scan


class GuardianMaskRequest(BaseModel):
    content: str
    reason: str = ""
