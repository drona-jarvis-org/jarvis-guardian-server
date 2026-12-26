"""Does the ensemble agree, or did one member guess?

`run_ensemble` concatenates every adapter's hits and `ner_layer.merge`
clusters them, so until this module existed a single model firing once was
enough to report a finding. That is what a recall instrument does, and it is
why an ensemble-only finding could be a GitLab token labelled as a card
service code: one contextual model, asked zero-shot for 58 label names at
threshold 0.50, will attach *something* to any plausible span.

So an ensemble-only finding must now earn its place, by one of three rules:

    rule 1   one model  >= 0.90   and the precision layer agrees
    rule 2   two models >= 0.80   and the precision layer agrees
    rule 3   three models >= 0.80 -- and the precision layer is not consulted

and in every case the entity's own measured F1 must be above the floor.

Rule 3 is the interesting one: three independent models agreeing is treated
as stronger evidence than the adjudicator's opinion, so it survives a kev
"no". Rules 1 and 2 are the opposite -- too little agreement to stand alone,
so they need the adjudicator to say yes. A finding that satisfies none of
the three is dropped, not merely downgraded.

SCOPE. This judges ensemble-only findings. A value the regex layer matched
and a validator checksummed is not a model's guess, and no NER F1 describes
it -- those pass through untouched. See `applies_to`.

THE F1 FLOOR is per entity, from config/ner_entity_f1.json, which is
generated from the training runs of the checkpoints in service. Two honest
caveats, both of which belong in the operator's view and not buried here:

  * Those numbers were measured WITHOUT this voting. An entity scores badly
    largely because its models over-fire on it -- which is the very thing
    voting fixes. Gating on the pre-voting number therefore excludes some
    entities that voting would have rescued. person_name (0.069) is the
    clearest case.
  * An entity nobody benchmarked has no number at all, and `unmeasured_keeps`
    decides what happens to it. It defaults to false: no measurement, no
    finding. That is the strict reading, and it silently disables any entity
    whose score simply has not been published yet, so the count of such
    entities is logged at load rather than left to be discovered.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.core.config import settings

log = logging.getLogger("jarvis.pipeline")

_TABLE = Path(__file__).resolve().parents[2] / "config" / "ner_entity_f1.json"


@dataclass(frozen=True)
class Decision:
    keep: bool
    rule: str      # "rule1" | "rule2" | "rule3" | "f1" | "no-agreement"
    detail: str    # human-readable, goes in the trace


@lru_cache(maxsize=1)
def _f1_table() -> dict[str, float]:
    """{entity_type: f1}. A missing file is not fatal: it means no entity has
    a score, which `unmeasured_keeps` already has an answer for."""
    try:
        raw = json.loads(_TABLE.read_text())
    except FileNotFoundError:
        log.warning("ensemble vote: no F1 table at %s -- every entity counts "
                    "as unmeasured", _TABLE)
        return {}
    except (ValueError, OSError) as exc:
        log.warning("ensemble vote: F1 table at %s unreadable (%s) -- every "
                    "entity counts as unmeasured", _TABLE, exc)
        return {}
    return {k: float(v["f1"]) for k, v in raw.get("entities", {}).items()
            if isinstance(v, dict) and "f1" in v}


def entity_f1(entity_type: str) -> float | None:
    return _f1_table().get(entity_type)


def applies_to(layers: set[str]) -> bool:
    """True for a finding whose only evidence is the NER ensemble.

    A regex match with a checksum behind it, or an LLM read, is evidence of a
    different kind that these rules do not describe and must not discard.
    """
    from app.pipeline import voting
    return layers == {voting.NER}


def decide(entity_type: str, votes: dict[str, float],
           precision_confirmed: bool | None) -> Decision:
    """Apply the three rules.

    `precision_confirmed` is True (adjudicator said yes), False (said no) or
    None (undecided, failed, or never asked). Only True counts as agreement:
    an adjudicator that could not answer has not agreed.
    """
    cfg = settings.ensemble_vote
    floor = cfg.f1_floor

    f1 = entity_f1(entity_type)
    if f1 is None:
        if not cfg.unmeasured_keeps:
            return Decision(False, "f1",
                            f"{entity_type} has no measured F1")
    elif f1 <= floor:
        return Decision(False, "f1",
                        f"{entity_type} F1 {f1:.3f} <= {floor}")

    strong = sum(1 for s in votes.values() if s >= cfg.high_confidence)
    agree = sum(1 for s in votes.values() if s >= cfg.vote_confidence)
    f1_txt = "unmeasured" if f1 is None else f"F1 {f1:.3f}"

    # Rule 3 first: it is the only rule that can carry a finding on its own,
    # so a finding that satisfies it should be reported as rule 3 even when
    # the adjudicator happened to agree as well.
    if agree >= cfg.consensus_votes:
        return Decision(True, "rule3",
                        f"{agree} models >= {cfg.vote_confidence} ({f1_txt}); "
                        "consensus, precision layer not consulted")
    if precision_confirmed is True:
        if agree >= cfg.majority_votes:
            return Decision(True, "rule2",
                            f"{agree} models >= {cfg.vote_confidence} "
                            f"+ precision yes ({f1_txt})")
        if strong >= 1:
            return Decision(True, "rule1",
                            f"1 model >= {cfg.high_confidence} "
                            f"+ precision yes ({f1_txt})")

    best = max(votes.values(), default=0.0)
    said = {True: "yes", False: "no", None: "undecided"}[precision_confirmed]
    return Decision(False, "no-agreement",
                    f"{len(votes)} model(s), best {best:.2f}, "
                    f"{agree} >= {cfg.vote_confidence}, precision {said}")
