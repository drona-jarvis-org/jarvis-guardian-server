"""URL guard request/response schemas."""
from __future__ import annotations

from pydantic import BaseModel, Field


class UrlCheckRequest(BaseModel):
    urls: list[str] = Field(default_factory=list)
    tool: str = ""
    source: str = "claude_code"


class UrlDecisionRequest(BaseModel):
    url: str
    tool: str = ""
    source: str = "claude_code"
    action: str = "proceed"          # proceed | stop | ask


class WhitelistAddRequest(BaseModel):
    entry: str
    note: str = ""


class UrlToggleRequest(BaseModel):
    enabled: bool
