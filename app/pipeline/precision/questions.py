"""
The decision question every precision backend asks, and how its answer is read.

laya and kev-4b happen to share one schema — a `state` (the text) plus a dict
of typed `questions`, answered with calibrated probabilities — so the question
building and the answer reading live here once and both backends use them.
The NLI backend asks the same question in its own idiom (premise/hypothesis)
and reuses `decide()` to turn a probability into a verdict.

We use the `noul` (yes/no) question type: precision control is a yes/no about
one candidate, and a probability is exactly what the bucket adjustment needs.

The abstain rule is the point of this module. A backend that is unsure must
return NOTHING for that candidate, not a guess. The caller's contract is that
a value absent from the result is left at the bucket layer-agreement gave it
(app/pipeline/graph.py) — so silence costs nothing, while a coin-flip would
move a real finding to `low` and `finalize` would then drop it.
"""
from __future__ import annotations

from app.core.entity_taxonomy import TAXONOMY_BY_SLUG
from app.pipeline import context_window

# A definition is prose written for a human and for the LLM prompts; the
# decision models have a far smaller context than those prompts assume (laya's
# English encoder is 512 tokens, kev-4b is 8,192 for the WHOLE request). Each
# question therefore carries a short definition, not the full taxonomy entry.
_MAX_DEFINITION_CHARS = 280

# One stable id per candidate. Both engines key answers by the question id, so
# it must round-trip exactly; candidate values can contain anything at all and
# make poor keys.
_QID = "c%d"


def definition_for(entity_type: str) -> tuple[str, str]:
    """(display name, short definition) for a type, from the live taxonomy.

    Falls back to the slug itself for the handful of auxiliary types that are
    defined in prompts rather than the CSV (person_name, email, …) — asking
    "is this a real email address" needs no definition to be a fair question.
    """
    entry = TAXONOMY_BY_SLUG.get(entity_type)
    if entry is None:
        return entity_type.replace("_", " "), ""
    definition = (entry.description or "").strip().replace("\n", " ")
    if len(definition) > _MAX_DEFINITION_CHARS:
        definition = definition[:_MAX_DEFINITION_CHARS].rsplit(" ", 1)[0] + "…"
    return entry.name or entity_type, definition


def instructions_for(candidate: dict) -> str:
    """The yes/no question for one candidate, with its cluster evidence.

    The evidence string is the same one precision control has always sent the
    LLM (app/pipeline/clustering.evidence_for) — "8 other values of this type
    look like 'AAAAdddddd'; this one is an OUTLIER". It is the part that makes
    this a real adjudication rather than a second opinion on the regex.
    """
    name, definition = definition_for(candidate["type"])
    parts = [f'Is "{candidate["value"]}" a genuine {name} in this text?']
    if definition:
        parts.append(f"A {name} is: {definition}")
    evidence = (candidate.get("evidence") or "").strip()
    if evidence:
        parts.append(f"Evidence from the rest of the document: {evidence}")
    parts.append("Answer no if it is a placeholder, an example, a test value, "
                 "a random string, or a value of some other kind.")
    return " ".join(parts)


def build(candidates: list[dict]) -> tuple[dict[str, dict], dict[str, str]]:
    """(questions payload, qid -> candidate value).

    Both engines answer every question against the same `state` in one pass,
    and the questions cannot read each other — which is what we want: each
    candidate is adjudicated on the text and its own evidence, not on whatever
    verdict a neighbouring candidate just received.
    """
    questions: dict[str, dict] = {}
    by_qid: dict[str, str] = {}
    for i, c in enumerate(candidates):
        qid = _QID % i
        questions[qid] = {"type": "noul", "instructions": instructions_for(c)}
        by_qid[qid] = c["value"]
    return questions, by_qid


def states_for(chunk: str, candidates: list[dict], radius: int,
               max_chars: int) -> list[tuple[str, list[dict]]]:
    """Split one chunk into (state, candidates) groups small enough to ask about.

    The LLM backend can be handed a whole 4,000-character chunk. The decision
    models cannot: laya's English encoder stops at 512 tokens, and kev-4b's
    8,192 covers the entire request, questions included. Truncating the chunk
    would be the obvious fix and the wrong one — the candidate's own value can
    fall outside the truncation, and then the model is asked about a string
    that is not in the text it was given.

    So a long chunk becomes one state per candidate window instead, keyed by
    the window text, which means candidates that sit in the same sentence are
    still adjudicated together in one call. A value that cannot be located at
    all (it was normalised during detection) falls back to the head of the
    chunk, which is no worse than the truncation it replaces.
    """
    if not candidates:
        return []
    if len(chunk) <= max_chars:
        return [(chunk, candidates)]
    grouped: dict[str, list[dict]] = {}
    for c in candidates:
        state = context_window.window(chunk, c["value"], radius) or chunk[:max_chars]
        grouped.setdefault(state[:max_chars], []).append(c)
    return list(grouped.items())


def decide(probability: float, threshold: float) -> bool | None:
    """yes / no / undecided, from one probability.

    `threshold` is a two-sided band, not a cutoff: p >= t confirms, p <= 1-t
    rejects, and anything between is None — undecided. A single 0.5 cutoff
    would turn every near-tie into a confident-looking verdict that moves a
    bucket, which is precisely the failure this stage exists to avoid.
    """
    if probability >= threshold:
        return True
    if probability <= 1.0 - threshold:
        return False
    return None


def read(answers: dict, by_qid: dict[str, str], threshold: float) -> dict[str, dict]:
    """Decode a laya/kev `answers` block into the caller's verdict shape.

    Honours the engines' own refusals where they offer them: laya's vega
    engine reports `abstain` and routes to "review" when its conformal set
    holds more than one option, and either means "do not act on this".
    """
    out: dict[str, dict] = {}
    for qid, value in by_qid.items():
        ans = answers.get(qid)
        if not isinstance(ans, dict):
            continue
        if ans.get("abstain") or ans.get("route") == "review":
            continue
        raw = ans.get("noul")
        if raw is None:
            continue
        try:
            verdict = decide(float(raw), threshold)
        except (TypeError, ValueError):
            continue
        if verdict is None:
            continue
        # context stays None: the decision models return probabilities, not
        # quotes. graph.py falls back to a substring window, which is what the
        # LLM backend's own context field degrades to anyway.
        out[value] = {"confirmed": verdict, "context": None}
    return out
