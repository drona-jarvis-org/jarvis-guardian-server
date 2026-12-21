"""
Tolerant parsing of the JSON array every LLM detection stage returns.

Both detection stages previously did:

    try:    data = json.loads(match.group(0))
    except: return []

so a truncated or malformed response was indistinguishable from "the model
found nothing". That is exactly what happened here: gpt-oss-20b is a reasoning
model, it spent its whole completion budget on reasoning tokens, and returned a
partial array with finish_reason=length. Every stage reported zero entities on a
document full of them, and the trace showed `in=0 -> out=0` after 9 seconds with
no indication anything had gone wrong.

Two changes:

- A failure is REPORTED — logged and written to the pipeline trace — so it never
  again looks like a clean empty result.
- A truncated array is SALVAGED. The objects before the cut are complete and
  perfectly usable; discarding them loses real detections for no benefit. The
  count of recovered vs lost objects is logged, so partial output is never
  mistaken for full output.
"""
from __future__ import annotations

import json
import re

from app.core import trace
from app.core.logging import pipeline_log

_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)
# One {...} object with no nested braces — detection items are flat.
_OBJECT_RE = re.compile(r"\{[^{}]*\}")

# Reasoning models wrap their deliberation in a tag and put the answer after it.
# This has to come off BEFORE anything else looks at the text, because _ARRAY_RE
# is greedy: it takes from the first "[" to the last "]" anywhere in the
# response, and reasoning prose is full of brackets. One observed reply opened
# with 13,000 characters of "<think>...the categories listed: chassis_vin,
# cheque_dd_number, [...]" before the real array — parsing that span yields
# garbage, or nothing, from a response that actually contained a perfectly good
# answer. An unclosed tag means the model was cut off mid-thought and never
# reached its answer; everything after the opening tag is deliberation, so drop
# it and let the salvage path report an empty result honestly.
_THINK_RE = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<(think|thinking|reasoning)>.*\Z", re.DOTALL | re.IGNORECASE)


def strip_reasoning(raw: str) -> str:
    """Remove <think>…</think> blocks so only the model's answer is parsed."""
    return _UNCLOSED_THINK_RE.sub("", _THINK_RE.sub("", raw))


def parse_entity_array(text: str, task: str) -> list[dict]:
    """Parse an LLM entity array, salvaging what a truncated response contains.

    `task` labels the stage in the log/trace so a failure is attributable.
    """
    raw = text or ""
    if not raw.strip():
        pipeline_log.warning("%s: empty LLM response — nothing to parse", task)
        trace.line("      (%s: EMPTY response — no entities parsed)", task)
        return []

    thinking = len(raw)
    raw = strip_reasoning(raw)
    if len(raw) != thinking:
        pipeline_log.info("%s: dropped %d chars of reasoning tags before parsing",
                          task, thinking - len(raw))
    if not raw.strip():
        pipeline_log.warning("%s: response was ONLY reasoning — the model never reached "
                             "its answer (%d chars of it)", task, thinking)
        trace.line("      (%s: response was entirely reasoning, no answer — 0 entities. "
                   "Raise max_tokens or turn the model's thinking off.)", task)
        return []

    match = _ARRAY_RE.search(raw)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, list):
                return [d for d in data if isinstance(d, dict)]
            pipeline_log.warning("%s: JSON parsed but is %s, not a list", task, type(data).__name__)
        except json.JSONDecodeError as exc:
            pipeline_log.warning("%s: array did not parse (%s) — salvaging objects", task, exc)
        else:
            return []

    # Salvage: take every complete {...} object we can find. A response cut
    # mid-object loses only that object, not the ones already emitted.
    salvaged = []
    for m in _OBJECT_RE.finditer(raw):
        try:
            obj = json.loads(m.group(0))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            salvaged.append(obj)

    if salvaged:
        pipeline_log.warning("%s: salvaged %d object(s) from a malformed/truncated response "
                             "(%d chars)", task, len(salvaged), len(raw))
        trace.line("      (%s: response malformed/truncated — SALVAGED %d object(s); "
                   "output is partial)", task, len(salvaged))
    else:
        pipeline_log.warning("%s: response unparseable and nothing salvageable (%d chars)",
                             task, len(raw))
        trace.line("      (%s: response UNPARSEABLE (%d chars) — 0 entities, this is a "
                   "FAILURE not an empty result)", task, len(raw))
    return salvaged
