"""
Layer agreement -> confidence, driven by config.yml's `confidence_rules`.

The three detection layers (regex, NER ensemble, LLM) run independently over
the same chunk, so a candidate carries the SET of layers that found it.
Confidence comes from that agreement, not from any single layer's
self-reported score — a model's own confidence says how sure it is;
agreement says whether to believe it.

Default rules (config.yml -> confidence_rules), unambiguous by construction —
each combination of layers maps to exactly one bucket, and no rule is implied
twice by two different phrasings:

    high    {regex, ner, llm}     all three agree
    high    {llm, regex}          LLM + one pattern layer
    high    {llm, ner}            LLM + one pattern layer
    medium  {regex, ner}          both pattern layers, no independent LLM read
    medium  {regex}               single layer
    medium  {ner}                 single layer
    medium  {llm}                 single layer

There is deliberately no LOW rule: a single layer finding something is still
worth surfacing pre-precision-control. LOW is reached only by precision
control downgrading a MEDIUM candidate, and LOW is what finalize() drops — so
the LLM's yes/no verdict is what actually removes a false positive, not an
arbitrary score threshold picked in advance.

Deliberate consequence of `{regex, ner}` landing at medium, not high: both are
pattern/statistical matchers that fail in correlated ways rather than
independently — observed directly on a real document, where the NER ensemble
labelled an IFSC code `national_id` while a regex pattern matched the same
span as a bank-account shape. Two matchers "agreeing" on a span that is
neither is not two independent signals; requiring the LLM's read before
reaching high is what a real second opinion means here.
"""
from __future__ import annotations

from app.pipeline.precision_engine import HIGH, MEDIUM

REGEX, NER, LLM = "regex", "ner", "llm"
ALL_LAYERS = (REGEX, NER, LLM)

# Populated from config.yml by load_rules(); falls back to the defaults in the
# module docstring above if config.yml omits confidence_rules entirely or a
# combination isn't listed under either bucket.
_DEFAULT_RULES: dict[str, frozenset[str]] = {
    HIGH: [frozenset({REGEX, NER, LLM}), frozenset({LLM, REGEX}), frozenset({LLM, NER})],
    MEDIUM: [frozenset({REGEX, NER}), frozenset({REGEX}), frozenset({NER}), frozenset({LLM})],
}
_rules: dict[str, list[frozenset[str]]] = {k: list(v) for k, v in _DEFAULT_RULES.items()}


def load_rules(raw: dict | None) -> None:
    """Replace the active rule table from config.yml's `confidence_rules`
    section — a mapping of bucket name to a list of layer-combinations, each
    combination itself a list of layer names ("regex"/"ner"/"llm").

    Silently falls back to the module defaults for a missing or malformed
    config so a typo in config.yml degrades to a known-good rule set rather
    than crashing startup or silently classifying everything as medium.
    """
    global _rules
    if not raw:
        _rules = {k: list(v) for k, v in _DEFAULT_RULES.items()}
        return
    parsed: dict[str, list[frozenset[str]]] = {HIGH: [], MEDIUM: []}
    for bucket in (HIGH, MEDIUM):
        for combo in raw.get(bucket, []) or []:
            layers = frozenset(name for name in combo if name in ALL_LAYERS)
            if layers:
                parsed[bucket].append(layers)
    if parsed[HIGH] or parsed[MEDIUM]:
        _rules = parsed
    else:
        _rules = {k: list(v) for k, v in _DEFAULT_RULES.items()}


def confidence_for(layers: set[str]) -> str:
    """Bucket from the set of layers that found a candidate. A layer-set that
    matches no configured rule (e.g. an empty set) is MEDIUM, never HIGH —
    unrecognised is not evidence of agreement."""
    key = frozenset(layers)
    if key in _rules.get(HIGH, ()):
        return HIGH
    return MEDIUM


def describe(layers: set[str]) -> str:
    return "+".join(name for name in ALL_LAYERS if name in layers) or "none"


def needs_precision_check(layers: set[str]) -> bool:
    """Precision control targets candidates the LLM has NOT already endorsed.

    An LLM-backed candidate has, by definition, already had a language model
    read it in context; asking the same model again just re-confirms its own
    answer at the cost of another round trip. Candidates found only by regex
    and/or the NER ensemble are the ones whose type assignment is unverified
    — those are what the shape-cluster evidence exists to adjudicate.
    """
    return LLM not in layers
