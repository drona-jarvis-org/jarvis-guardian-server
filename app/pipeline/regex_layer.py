"""
Regex layer — extraction, not validation. Thin by design: the actual regex
patterns and their checksum/label validators live inside
app/models/presidio_adapter.py as ordinary Presidio recognizers, one per
app/core/entity_taxonomy.py entry that carries a `pattern`, plus Presidio's
own built-ins (email, IP, credit card with Luhn, US SSN, IBAN, ...). This
module only folds that layer's own duplicates — Presidio can return the same
span twice from two different recognizers (its built-in US_BANK_NUMBER and
our own bank_account pattern recognizer both matching one account number, for
instance); we keep the higher score and remember every recognizer that fired.

Takes already-fetched hits rather than calling presidio_adapter.predict()
itself: the NER layer needs the SAME analyze() call's other half (its
spaCy-NER hits), and calling predict() from both layers would run Presidio
twice per chunk. app/pipeline/graph.py calls it once and hands each layer its
half.
"""
from __future__ import annotations

from app.models.base import EntityHit


def fold(regex_hits: list[EntityHit]) -> list[dict]:
    """[{value, type, sources}] — every hit here passed a deterministic
    pattern and, where one exists, a checksum or label check. `sources` is
    the set of recognizer names (EntityHit.model, e.g. "presidio:pattern:pan"
    or "presidio:UsSsnRecognizer") that matched this exact (type, value) —
    purely for trace attribution, not consumed by voting."""
    best_score: dict[tuple[str, str], float] = {}
    sources: dict[tuple[str, str], set[str]] = {}
    for hit in regex_hits:
        key = (hit.type, hit.value)
        best_score[key] = max(best_score.get(key, 0.0), hit.score)
        sources.setdefault(key, set()).add(hit.model)
    return [{"value": v, "type": t, "sources": sources[(t, v)]} for (t, v) in best_score]
