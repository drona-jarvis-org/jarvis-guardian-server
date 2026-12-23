"""
Maps every model adapter's own label set onto the canonical entity-type
vocabulary (app.core.entity_taxonomy's CSV-driven TAXONOMY, plus a handful of
auxiliary types defined in app.core.prompts) before entities from different
models can be compared/merged — without this, "PERSON" (gliner) and
"GIVENNAME"+"SURNAME" (piiranha) would never be recognised as the same kind
of thing.
"""
from __future__ import annotations

from app.core.entity_taxonomy import TAXONOMY, TAXONOMY_BY_SLUG
from app.core.logging import pipeline_log as logger
from app.core.prompts import (
    ADDRESS,
    ALL_TYPES,
    BANK_ACCOUNT,
    CVV,
    DATE_OF_BIRTH,
    EMAIL,
    ORGANIZATION,
    PAYMENT_CARD,
    PERSON_NAME,
    PHONE,
    REFERENCE_ID,
    URL,
    USERNAME,
)

__all__ = [
    "PERSON_NAME", "EMAIL", "PHONE", "ADDRESS", "DATE_OF_BIRTH",
    "PAYMENT_CARD", "BANK_ACCOUNT", "USERNAME", "ORGANIZATION",
    "URL", "CVV", "REFERENCE_ID", "ALL_TYPES", "normalize_type",
]

def _alias_key(raw: str) -> str:
    """The lookup form used for BOTH sides of the alias table.

    normalize_type() folds "-" and " " to "_" before looking a label up, so an
    alias stored with spaces could never be found: the taxonomy's own
    "email address" was unreachable because the lookup arrived as
    "email_address", and 11 of the 43 alias keys — every multi-word one —
    were dead for the same reason. The LLM emits exactly those spellings
    ("Email Address", "Date of Birth"), so each one silently became
    reference_id. Normalising both sides identically is the fix.
    """
    return (raw or "").strip().lower().replace("-", "_").replace(" ", "_")


# Every taxonomy entry's own `aliases` tuple, mapped back to its slug — the
# model-output spellings each entry itself anticipates (see
# app/core/entity_taxonomy.py's TaxonomyEntry.aliases) — PLUS its display
# `name`. The prompts tell the model to answer with the slug, but it routinely
# answers with the display name instead ("Email Address" for `email`), and
# that name is already in the taxonomy, so honour it rather than discarding a
# perfectly identified entity.
_TAXONOMY_ALIASES: dict[str, str] = {
    _alias_key(label): e.slug
    for e in TAXONOMY
    for label in (*e.aliases, e.name)
    if _alias_key(label) and _alias_key(label) not in TAXONOMY_BY_SLUG
}

# Label aliases seen across GLiNER label prompts, Piiranha, the deberta
# ai4privacy checkpoint, and Presidio's built-in (non-taxonomy-driven)
# recognizers — normalised onto the canonical types above. Anything not
# listed here (and not already a canonical slug) falls back to REFERENCE_ID
# rather than being dropped, so an unexpected label still survives the
# pipeline as a generic sensitive span.
_ALIASES: dict[str, str] = {
    **_TAXONOMY_ALIASES,
    # organization / misc — not part of the CSV taxonomy; see
    # app.core.prompts's docstring on why these stay as auxiliary types.
    # "person" is Presidio's spaCy label and the single most common one this
    # pipeline sees. It had no alias, and person_name's own aliases are just
    # ("name",), so EVERY name found by the NER layer was reported as
    # reference_id: masked and anonymised, but under a type the taxonomy does
    # not define — so it matched no definition, no compliance mapping, and no
    # surrogate bank, and the entity editor had nothing to show for it.
    "person": PERSON_NAME,
    "organization": ORGANIZATION, "org": ORGANIZATION, "company": ORGANIZATION,
    "username": USERNAME, "useragent": USERNAME,
    "url": URL,
    "location": ADDRESS,
    # GLINER_PII_LABELS legacy phrasing (app.core.prompts) that doesn't
    # normalise onto a taxonomy slug by simple space->underscore substitution.
    "pan_card_number": "pan",

    # Presidio built-ins not already covered by a taxonomy alias (see
    # app.core.prompts.PRESIDIO_ENTITIES for which built-ins are even
    # consulted) — mapped onto the closest canonical type.
    "credit_card": PAYMENT_CARD,
    "us_bank_number": BANK_ACCOUNT,
    "us_driver_license": "driving_licence_number",
    "us_itin": "tax_id", "us_passport": "passport_number", "us_ssn": "ssn",
    "sg_nric_fin": "ssn",
    "au_tfn": "tax_id",
    "au_abn": ORGANIZATION, "au_acn": ORGANIZATION,
    # UK_NHS and AU_MEDICARE used to be left unmapped, on the reasoning that
    # the taxonomy had no health-insurance entity to carry them. It does —
    # `health_insurance_member_id`, category phi — so they land there rather
    # than on the generic fallback. An alias pointing at a slug the taxonomy
    # does NOT define would still be worse than none: the type string would
    # reach the anonymisation tag and the pii_mappings row while matching no
    # definition, no prompt line and no recognizer. That is why this mapping
    # is checked by test_every_alias_points_at_a_real_slug.
    "uk_nhs": "health_insurance_member_id",
    "au_medicare": "health_insurance_member_id",

    "es_nif": "tax_id", "it_fiscal_code": "tax_id",
    "it_driver_license": "driving_licence_number", "it_vat_code": "tax_id",
    "it_passport": "passport_number", "it_identity_card": "ssn",
    "pl_pesel": "ssn", "fi_personal_identity_code": "ssn",
}


# The alias table above is written for the FULL set of types this pipeline has
# ever known; the CSV decides which of them actually exist. Trimming the CSV
# therefore strands aliases — remove `tax_id` and the five built-in labels that
# mapped onto it (us_itin, es_nif, it_fiscal_code, it_vat_code, au_tfn) point at
# nothing.
#
# Those are dropped here rather than kept or raised on. Keeping one would let a
# type with no definition, no prompt line and no recognizer reach the
# anonymisation tag and the stored pii_mappings row — the thing worth
# preventing. Raising was the first attempt and was wrong: the CSV is the
# source of truth and must be editable down to whatever set you actually want
# detected, without the service refusing to start because a static table
# mentions something you removed.
#
# A dropped alias means that label now falls through to REFERENCE_ID, so the
# value is still reported, masked and anonymised — as a generic sensitive span
# rather than a specific type nothing defines.
_VALID_TYPES = set(ALL_TYPES)
_DROPPED = {k: v for k, v in _ALIASES.items() if v not in _VALID_TYPES}
if _DROPPED:
    for key in _DROPPED:
        del _ALIASES[key]
    logger.info(
        "entity_types: dropped %d alias(es) whose type is not in the taxonomy CSV "
        "(%s); those labels now normalise to %s. Add the entity back to "
        "config/entity_taxonomy.csv if you want them typed specifically.",
        len(_DROPPED),
        ", ".join(f"{k}->{v}" for k, v in sorted(_DROPPED.items())),
        REFERENCE_ID,
    )


def normalize_type(raw: str) -> str:
    key = (raw or "").strip().lower()
    # Our own recognizers (Presidio custom recognizers built off the
    # taxonomy, and the LLM layers, which are instructed to answer with
    # taxonomy slugs directly) already speak canonical — no alias round-trip
    # needed, and skipping it means a slug is never accidentally shadowed by
    # a same-named alias entry.
    if key in TAXONOMY_BY_SLUG:
        return key
    # BIO-tagged token-classification labels come through as "B-EMAIL"/"I-EMAIL".
    if len(key) > 2 and key[1] == "-" and key[0] in ("b", "i"):
        key = key[2:]
    key = key.replace("-", "_").replace(" ", "_")
    if key in TAXONOMY_BY_SLUG:
        return key
    return _ALIASES.get(key, REFERENCE_ID)
