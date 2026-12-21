"""
LCEL chains for each guardian task: format → LLM → (parse).

Each chain is a composed Runnable (the `|` operator). Graph nodes invoke these.
"""
from __future__ import annotations

import json

from langchain_core.runnables import RunnableLambda

from app.agents.llm_runnable import make_llm_runnable
from app.core.guardian_prompts import (
    EXTRACT_SYSTEM_PROMPT,
    MASK_SYSTEM_PROMPT,
    SCAN_SYSTEM_PROMPT,
)


def _parse_json_array(raw: str) -> list[str]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").lstrip("json").strip()
    start, end = cleaned.find("["), cleaned.rfind("]")
    if start != -1 and end > start:
        try:
            arr = json.loads(cleaned[start:end + 1])
            return [str(x) for x in arr] if isinstance(arr, list) else []
        except json.JSONDecodeError:
            return []
    return []


# scan: {"content"} → raw verdict text ("SENSITIVE: ..." | "ALLOWED")
scan_chain = (
    RunnableLambda(lambda d: {"system": SCAN_SYSTEM_PROMPT, "user": f"Message to scan:\n{d['content']}"},
                   name="fmt:scan")
    | make_llm_runnable("scan", 0.1)
)

# mask: {"content"} → sanitized text
mask_chain = (
    RunnableLambda(lambda d: {"system": MASK_SYSTEM_PROMPT, "user": d["content"]}, name="fmt:mask")
    | make_llm_runnable("mask", 0.0)
)

# extract: {"content","reason"} → list[str] of candidate literals
extract_chain = (
    RunnableLambda(
        lambda d: {"system": EXTRACT_SYSTEM_PROMPT,
                   "user": f"Text to scan:\n{d['content']}"
                           + (f"\n\nA prior scan reported: {d['reason'][:400]}" if d.get("reason") else "")},
        name="fmt:extract",
    )
    | make_llm_runnable("extract", 0.0)
    | RunnableLambda(_parse_json_array, name="parse:json-array")
)
