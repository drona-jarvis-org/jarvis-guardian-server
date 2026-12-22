"""Guardian request/response schemas."""
from __future__ import annotations

from pydantic import BaseModel


class ScanRequest(BaseModel):
    content: str


class ExtractRequest(BaseModel):
    content: str
    reason: str = ""


class FileRequest(BaseModel):
    file_path: str


class MaskStoreRequest(BaseModel):
    literals: list[str]
    reason: str = ""


class InspectRequest(BaseModel):
    content: str
    # Optional pre-split chunks (client may already have them); the whole
    # content is scanned as one chunk when omitted.
    chunks: list[str] | None = None


class ApplyRequest(BaseModel):
    action: str            # proceed | mask | anonymise | mask_all | mask_and_anonymise | cancel | edit
    content: str
    source: str = "claude_code"
    reason: str = ""       # verdict text from /inspect, helps targeted masking
