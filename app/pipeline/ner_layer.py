"""
NER layer — statistical span detection: Presidio's spaCy-backed NER
(PERSON/ORGANIZATION/LOCATION/... via `SpacyRecognizer`) plus the GLiNER /
token-classification ensemble (app/models/registry.py), clustered into one
vote per real-world entity.

The ensemble's own sub-models can each report a different span for the same
entity ("Priya" vs "Priya Sharma") — entity_match.cluster_hits collapses those
before this layer casts its single vote; how many sub-models agreed is not
exposed past this point, except as `sources` (below), purely for trace
attribution. Cross-layer agreement (regex/ner/llm) is what
app/pipeline/voting.py reasons about, not intra-layer agreement.

Takes the Presidio NER hits rather than calling presidio_adapter.predict()
itself — see regex_layer.py's docstring for why.
"""
from __future__ import annotations

from app.core.logging import pipeline_log
from app.models.base import EntityHit
from app.pipeline import entity_match, span_sanity
from app.pipeline.entity_types import normalize_type


def merge(presidio_ner_hits: list[EntityHit], ensemble_hits: list[EntityHit]) -> list[dict]:
    """[{value, type, sources}] — the layer's canonical spans, sub-model span
    differences already merged. `sources` is the set of every EntityHit.model
    that contributed to a cluster (e.g. "presidio:SpacyRecognizer", "model_1",
    "model_3") — trace attribution only, not consumed by voting."""
    hits, dropped = [], []
    for h in presidio_ner_hits + ensemble_hits:
        if span_sanity.is_implausible(normalize_type(h.type), h.value):
            dropped.append(f"{h.model}:{h.type}={h.value!r}")
            continue
        hits.append(h)
    if dropped:
        # Logged, not silent: a guard that removes a detection owes a record
        # of what it removed, or a real miss looks like a model that simply
        # did not fire.
        pipeline_log.info("ner span guard dropped %d implausible span(s): %s",
                          len(dropped), "; ".join(dropped[:8]))
    clusters = entity_match.cluster_hits(hits)
    return [{"value": c.value, "type": c.type, "sources": set(c.models)} for c in clusters]
