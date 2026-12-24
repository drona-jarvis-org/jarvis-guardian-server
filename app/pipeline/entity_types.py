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
# Before dropping anything, try the other spellings of the SAME entity.
#
# The table above names its targets in the 133-entity set's vocabulary
# (`name`, `address`, `payment_card`). The shipped default is the 89-entity
# trained list, which calls the same things `person_name`, `postal_address`,
# `payment_card_number` — so without this, Presidio's PERSON, LOCATION and
# CREDIT_CARD findings fell through to the generic `reference_id`. The value
# was still reported and still masked; it just stopped being typed, which is
# a quiet loss of exactly the specificity this table exists to provide.
#
# Same lesson as _resolve_aadhaar_slug(): an entity is a concept, and the
# taxonomy decides its spelling.
#
# Only COUNTRY-NEUTRAL concepts belong here. A Polish PESEL or an Italian
# passport has no equivalent in a taxonomy that defines only Indian and US
# identifiers, and typing one as `us_ssn` or `us_passport_number` would be
# worse than not typing it: that type string reaches the anonymisation tag
# and the stored pii_mappings row, asserting a nationality nobody detected.
# Those keep falling through to REFERENCE_ID, which says "sensitive, type
# unknown" and is true.
_EQUIVALENT_SLUGS: dict[str, tuple[str, ...]] = {
    "name": ("person_name",),
    "address": ("postal_address",),
    "email": ("email_address",),
    "payment_card": ("payment_card_number",),
    "bank_account": ("bank_account_number",),
    "health_insurance_member_id": ("health_plan_member_id",),
    "ipv4_address": ("ip_address",),
}

# Per-ALIAS preferences, consulted before the per-target table above.
#
# Two reasons to need them. Same-country identifiers: a US passport label
# and the `us_passport_number` slug name the same document, which the
# generic table cannot know. And labels whose generic target is too broad:
# Presidio's LOCATION is a PLACE -- a city, a district, a state -- not a
# mailing address, so where the taxonomy has an entity for exactly that it
# is a better answer than `postal_address`, which claims a street and a
# postcode that were never detected.
_ALIAS_PREFERENCES: dict[str, tuple[str, ...]] = {
    "us_passport": ("us_passport_number",),
    "us_driver_license": ("us_drivers_license",),
    "pan_card_number": ("in_pan",),
    "location": ("geo_subdivision",),
}

# The literal table above, kept pristine: resolution is re-run from it
# whenever the taxonomy is reloaded, so a swap or an edit cannot leave the
# aliases resolved against the entity set that happened to be loaded at
# import time.
_ALIASES_SOURCE = dict(_ALIASES)

_VALID_TYPES: set[str] = set()
_STRANDED: dict[str, str] = {}
_DROPPED: dict[str, str] = {}


def rebuild_aliases() -> int:
    """Re-resolve the alias table against the taxonomy now loaded.

    Returns the number of usable aliases. Called by reload_taxonomy() for the
    same reason the regex bank is rebuilt there: this table is DERIVED from
    the taxonomy, and a stale derivation types a finding as an entity that no
    longer exists, or fails to type one that now does.
    """
    global _VALID_TYPES, _STRANDED, _DROPPED
    # From the live table, not prompts.ALL_TYPES: that constant is itself
    # computed at import, so reading it here would just move the staleness.
    from app.core.entity_taxonomy import TAXONOMY_BY_SLUG as _LIVE
    from app.core.prompts import _AUXILIARY_TYPES

    _ALIASES.clear()
    _ALIASES.update(_ALIASES_SOURCE)
    # The auxiliary types (username, organization, url, reference_id) are not
    # taxonomy rows, but they are always valid answers and so always valid
    # alias targets.
    _VALID_TYPES = set(_LIVE) | set(_AUXILIARY_TYPES)
    _resolve_equivalents()
    _STRANDED = {k: v for k, v in _ALIASES.items() if v not in _VALID_TYPES}
    for key in _STRANDED:
        del _ALIASES[key]
    _DROPPED = {k: v for k, v in _STRANDED.items() if k not in _VALID_TYPES}
    return len(_ALIASES)


def _resolve_equivalents() -> None:
    for _key, _target in list(_ALIASES.items()):
        if _target in _VALID_TYPES:
            continue
        for _alt in (_ALIAS_PREFERENCES.get(_key, ())
                     + _EQUIVALENT_SLUGS.get(_target, ())):
            if _alt in _VALID_TYPES:
                _ALIASES[_key] = _alt
                break

# A label the taxonomy spells as a slug of its own needs no alias, but a
# label whose 133-set spelling WAS the slug does: `NAME` resolved directly
# while `name` was an entity, and resolved to nothing once it was not.
    for _concept, _alts in _EQUIVALENT_SLUGS.items():
        if _concept in _ALIASES or _concept in _VALID_TYPES:
            continue
        for _alt in _alts:
            if _alt in _VALID_TYPES:
                _ALIASES[_concept] = _alt
                break

rebuild_aliases()

if _DROPPED:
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
