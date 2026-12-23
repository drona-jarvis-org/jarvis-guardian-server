"""
Guardian — the credential/secret gate, as a view over the detection pipeline.

WHAT CHANGED, AND WHY. This gate used to be a second detector: its own regex
bank (app/pipeline/masking_regex.py, ten patterns), its own prompt, its own
LangGraph graphs under app/agents/. That meant "what counts as a credential"
was defined twice, and the two definitions drifted:

  * The shipped taxonomy already classifies 14 entities as `secret` --
    passwords, API keys, AWS/Azure/GCP keys, JWTs, private keys, connection
    strings. The gate could not see any of them. Editing an entity, or adding
    one, changed what /pii found and left the gate exactly as it was.
  * Its entity pass blocked on ANY finding of any type, so a document
    containing nothing but a person's name tripped the CREDENTIAL gate.
  * With no LLM provider -- mode 1, the default -- the LLM verdict was empty
    and that entity pass was the whole gate.

So the gate now runs the one pipeline and selects by entity category
(settings.guardian_categories, default `secret`). Every layer the operator
configured applies: regex, validators, the NER ensemble, the LLM layer if one
is on, and precision control if it is enabled. "Which entities are
credentials" is answered by the entity store, where it is editable and
audited, instead of by a second detector nobody could see.

ON backend_ok. It means "the gate reached a verdict it is willing to stand
behind", and the gateway fails CLOSED when it is false. It used to mean "the
LLM answered", which in mode 1 was never -- that is the failure 2.1.2 and
2.2.0 were about. It is now false only when detection actually failed.
"""
from __future__ import annotations

from app.core.config import settings
from app.core.entity_taxonomy import TAXONOMY_BY_SLUG
from app.core.logging import pipeline_log
from app.pipeline import anonymisation


def _is_credential(entity_type: str) -> bool:
    entry = TAXONOMY_BY_SLUG.get(entity_type)
    return entry is not None and entry.category in settings.guardian_categories


def _findings(content: str) -> tuple[list[dict], bool]:
    """(credential entities, detection_ran). Never raises.

    A detector that throws must not read as "nothing found": that is a clean
    verdict on content nobody looked at. The exception is swallowed so the
    gate stays up, and `detection_ran` goes false so callers can fail closed.
    """
    if not (content or "").strip():
        return [], True
    try:
        from app.services import detection_service
        entities = detection_service.detect_entities(content)
    except Exception as exc:
        pipeline_log.warning("guardian: detection failed (%s) — reporting the "
                             "backend as down rather than the content as clean", exc)
        return [], False
    return [e for e in entities if _is_credential(e["type"])], True


def _reason(findings: list[dict]) -> str:
    """The wire contract is a string starting with SENSITIVE when blocked."""
    if not findings:
        return ""
    names = sorted({(TAXONOMY_BY_SLUG[f["type"]].name
                     if f["type"] in TAXONOMY_BY_SLUG else f["type"])
                    for f in findings})
    return f"SENSITIVE: {', '.join(names)}"[:500]


def scan(content: str) -> dict:
    """{blocked, reason, backend_ok}."""
    findings, ran = _findings(content)
    return {"blocked": bool(findings),
            "reason": _reason(findings) if findings else ("" if ran else "backend_unreachable"),
            "backend_ok": ran}


def extract(content: str, reason: str = "") -> dict:
    """{literals, backend_ok} — the exact substrings to mask.

    `reason` is accepted and ignored. It existed because the old gate had to
    recover the literals by parsing them back out of an LLM's prose
    explanation; the pipeline reports the spans it matched, so there is
    nothing to recover.
    """
    findings, ran = _findings(content)
    seen: dict[str, None] = {}
    for f in findings:
        seen.setdefault(f["value"], None)
    return {"literals": list(seen), "backend_ok": ran}


def mask(content: str, reason: str = "") -> dict:
    """{masked, backend_ok} — content with credential VALUES replaced.

    Uses the configured anonymisation strategy, so a bank-backed install gets
    a realistic replacement here too and the masked text stays readable.
    Substitution is a deterministic string replace, never a rewrite.
    """
    findings, ran = _findings(content)
    if not findings:
        return {"masked": content, "backend_ok": ran}
    if settings.anonymisation_strategy == "tag":
        mapping = anonymisation.tag_anonymise(findings, {})
    else:
        # 'llm' is deliberately not offered here. The gate runs on content
        # already judged to hold credentials; sending it to a provider to
        # invent replacements would send the secret off the host to mask it.
        mapping = anonymisation.bank_anonymise(content, findings, {})
    return {"masked": anonymisation.apply_mapping(content, mapping), "backend_ok": ran}
