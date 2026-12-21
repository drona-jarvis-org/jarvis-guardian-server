from __future__ import annotations

from typing import TypedDict


class GuardState(TypedDict, total=False):
    text: str
    chunks: list[str]
    entities: list[dict]   # [{value, type, bucket, scores}], "low" already dropped by END
