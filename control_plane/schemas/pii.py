"""PII request/response schemas."""
from __future__ import annotations

from pydantic import BaseModel, Field


class PiiChunksRequest(BaseModel):
    chunks: list[str] = Field(default_factory=list)


class PiiAnonymizeRequest(BaseModel):
    chunks: list[str] = Field(default_factory=list)
    source: str = "claude_code"
    # Optional: entities already extracted by a prior /pii/extract call —
    # skips re-extraction server-side when provided.
    entities: list[dict] | None = None


class PiiPlaygroundRequest(BaseModel):
    """One block of text for the dashboard's round-trip test page."""
    text: str = ""
    source: str = "playground"


class PiiToggleRequest(BaseModel):
    enabled: bool


class PiiDeanonymizeRequest(BaseModel):
    chunks: list[str] = Field(default_factory=list)
    source: str = "claude_code"
