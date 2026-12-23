"""
Business logic behind every API — runs the detection graph, then shapes the
result into the {entity_type, count, entity_value} form every endpoint in the
spec shares, and layers anonymisation/masking/de-anonymisation on top.
"""
from __future__ import annotations

from app.core.config import settings
from app.pipeline import anonymisation
from app.pipeline.graph import run_detection
from app.services import pool_store


def detect_entities(text: str) -> list[dict]:
    """[{value, type, bucket, context}] — bucket is high/medium (low already
    dropped); context is the surrounding-text quote for entities the llm
    layer found directly or that went through precision control, None
    otherwise (see app.pipeline.graph.run_detection)."""
    if not text or not text.strip():
        return []
    return run_detection(text)


def summarize(entities: list[dict]) -> list[dict]:
    """Group by type -> [{entity_type, count, entity_value: [values...],
    context: [context-or-None, ...]}] — context is index-aligned with
    entity_value, one per value, in the same order."""
    by_type: dict[str, list[tuple[str, str | None]]] = {}
    for e in entities:
        by_type.setdefault(e["type"], []).append((e["value"], e.get("context")))
    return [
        {"entity_type": t, "count": len(pairs),
         "entity_value": [v for v, _ in pairs],
         "context": [c for _, c in pairs]}
        for t, pairs in by_type.items()
    ]


def anonymise_text(text: str, pool_key: str, entities: list[dict] | None = None) -> dict:
    """Returns {anonymised_text, mapping, summary}."""
    if entities is None:
        entities = detect_entities(text)
    if not entities:
        return {"anonymised_text": text, "mapping": {}, "summary": []}

    values = [e["value"] for e in entities]
    fixed = pool_store.get_fixed(pool_key, values)
    types = {e["value"]: e["type"] for e in entities}

    strategy = settings.anonymisation_strategy
    if strategy == "llm":
        mapping = anonymisation.contextual_anonymise(text, entities, fixed)
    elif strategy == "bank":
        mapping = anonymisation.bank_anonymise(text, entities, fixed)
    else:
        mapping = anonymisation.tag_anonymise(entities, fixed)

    pool_store.register(pool_key, mapping, types)
    anonymised_text = anonymisation.apply_mapping(text, mapping)
    return {"anonymised_text": anonymised_text, "mapping": mapping, "summary": summarize(entities)}


def mask_with_given_entities(text: str, entities: list[dict]) -> dict:
    """mask_api: caller supplies {value, type} pairs directly — no detection,
    no pool, just deterministic tag replacement."""
    mapping = {e["value"]: f"<{e['type']}>{anonymisation.random_string()}<{e['type']}>" for e in entities}
    masked_text = anonymisation.apply_mapping(text, mapping)
    summary = summarize(entities)
    return {"masked_text": masked_text, "summary": summary}


def deanonymise_text(text: str, pool_key: str) -> str:
    return anonymisation.deanonymise(text, pool_store.reverse_map(pool_key))
