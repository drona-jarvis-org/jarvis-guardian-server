"""
Wire-level body masking — shared shape-walking logic for any gateway
(Claude today; a Cursor/Codex gateway can reuse this against their own body
shapes, since both are "JSON with nested string fields").
"""
from __future__ import annotations

import json

_MASK_TOKEN = "[MASKED]"


def _mask_value(val, literals: list[str]):
    if isinstance(val, str):
        for lit in literals:
            if lit in val:
                val = val.replace(lit, _MASK_TOKEN)
        return val
    if isinstance(val, list):
        return [_mask_value(v, literals) for v in val]
    if isinstance(val, dict):
        return {k: _mask_value(v, literals) for k, v in val.items()}
    return val


def mask_json_body(raw: bytes, literals: list[str]) -> tuple[bytes, int]:
    """Replace every recorded literal in every string field of a JSON body.

    Returns (possibly-rewritten body, occurrences replaced). If the body isn't
    valid JSON or there's nothing to mask, returns the original bytes unchanged
    with 0 — callers must forward the original body in that case (never drop it).
    """
    if not literals:
        return raw, 0
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return raw, 0
    before = json.dumps(obj, ensure_ascii=False)
    hits = sum(before.count(lit) for lit in literals)
    if not hits:
        return raw, 0
    masked_obj = _mask_value(obj, literals)
    return json.dumps(masked_obj, ensure_ascii=False).encode("utf-8"), hits


def _substitute_value(val, pairs: list[tuple[str, str]]):
    if isinstance(val, str):
        for orig, anon in pairs:
            if orig in val:
                val = val.replace(orig, anon)
        return val
    if isinstance(val, list):
        return [_substitute_value(v, pairs) for v in val]
    if isinstance(val, dict):
        return {k: _substitute_value(v, pairs) for k, v in val.items()}
    return val


def substitute_json_body(raw: bytes, mapping: dict[str, str]) -> tuple[bytes, int]:
    """Replace each mapping key with its value in every string field of a JSON
    body (the PII pool's original→anonymised substitution on the request
    path). Same contract as mask_json_body: invalid JSON or zero hits →
    original bytes unchanged, 0."""
    if not mapping:
        return raw, 0
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return raw, 0
    # Longest-first so overlapping originals can't corrupt each other.
    pairs = sorted(mapping.items(), key=lambda kv: len(kv[0]), reverse=True)
    before = json.dumps(obj, ensure_ascii=False)
    hits = sum(before.count(orig) for orig, _ in pairs)
    if not hits:
        return raw, 0
    new_obj = _substitute_value(obj, pairs)
    return json.dumps(new_obj, ensure_ascii=False).encode("utf-8"), hits


def collect_strings(raw: bytes, *, limit: int = 200_000) -> list[str]:
    """Every string value in a JSON body, in document order.

    The gateway cannot assume a request shape — Anthropic's `messages`,
    OpenAI's `messages`, a system prompt, tool definitions and tool results
    all carry user content, and each provider spells them differently. Walking
    every string is what keeps this provider-agnostic, exactly as masking and
    substitution already are.

    `limit` caps the total characters handed to the scanner so one very large
    request cannot turn into an unbounded engine call.
    """
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return []

    out: list[str] = []
    total = 0

    def walk(v):
        nonlocal total
        if total >= limit:
            return
        if isinstance(v, str):
            if v.strip():
                out.append(v)
                total += len(v)
        elif isinstance(v, dict):
            for item in v.values():
                walk(item)
        elif isinstance(v, list):
            for item in v:
                walk(item)

    walk(obj)
    return out
