from __future__ import annotations

from dataclasses import dataclass


@dataclass
class LLMResult:
    text: str
    ok: bool
    error: str = ""
