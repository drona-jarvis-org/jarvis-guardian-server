"""
LLM layer — one independent detection pass over each chunk, plus the
precision-control call that adjudicates candidates the other two layers found
but this layer did not independently confirm.

Previously the pipeline made TWO LLM detection calls per chunk (an "intelligent
precision check" direct-detect and a separate "gpu_detection_mode" second
opinion) using near-identical prompts against near-identical config. Consumed
twice the latency and twice the token spend for what amounted to one signal:
"does an LLM, reading the whole chunk, think this is real PII in context."
Collapsed to one call, one provider config (`llm_provider` in config.yml).

Both calls are also asked for a `context` quote — the ~10-15 words around the
value in the source — since both already read the whole chunk and are best
placed to say where an entity came from. `context_window.window` is the
deterministic fallback for whenever the model omits it, the call fails
outright, or its answer doesn't actually contain the value.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from app.core import prompts, trace
from app.core.config import settings
from app.core.entity_taxonomy import TAXONOMY
from app.core.logging import pipeline_log
from app.pipeline import context_window
from app.pipeline.entity_types import REFERENCE_ID, normalize_type
from app.pipeline.json_parse import parse_entity_array
from app.pipeline.llm_providers.factory import chat

_MAX_CONTEXT_CHARS = 300


def _resolve_context(raw_context: object, chunk: str, value: str) -> str | None:
    ctx = str(raw_context or "").strip()
    if ctx and value in ctx and len(ctx) <= _MAX_CONTEXT_CHARS:
        return ctx
    return context_window.window(chunk, value)


def _entity_batches() -> list[list]:
    """The taxonomy, split into the groups of definitions one call may carry.

    Whole taxonomy in one prompt is ~39,000 characters. That request stopped
    coming back at all on a small model — a same-size body with a 4-token
    budget answers in 3.4s, while the real call with its 4096-token budget ran
    past five minutes with no response, the budget going on reasoning over a
    category list the model cannot hold at once. Ten definitions per call is
    ~11,700 characters, which answers.

    A batch size of 0 or less means "do not batch": one call, every entity —
    the old behaviour, kept because a larger model has no reason to pay for
    several round trips.
    """
    size = settings.llm_detection_batch_size
    if size <= 0 or len(TAXONOMY) <= size:
        return [list(TAXONOMY)]
    return [list(TAXONOMY[i:i + size]) for i in range(0, len(TAXONOMY), size)]


def _detect_batch(chunk: str, entries: list, label: str) -> list[dict]:
    """One detection call over `chunk`, offering only `entries` as categories.

    Returns raw parsed items; typing and collation happen in detect(). A failed
    batch returns nothing and is logged — it must not fail the others, since
    each batch covers different entity types and losing one loses only those.
    """
    result = chat(prompts.detection_prompt(entries, batched=bool(label)), chunk,
                  temperature=0.0, task=f"llm_detect{label}")
    if not result.ok:
        pipeline_log.warning("llm_detect%s call failed: %s", label, result.error)
        trace.line("      (llm_detect%s: CALL FAILED — %s)", label, result.error[:180])
        return []
    return list(parse_entity_array(result.text, f"llm_detect{label}"))


def detect(chunk: str) -> list[dict]:
    """[{value, type, context}] — this layer's independent read of the chunk.

    The entity definitions are sent in batches against the SAME chunk (see
    _entity_batches) and the findings are collated here, so the chunk is read
    once per batch but every category still gets offered.
    """
    if not chunk or not chunk.strip():
        return []

    batches = _entity_batches()
    if len(batches) == 1:
        items = _detect_batch(chunk, batches[0], "")
    else:
        labels = [f"[{i + 1}/{len(batches)}]" for i in range(len(batches))]
        trace.line("      (llm_detect: %d entity batch(es) of <=%d over this chunk)",
                   len(batches), settings.llm_detection_batch_size)
        workers = min(settings.llm_detection_max_parallel, len(batches))
        # Each batch runs inside its OWN copy of the calling context. A thread
        # pool does not inherit contextvars, and app/core/trace.py keeps the
        # request id in one — without this, every line a batch logs is filed
        # under "-" instead of the request it belongs to, which is precisely
        # the trace you need when one batch of ten is the one failing. A copy
        # per task, not one shared: a Context cannot be entered twice at once.
        tasks = [(b, lbl, copy_context()) for b, lbl in zip(batches, labels, strict=True)]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda t: t[2].run(_detect_batch, chunk, t[0], t[1]), tasks))
        items = [item for batch_items in results for item in batch_items]

    unmapped: dict[str, int] = {}
    # One entity per VALUE. Each batch saw only its own slice of the taxonomy,
    # so two batches can return the same span under different types — the batch
    # that holds the right definition names it, another may reach for
    # reference_id or the nearest thing it was given. A specific type therefore
    # beats reference_id; between two specific types the first wins and the
    # disagreement is logged, because that is a real signal about overlapping
    # definitions rather than noise to bury.
    by_value: dict[str, dict] = {}
    conflicts: list[str] = []
    for item in items:
        value = str(item.get("value", "")).strip()
        if not value or value not in chunk:
            continue
        raw_type = str(item.get("type", "")).strip()
        norm_type = normalize_type(raw_type)
        # Falling back to reference_id is how an unrecognised label survives at
        # all, but it is indistinguishable in the output from the model genuinely
        # answering "reference_id" — which hid a real bug: the model replied
        # "Email Address" for every address in a file and all eight landed as
        # reference_id. Count the raw labels that did not map so a recurrence is
        # visible in the log instead of looking like a detection quirk.
        if norm_type == REFERENCE_ID and raw_type.strip().lower() != REFERENCE_ID:
            unmapped[raw_type] = unmapped.get(raw_type, 0) + 1
        entity = {
            "value": value,
            "type": norm_type,
            "context": _resolve_context(item.get("context"), chunk, value),
        }
        seen = by_value.get(value)
        if seen is None:
            by_value[value] = entity
        elif seen["type"] == norm_type:
            pass                                    # same answer twice
        elif seen["type"] == REFERENCE_ID:
            by_value[value] = entity                # specific beats the catch-all
        elif norm_type != REFERENCE_ID:
            conflicts.append(f"{value!r}: {seen['type']} vs {norm_type}")

    out = list(by_value.values())
    if conflicts:
        pipeline_log.info("llm_detect: %d value(s) typed differently by different "
                          "entity batches, kept the first: %s",
                          len(conflicts), "; ".join(conflicts[:6]))
        trace.line("      (llm_detect: %d cross-batch type disagreement(s), first kept: %s)",
                   len(conflicts), "; ".join(conflicts[:3])[:160])
    if unmapped:
        summary = ", ".join(f"{t!r}x{n}" for t, n in sorted(unmapped.items()))
        pipeline_log.warning("llm_detect returned %d unmappable type label(s) -> reference_id: %s",
                             sum(unmapped.values()), summary)
        trace.line("      (llm_detect: %d label(s) not in the slug list -> reference_id: %s)",
                   sum(unmapped.values()), summary[:160])
    return out


def precision_control(chunk: str, candidates: list[dict]) -> dict[str, dict]:
    """One batched call adjudicating candidates the LLM layer did NOT already
    endorse (see app/pipeline/voting.needs_precision_check) — regex-only,
    ner-only, or regex+ner findings.

    `candidates`: [{"value", "type", "bucket", "evidence"}] — `evidence` is
    the human-readable cluster-shape summary from
    app/pipeline/clustering.evidence_for, e.g. "8 other values of this type
    look like 'AAAAdddddd'; this one is an OUTLIER".

    Returns {value: {"confirmed": bool, "context": str|None}} — context is
    populated for every candidate regardless of the confirmed/rejected
    verdict. Silent no-op (empty dict) on any failure — the caller must leave
    confidence unchanged rather than guess, since a failed adjudication is
    not evidence either way (context for those candidates falls back to a
    plain substring window at the call site, since the origin chunk is known
    even when this call fails).
    """
    if not candidates:
        return {}
    # bucket/evidence are optional. The pipeline always has them, but the
    # documented backend contract is adjudicate(chunk, candidates) with
    # value+type — that is all kev, nli and laya need, and requiring more
    # here made this the one backend that raised on a conforming candidate
    # (scripts/probe_precision.py --backend llm scored 0/10, every case
    # "undecided", because adjudicate() swallowed a KeyError per call).
    payload = "\n".join(
        f'{{"value": {c["value"]!r}, "type": "{c["type"]}", '
        f'"current_bucket": "{c.get("bucket", "medium")}", '
        f'"evidence": "{c.get("evidence", "")}"}}'
        for c in candidates
    )
    user = f"CHUNK:\n{chunk}\n\nCANDIDATES (one per line):\n{payload}"
    result = chat(prompts.PRECISION_CONTROL_SYSTEM_PROMPT, user, temperature=0.0,
                  task="precision_control")
    if not result.ok:
        pipeline_log.warning("precision_control call failed: %s", result.error)
        trace.line("      (precision_control: CALL FAILED — %d candidate(s) left "
                   "unchanged — %s)", len(candidates), result.error[:180])
        return {}
    out: dict[str, dict] = {}
    for item in parse_entity_array(result.text, "precision_control"):
        value = str(item.get("value", ""))
        if "confirmed" not in item:
            continue
        out[value] = {
            "confirmed": bool(item["confirmed"]),
            "context": _resolve_context(item.get("context"), chunk, value),
        }
    return out
