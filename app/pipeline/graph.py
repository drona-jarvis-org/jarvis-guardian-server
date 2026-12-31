"""
Detection pipeline — three independent layers, run in parallel, merged by
agreement, adjudicated against shape-cluster evidence, orchestrated as a
LangGraph StateGraph:

    chunk -> detect_chunks -> precision_control -> finalize -> END

Per chunk, three layers run concurrently (ThreadPoolExecutor):

    regex layer   deterministic patterns + validators (app/models/
                  presidio_adapter.py's Presidio recognizers)
    ner layer     Presidio's spaCy NER + the GLiNER/token-classification
                  ensemble (app/pipeline/ner_layer.py)
    llm layer     one independent LLM read of the chunk (app/pipeline/
                  llm_layer.py)

Presidio serves both the regex and NER layers from ONE analyze() call — it is
run once per chunk, not once per layer, and each layer folds its half.

Cross-chunk merge unions the SET of layers each entity was found by (not a
score) — that set, via app/pipeline/voting.py, is what decides an initial
confidence bucket: all three layers agreeing is high, an independent LLM read
plus one pattern layer is high, anything else is medium. There is no "low"
here by design; low is reached only by the next stage.

Precision control adjudicates once more, but only for candidates the LLM
layer did NOT already independently confirm (regex-only, ner-only, or
regex+ner) — asking the same model that already looked at the chunk to look
again would just re-confirm its own first answer. Each such candidate is sent
with EVIDENCE: its current bucket, and how its value's shape compares to every
other value of the same type found in the document (app/pipeline/clustering.py
— dominant shape vs. outlier). A "yes" upgrades the bucket by one step
(app/pipeline/precision_engine.upgrade), and an undecided or failed
adjudication leaves it alone.

A "no" downgrades it by one step ONLY if the backend is trusted to. A
downgrade lands in `low` and finalize drops `low`, so that is the power to
delete a detection — and the local zero-shot backends were measured rejecting
real PII (scripts/probe_precision.py). They are confirm-only by default:
their rejections are counted and ignored. See precision.downgrades_enabled().

WHO adjudicates is app/pipeline/precision/'s business: a local decision model
(laya), a local NLI model, kev-4b over HTTP, or the chat provider. That is
what lets this stage run in `local` mode, where there is no provider at all.

finalize drops anything left at "low" — which, by construction, can only be a
candidate precision control actively downgraded, not one no stage ever
reviewed.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from langgraph.graph import END, START, StateGraph

from app.core import trace
from app.core.config import settings
from app.models import presidio_adapter, registry
from app.pipeline import (
    clustering,
    context_window,
    ensemble_vote,
    entity_match,
    llm_layer,
    ner_layer,
    precision,
    regex_layer,
    span_sanity,
    voting,
)
from app.pipeline.chunking import chunk_text
from app.pipeline.precision_engine import LOW, downgrade, upgrade
from app.pipeline.state import GuardState


def _presidio_layers_enabled() -> bool:
    return settings.regex_layer_enabled or settings.ner_layer_enabled


def _timed(fn, *args):
    """Wraps a thread-pool task so its REAL execution time travels back with
    the result. Without this, the only timer available to trace a concurrent
    layer is a `with stage(...)` wrapped around the cheap fold/merge call that
    runs AFTER `.result()` — which reports a few milliseconds for a layer
    whose actual detection took several seconds, since the detection itself
    ran earlier, inside the pool, outside any `with` block on this thread.
    """
    t0 = time.monotonic()
    return fn(*args), int((time.monotonic() - t0) * 1000)


def _detect_chunk(chunk: str) -> list[dict]:
    """One chunk, all three layers, merged into [{value, type, layers:set}]."""
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_presidio = (pool.submit(_timed, presidio_adapter.predict, chunk)
                     if _presidio_layers_enabled() else None)
        f_ensemble = (pool.submit(_timed, registry.run_ensemble, chunk)
                     if settings.ner_layer_enabled else None)
        f_llm = pool.submit(_timed, llm_layer.detect, chunk) if settings.llm_layer_enabled else None

        (presidio_regex, presidio_ner), t_presidio = f_presidio.result() if f_presidio else (([], []), 0)
        ensemble_hits, t_ensemble = f_ensemble.result() if f_ensemble else ([], 0)
        llm_ents, t_llm = f_llm.result() if f_llm else ([], 0)

    # A url the recognizer cut out of an email address's local part is not
    # a site anybody wrote (span_sanity.drop_local_part_urls). Dropped once,
    # here, so the same list is clean for BOTH the regex layer's own output
    # and the container set ner_layer.merge reasons against below.
    presidio_regex, local_part_urls = span_sanity.drop_local_part_urls(presidio_regex)
    for dropped in local_part_urls:
        trace.line("regex: dropped %s", dropped)

    if settings.regex_layer_enabled:
        regex_ents = regex_layer.fold(presidio_regex)
        trace.report("regex", 0, regex_ents, t_presidio)
    else:
        trace.stage_skipped("regex", "detection.regex_layer=false")
        regex_ents = []

    if settings.ner_layer_enabled:
        # The regex half of the same Presidio call rides along as span
        # context for the fragment guard (ner_layer.merge's docstring), and
        # only when the operator has that layer switched on -- a layer turned
        # off should not quietly go on influencing another one's output.
        ner_ents = ner_layer.merge(
            presidio_ner, ensemble_hits,
            presidio_regex if settings.regex_layer_enabled else [])
        # presidio and the ensemble ran concurrently, so the data both layers
        # of ner depend on was ready at whichever finished LAST, not their sum.
        trace.report("ner", 0, ner_ents, max(t_presidio, t_ensemble))
    else:
        trace.stage_skipped("ner", "detection.ner_layer=false")
        ner_ents = []

    if settings.llm_layer_enabled:
        trace.report("llm", 0, llm_ents, t_llm)
    else:
        trace.stage_skipped("llm", "detection.llm_layer=false")

    # ── Merge across layers: union the layer-set per real-world entity ──────
    # `sources` (trace attribution only) and `context` (surrounding-text
    # evidence, only ever produced by the llm layer's own read) both ride
    # along — first non-empty context wins, since one quote per entity is
    # enough and the llm layer's own read is already the highest-quality
    # source of it.
    merged: list[dict] = []
    for layer_name, ents in ((voting.REGEX, regex_ents), (voting.NER, ner_ents), (voting.LLM, llm_ents)):
        for e in ents:
            placed = False
            for m in merged:
                if m["type"] == e["type"] and entity_match.same_entity(m["value"], e["value"]):
                    if len(e["value"]) > len(m["value"]):
                        m["value"] = e["value"]
                    m["layers"].add(layer_name)
                    m["sources"] |= e.get("sources", set())
                    for mdl, sc in (e.get("votes") or {}).items():
                        if sc > m["votes"].get(mdl, -1.0):
                            m["votes"][mdl] = sc
                    if e.get("context") and not m.get("context"):
                        m["context"] = e["context"]
                    placed = True
                    break
            if not placed:
                merged.append({"value": e["value"], "type": e["type"], "layers": {layer_name},
                               "sources": set(e.get("sources", ())),
                               "votes": dict(e.get("votes") or {}),
                               "context": e.get("context")})
    return merged


def _merge_entities(all_entities: list[list[dict]]) -> list[dict]:
    """Cross-chunk merge: same (type, value-contains-or-equals) entity found
    in multiple chunks unions its layer-sets (and sources/votes/context, same
    first-non-empty-wins rule as the per-chunk merge above)."""
    merged: list[dict] = []
    for chunk_entities in all_entities:
        for e in chunk_entities:
            placed = False
            for m in merged:
                if m["type"] == e["type"] and entity_match.same_entity(m["value"], e["value"]):
                    if len(e["value"]) > len(m["value"]):
                        m["value"] = e["value"]
                    m["layers"] |= e["layers"]
                    m["sources"] |= e.get("sources", set())
                    # Best score per model across chunks: the same model
                    # finding the same value twice is still one voter.
                    for mdl, sc in (e.get("votes") or {}).items():
                        if sc > m["votes"].get(mdl, -1.0):
                            m["votes"][mdl] = sc
                    if e.get("context") and not m.get("context"):
                        m["context"] = e["context"]
                    placed = True
                    break
            if not placed:
                merged.append({"value": e["value"], "type": e["type"], "layers": set(e["layers"]),
                               "sources": set(e.get("sources", set())),
                               "votes": dict(e.get("votes") or {}),
                               "context": e.get("context")})
    return merged


def _chunk_node(state: GuardState) -> dict:
    text = state.get("text") or ""
    chunks = chunk_text(text, settings.chunk_chars)
    trace.line("  %-18s in=%d chars -> out=%d chunk(s) (chunk_chars=%d)",
               "chunking", len(text), len(chunks), settings.chunk_chars)
    return {"chunks": chunks}


def _detect_chunks_node(state: GuardState) -> dict:
    chunks = state.get("chunks", [])
    per_chunk_entities: list[list[dict]] = []
    # value -> a chunk it was found in, for precision_control's evidence call.
    origin_chunk: dict[tuple[str, str], str] = {}

    for i, c in enumerate(chunks, 1):
        trace.line("  chunk %d/%d          len=%d", i, len(chunks), len(c))
        ents = _detect_chunk(c)
        for e in ents:
            origin_chunk.setdefault((e["type"], e["value"]), c)
        per_chunk_entities.append(ents)

    total = sum(len(x) for x in per_chunk_entities)
    merged = _merge_entities(per_chunk_entities)
    trace.line("  %-18s in=%d -> out=%d (cross-chunk dedupe)", "merge", total, len(merged))

    # ── Cluster evidence: per type, across the whole document ───────────────
    clusters_by_type = clustering.build([{"value": e["value"], "type": e["type"]} for e in merged])

    # ── Initial confidence from layer agreement ──────────────────────────────
    for e in merged:
        e["bucket"] = voting.confidence_for(e["layers"])

    # ── Precision control: only candidates the LLM layer did not endorse ────
    needing_check = ([e for e in merged if voting.needs_precision_check(e["layers"])]
                     if settings.precision_control_enabled else [])
    if not settings.precision_control_enabled:
        trace.stage_skipped("precision_control", "detection.precision_control=false")
    else:
        trace.line("  %-18s %d of %d candidate(s) lack an independent LLM read "
                   "— adjudicating with backend=%s",
                   "precision_control", len(needing_check), len(merged),
                   precision.resolve())

    by_chunk: dict[str, list[dict]] = {}
    for e in needing_check:
        chunk_text_for_e = origin_chunk.get((e["type"], e["value"]), chunks[0] if chunks else "")
        ev = clustering.evidence_for(e, clusters_by_type)
        by_chunk.setdefault(chunk_text_for_e, []).append(
            {"value": e["value"], "type": e["type"], "bucket": e["bucket"], "evidence": ev["summary"]})

    verdicts: dict[str, dict] = {}
    for chunk_text_key, candidates in by_chunk.items():
        with trace.stage("precision_control", candidates) as st:
            result = precision.adjudicate(chunk_text_key, candidates)
            verdicts.update(result)
            st.out([{"value": v, "type": "-", "bucket": ("high" if r["confirmed"] else "low")}
                   for v, r in result.items()])

    # Context is captured for EVERY candidate that went through precision
    # control, regardless of the confirmed/rejected verdict — and even when
    # adjudication failed/omitted a value outright, since the origin chunk is
    # already known and a plain substring window beats leaving it null.
    may_drop = precision.downgrades_enabled()
    refused = 0
    for e in needing_check:
        verdict = verdicts.get(e["value"])
        if verdict is not None:
            if verdict.get("context") and not e.get("context"):
                e["context"] = verdict["context"]
            if verdict["confirmed"] is True:
                e["bucket"] = upgrade(e["bucket"])
            elif verdict["confirmed"] is False:
                # A downgrade lands in `low`, and finalize DROPS `low`. The
                # local decision backends are not trusted to delete a finding
                # (see app/core/config.PrecisionConfig.allow_downgrade): both
                # shipped ones were measured rejecting real PII. Their "no" is
                # recorded and ignored, so the stage can only ever raise
                # confidence -- it never loses data it already found.
                if may_drop:
                    e["bucket"] = downgrade(e["bucket"])
                else:
                    refused += 1
        if not e.get("context"):
            chunk_src = origin_chunk.get((e["type"], e["value"]), chunks[0] if chunks else "")
            e["context"] = context_window.window(chunk_src, e["value"])

    if refused:
        trace.line("      (%d rejection(s) NOT applied: backend '%s' may raise "
                   "confidence but not drop a finding — set "
                   "precision.allow_downgrade=true to let it)",
                   refused, precision.resolve())

    # ── The ensemble's vote ────────────────────────────────────────────────
    # Everything above can only move a finding's confidence. This is the one
    # stage that asks whether an ensemble-only finding should exist at all:
    # how many models agreed, how strongly, what the adjudicator said, and
    # whether that entity's own F1 is good enough to be trusted.
    #
    # It runs here, after adjudication, because two of the three rules need
    # the verdict. Findings with regex or LLM evidence are not judged --
    # a checksummed regex match is not a model's guess (ensemble_vote.applies_to).
    if settings.ensemble_vote.enabled and settings.precision_control_enabled:
        voted_out = []
        for e in merged:
            if not ensemble_vote.applies_to(e["layers"]):
                continue
            verdict = verdicts.get(e["value"])
            confirmed = verdict.get("confirmed") if verdict else None
            d = ensemble_vote.decide(e["type"], e.get("votes") or {}, confirmed)
            e["vote_rule"] = d.rule
            if not d.keep:
                e["bucket"] = LOW          # finalize drops `low`
                voted_out.append(f"{e['type']}={e['value'][:28]!r} ({d.detail})")
        if voted_out:
            trace.line("  %-18s dropped %d ensemble-only finding(s): %s",
                       "ensemble_vote", len(voted_out), "; ".join(voted_out[:6]))
        else:
            trace.line("  %-18s no ensemble-only finding failed the rules",
                       "ensemble_vote")
    elif settings.ensemble_vote.enabled:
        # Rules 1 and 2 are unevaluable without a verdict, so rather than
        # silently falling back to "rule 3 only" -- which would quietly drop
        # every finding fewer than three models agreed on -- the stage steps
        # aside and says so.
        trace.stage_skipped("ensemble_vote",
                            "detection.precision_control=false (rules 1 and 2 "
                            "need an adjudicator)")

    return {"entities": merged}


def _finalize_node(state: GuardState) -> dict:
    all_ents = state.get("entities", [])
    kept = [e for e in all_ents if e["bucket"] != LOW]
    dropped = len(all_ents) - len(kept)
    trace.line("  %-18s kept=%d dropped_low=%d", "finalize", len(kept), dropped)
    if dropped:
        trace.line("      (dropped for bucket=low: %d — all actively downgraded by "
                   "precision control, not by an arbitrary threshold)", dropped)
    return {"entities": kept}


def _build():
    g = StateGraph(GuardState)
    g.add_node("chunk", _chunk_node)
    g.add_node("detect_chunks", _detect_chunks_node)
    g.add_node("finalize", _finalize_node)
    g.add_edge(START, "chunk")
    g.add_edge("chunk", "detect_chunks")
    g.add_edge("detect_chunks", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


detection_graph = _build()


def run_detection(text: str) -> list[dict]:
    """Returns the final [{value, type, bucket, context}] list — low already
    dropped. Same contract every endpoint (entity scan, PII scan, mask,
    anonymise) has always consumed via app.services.detection_service, plus
    one additive field: `context` — the surrounding-text quote captured for
    entities the llm layer found directly, or that went through precision
    control (confirmed or rejected alike). None for everything else (a plain
    regex+ner agreement the llm layer never had to look at)."""
    final = detection_graph.invoke({"text": text})
    return [{"value": e["value"], "type": e["type"], "bucket": e["bucket"], "context": e.get("context")}
            for e in final.get("entities", [])]
