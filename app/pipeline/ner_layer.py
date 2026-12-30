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


def merge(presidio_ner_hits: list[EntityHit], ensemble_hits: list[EntityHit],
          regex_hits: list[EntityHit] | None = None) -> list[dict]:
    """[{value, type, sources, votes}] — the layer's canonical spans, sub-model span
    differences already merged. `sources` is the set of every EntityHit.model
    that contributed to a cluster (e.g. "presidio:SpacyRecognizer", "model_1",
    "model_3") — trace attribution only.

    `votes` is {model: best score that model gave this cluster}: the same
    information with the number kept. It IS consumed — see
    app/pipeline/ensemble_vote.py, where how many models agreed, and how
    strongly, decides whether an ensemble-only finding survives.

    `regex_hits` are the SAME chunk's regex-layer matches. They are not
    merged, reported or clustered here -- this layer's output is unchanged by
    them -- and exist only so span_sanity.drop_contained_spans has the
    deterministic spans of the chunk to measure a model's span against. The
    fragments that prompted the guard were cut out of an email address, a
    phone number and a card number, all three of which the regex layer
    matches whole; without them a chunk where no model offered the whole
    value has nothing to recognise the piece by."""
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
    # After the implausible check, not before: a span that straddles two
    # values ("ABCDE1234F,+91 98200") is not a thing other spans should be
    # judged to be pieces of.
    hits, fragments = span_sanity.drop_contained_spans(hits, regex_hits or ())
    if fragments:
        pipeline_log.info("ner span guard dropped %d fragment span(s): %s",
                          len(fragments), "; ".join(fragments[:8]))
    clusters = entity_match.cluster_hits(hits)
    out = []
    for c in clusters:
        # One model can hit the same cluster twice (two spans of the same
        # value). That is one voter, not two, so keep its best score rather
        # than letting a repeat inflate the count.
        votes: dict[str, float] = {}
        for h in c.hits:
            score = float(h.score or 0.0)
            if score > votes.get(h.model, -1.0):
                votes[h.model] = score
        out.append({"value": c.value, "type": c.type,
                    "sources": set(c.models), "votes": votes})
    return out
