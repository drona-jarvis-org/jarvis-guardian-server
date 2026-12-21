"""
Anonymisation — two interchangeable strategies behind one call site.

contextual_anonymisation=false (default): tag-based. Every entity becomes
    <type>randomstring<type> — fast, deterministic, no LLM call.

contextual_anonymisation=true: LLM invents a format-preserving, contextually
    plausible replacement per entity (see prompts.ANONYMIZE_SYSTEM_PROMPT).
    The LLM only proposes values; substitution itself is always a
    deterministic string replace here, never an LLM rewrite of the whole
    text — that is what makes verify()/de-anonymisation possible at all.

De-anonymisation is the same in both modes: reverse the pool's mapping.
"""
from __future__ import annotations

import json
import random
import re
import string

from app.core import prompts
from app.core.logging import pipeline_log
from app.pipeline.llm_providers.factory import chat

_RAND_LEN = 8


def random_string(n: int = _RAND_LEN) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


def tag_anonymise(entities: list[dict], fixed: dict[str, str]) -> dict[str, str]:
    """{value: type} -> {value: "<type>randomstring<type>"}, reusing any
    already-fixed replacement from the pool so repeats stay stable."""
    mapping = dict(fixed)
    for e in entities:
        if e["value"] in mapping:
            continue
        mapping[e["value"]] = f"<{e['type']}>{random_string()}<{e['type']}>"
    return mapping


_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def contextual_anonymise(chunk: str, entities: list[dict], fixed: dict[str, str]) -> dict[str, str]:
    """Same shape as tag_anonymise but replacements come from the LLM."""
    mapping = dict(fixed)
    todo = [e for e in entities if e["value"] not in mapping]
    if not todo:
        return mapping
    user_payload = json.dumps({
        "chunk": chunk,
        "entities": [{"value": e["value"], "type": e["type"]} for e in todo],
        "already_fixed": fixed,
    })
    result = chat(prompts.ANONYMIZE_SYSTEM_PROMPT, user_payload, temperature=0.4,
                  task="anonymise")
    if not result.ok:
        pipeline_log.warning("contextual_anonymise LLM call failed: %s — falling back to tags", result.error)
        return tag_anonymise(entities, fixed)

    match = _JSON_OBJECT_RE.search(result.text or "")
    proposed = {}
    if match:
        try:
            proposed = json.loads(match.group(0))
        except json.JSONDecodeError:
            proposed = {}

    taken = set(mapping.values())
    for e in todo:
        anon = str(proposed.get(e["value"], "")).strip()
        if not anon or anon == e["value"] or anon in taken or any(anon == o["value"] for o in entities):
            anon = f"<{e['type']}>{random_string()}<{e['type']}>"  # degenerate proposal -> tag fallback
        mapping[e["value"]] = anon
        taken.add(anon)
    return mapping


def apply_mapping(text: str, mapping: dict[str, str]) -> str:
    out = text
    for orig in sorted(mapping, key=len, reverse=True):
        out = out.replace(orig, mapping[orig])
    return out


def deanonymise(text: str, reverse_map: dict[str, str]) -> str:
    """anon -> original, longest-first so overlapping tag strings can't
    corrupt each other."""
    return apply_mapping(text, reverse_map)
