"""
Deterministic fallback for an entity's `context` field — a plain substring
window around a value inside its origin chunk.

The llm layer and precision control are both asked to hand back their own
context quote (they already read the whole chunk, so they can point at the
actual sentence/line an entity came from). This module is what fills the gap
when a call fails outright, the model omits the field, or its answer doesn't
actually contain the value — so "context" is a best-effort quote in every
case that qualifies for one, never silently null just because one particular
call had a bad day.
"""
from __future__ import annotations

_RADIUS = 60


def window(text: str, value: str, radius: int = _RADIUS) -> str | None:
    if not text or not value:
        return None
    idx = text.find(value)
    if idx < 0:
        return None
    start = max(0, idx - radius)
    end = min(len(text), idx + len(value) + radius)
    return text[start:end].strip() or None
