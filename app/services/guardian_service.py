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


# What a masked credential is written with. The same set regex_bank already
# recognises when it sees an identifier that someone else masked, so masked
# output of ours reads as masked to our own detectors on the way back in.
_MASK_GLYPH = "*"
# A private key is thousands of characters; a faithful length would be a wall
# of asterisks that destroys the shape of the file it sits in.
_MASK_MAX = 24


def _masked_literal(value: str) -> str:
    """A credential written so it reads as REMOVED, not as another secret."""
    return _MASK_GLYPH * min(len(value), _MASK_MAX) if value else value


def mask(content: str, reason: str = "") -> dict:
    """{masked, backend_ok} — content with credential VALUES struck out.

    Masking is not anonymisation, and this used to do anonymisation. It ran
    credentials through the surrogate bank, so an AWS secret came back as a
    different string of exactly the same shape -- realistic, readable, and
    indistinguishable from the real thing. Three problems with that, in
    rising order:

      - Nobody reading the output can tell it was masked at all.
      - A model handed `AWS_ACCESS_KEY_ID=AKIA4W0VNTKBJB6406AG` has no way
        to know that key is fiction, and will reason about it, quote it back
        and write it into files as though it were live.
      - A realistic stand-in for a secret is the one case where the stand-in
        is worth as much as the thing: it unlocks nothing, so every property
        that makes a surrogate useful for a NAME is useless here.

    That is why the credential gate is a separate thing from anonymisation.
    The keys, the structure and everything around the value survive -- only
    the secret goes, and it goes visibly.

    Substitution is a deterministic string replace, never a rewrite.
    """
    findings, ran = _findings(content)
    if not findings:
        return {"masked": content, "backend_ok": ran}
    if settings.anonymisation_strategy == "tag":
        # Tags are already unmistakable, and some callers parse them.
        mapping = anonymisation.tag_anonymise(findings, {})
    else:
        mapping = {f["value"]: _masked_literal(f["value"])
                   for f in findings if f.get("value")}
    return {"masked": anonymisation.apply_mapping(content, mapping), "backend_ok": ran}
