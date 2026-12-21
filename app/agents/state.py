"""Shared graph state types."""
from __future__ import annotations

from typing import TypedDict


class DetectionState(TypedDict, total=False):
    content: str
    precheck_hit: bool          # deterministic pre-check found a likely secret
    precheck_safe: bool         # deterministic pre-check is confident it's safe
    ner_findings: list[str]     # entity findings (TinyLM today, real NER later)
    llm_reason: str             # LLM verdict text
    backend_ok: bool
    blocked: bool
    reason: str


class ExtractionState(TypedDict, total=False):
    content: str
    reason: str
    llm_literals: list[str]     # from the extract chain
    ner_literals: list[str]     # from a NER pass (placeholder today)
    literals: list[str]         # validated, deduped
    backend_ok: bool


class MaskState(TypedDict, total=False):
    content: str
    reason: str
    literals: list[str]
    masked: str
    changed: bool
    backend_ok: bool
