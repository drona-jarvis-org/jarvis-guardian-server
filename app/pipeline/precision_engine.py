"""
Confidence bucket constants and the ±1-step adjustment precision control
applies after an LLM adjudication.

The bucketing logic itself (which combination of layers reaches HIGH vs
MEDIUM) now lives in app/pipeline/voting.py, driven by config.yml's
confidence_rules — this module no longer computes a bucket from scores.
"""
from __future__ import annotations

HIGH, MEDIUM, LOW = "high", "medium", "low"

_ORDER = [LOW, MEDIUM, HIGH]


def upgrade(bucket: str) -> str:
    i = _ORDER.index(bucket)
    return _ORDER[min(i + 1, len(_ORDER) - 1)]


def downgrade(bucket: str) -> str:
    i = _ORDER.index(bucket)
    return _ORDER[max(i - 1, 0)]
