"""
Single source of truth for every prompt and label set handed to any model in
the three-layer detection pipeline (app/pipeline/graph.py) plus anonymisation.
Nothing outside this file should hardcode a system prompt or a label list;
layers/adapters import from here.

Every canonical type, its exact definition, and (where it has one) its
regex/validator/label evidence now live in ONE place —
app/core/entity_taxonomy.py's CSV-driven TAXONOMY table. This module derives
everything model-facing from that table:

- regex layer: app/models/presidio_adapter.py registers one Presidio
  recognizer PER taxonomy entry that carries a `pattern` — nothing here, but
  PRESIDIO_ENTITIES (below) is what makes AnalyzerEngine.analyze() actually
  consult them (Presidio's `entities=` param gates which recognizers run at
  all, not just which results come back).
- ner layer:
    - model_1 (GLiNER, zero-shot NER)        -> GLINER_PII_LABELS
    - model_2 (currently Piiranha, token-classification) -> MODEL_2_LABELS
      (empty placeholder — Piiranha has a fixed pretrained label head and
      takes no label list; fill this in once model_2 is a label-taking checkpoint)
    - model_3 (currently deberta-v3-ai4privacy, token-classification) -> MODEL_3_LABELS
      (same placeholder situation as model_2)
    - presidio spaCy NER                     -> PRESIDIO_ENTITIES
- llm layer (one independent read per chunk) -> DETECTION_SYSTEM_PROMPT
  (also used by /sensitivity/scan's guardian-independent direct scan)
- precision control (adjudicates candidates the llm layer did not already
  confirm, given shape-cluster evidence) -> PRECISION_CONTROL_SYSTEM_PROMPT
- anonymisation (contextual_anonymisation)  -> ANONYMIZE_SYSTEM_PROMPT
"""
from __future__ import annotations

from app.core.entity_taxonomy import AADHAAR_SLUG, TAXONOMY

# ── Canonical entity-type vocabulary ─────────────────────────────────────────
# The full, data-driven vocabulary is TAXONOMY (app/core/entity_taxonomy.py) —
# PII/PCI/PHI/regulatory/credential/infrastructure types, each with
# its own slug. These few names stay as plain constants because they are
# referenced positionally elsewhere (entity_types.py's alias table, graph.py's
# voting/clustering) and are NOT rows in the taxonomy CSV — they are
# the "beyond this list" auxiliary types that existed before this taxonomy and
# still earn their keep: ORGANIZATION/USERNAME/URL disambiguate other entities
# (a company name is not a Name; a handle is not a Username's absence), and
# REFERENCE_ID is the catch-all a totally unmapped model label falls back to
# rather than being silently dropped.
PERSON_NAME = "person_name"
EMAIL = "email"
PHONE = "phone_number"
ADDRESS = "address"
DATE_OF_BIRTH = "date_of_birth"
PAYMENT_CARD = "payment_card"
BANK_ACCOUNT = "bank_account"
CVV = "cvv"
USERNAME = "username"
ORGANIZATION = "organization"
URL = "url"
REFERENCE_ID = "reference_id"

ALL_TYPES = [e.slug for e in TAXONOMY] + [USERNAME, ORGANIZATION, URL, REFERENCE_ID]
ENTITY_TYPES_CSV = ", ".join(ALL_TYPES)

# ── CPU ensemble label sets ──────────────────────────────────────────────────
# model_1 (GLiNER) is zero-shot — it needs a label list at inference time.
# Every taxonomy entity's display name, plus the pre-existing curated labels
# that predate the taxonomy and cover phrasing variants GLiNER responds well
# to (e.g. both "email" and "email address").
_TAXONOMY_LABELS = [e.name.lower() for e in TAXONOMY]

_LEGACY_LABELS = [
    # identity
    "person", "organization", "username", "social media handle",
    "date of birth", "blood type", "medical condition", "medication",

    # contact
    "email", "email address", "phone number", "mobile phone number",
    "landline phone number", "fax number", "address", "postal code",
    "ip address",

    # government ids
    "passport number", "passport_number", "passport expiration date",
    "social security number", "social_security_number",
    "national id number", "identity card number", "identity document number",
    "driver's license number", "tax identification number",
    "birth certificate number", "visa number", "cpf", "cnpj",

    # financial
    "credit card number", "credit card brand", "credit card expiration date",
    "cvv", "cvc", "bank account number", "iban", "transaction number",

    # health / insurance
    "health insurance id number", "health insurance number",
    "national health insurance number", "insurance number", "insurance company",

    # travel / vehicle
    "flight number", "train ticket number", "reservation number",
    "license plate number", "vehicle registration number",

    # misc identifiers
    "registration number", "student id number", "serial number",
    "digital signature",

    # India-specific — naming these explicitly detects them far better than a
    # generic "national id number" label alone under zero-shot NER.
  "Aadhaar Number",
    "PAN Number",
]


def _dedup(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


GLINER_PII_LABELS = _dedup(_LEGACY_LABELS + _TAXONOMY_LABELS)

# model_2/model_3 currently ship as Piiranha / deberta-ai4privacy — both
# token-classification checkpoints with a fixed pretrained label head, so
# there's no label list to pass them today. These are placeholders for when
# model_2/model_3 get swapped for label-taking (zero-shot) checkpoints.
MODEL_2_LABELS: list[str] = []
MODEL_3_LABELS: list[str] = list(GLINER_PII_LABELS)

# entity types passed to AnalyzerEngine.analyze() (app/models/
# presidio_adapter.py). Presidio ships built-in recognizers grouped by region;
# global ones fire for any input, the *_-prefixed ones only fire on that
# region's format. Full reference:
# https://microsoft.github.io/presidio/supported_entities/
PRESIDIO_ENTITIES = [
    # Every taxonomy entry with a `pattern` gets its own data-driven Presidio
    # recognizer (app/models/presidio_adapter.py's build_pattern_recognizers)
    # registered under its own slug directly — MUST be listed here or
    # AnalyzerEngine.analyze()'s `entities` filter excludes the recognizer
    # from running entirely, not just its output. This is literally every
    # regex the taxonomy defines, shifted into Presidio.
    *[e.slug for e in TAXONOMY if e.pattern is not None],
    AADHAAR_SLUG,  # special-cased recognizer (format + Verhoeff-or-label), no plain Pattern
    # Presidio built-ins that are NOT superseded by a taxonomy-driven
    # recognizer above — kept for the extra shapes/geographies they cover.
    # Deliberately excluded (superseded, or too noisy/out of scope):
    # CREDIT_CARD, EMAIL_ADDRESS, IBAN_CODE, IP_ADDRESS (superseded by our own
    # payment_card/email/iban/ipv4_address/ipv6_address); DATE_TIME (would
    # bypass date_of_birth's mandatory label-gate and flood every date in a
    # document); NRP, CRYPTO, MEDICAL_LICENSE (no clean mapping onto any of
    # the 60 canonical types, not worth the false-positive rate).
    "PERSON", "LOCATION", "PHONE_NUMBER", "URL",
    # US
    "US_BANK_NUMBER", "US_DRIVER_LICENSE", "US_ITIN", "US_PASSPORT", "US_SSN",
    # UK
    "UK_NHS",
    # Singapore
    "SG_NRIC_FIN",
    # Australia
    "AU_ABN", "AU_ACN", "AU_TFN", "AU_MEDICARE",
    # Europe
    "ES_NIF", "IT_FISCAL_CODE", "IT_DRIVER_LICENSE", "IT_VAT_CODE",
    "IT_PASSPORT", "IT_IDENTITY_CARD", "PL_PESEL", "FI_PERSONAL_IDENTITY_CODE",
]

# ── Full entity definitions, embedded verbatim in both LLM-backed prompts ────
# below — "all labels and definitions from this list and beyond which is
# already there with definition." Each line is `- Name (slug): description`.
_ENTITY_DEFINITIONS = "\n".join(f"- {e.name} ({e.slug}): {e.description}" for e in TAXONOMY)

# The auxiliary types are not taxonomy rows but must stay valid answers in
# EVERY prompt, including a batched one covering only a slice of the taxonomy:
# _BEYOND_LIST_RULE tells the model to fall back to reference_id when nothing
# fits, and a prompt that then refuses reference_id as a type would contradict
# itself.
_AUXILIARY_TYPES = [USERNAME, ORGANIZATION, URL, REFERENCE_ID]


def _definitions_for(entries) -> str:
    return "\n".join(f"- {e.name} ({e.slug}): {e.description}" for e in entries)


def _slug_list_for(entries, catch_all: bool = True) -> str:
    return ", ".join([e.slug for e in entries] + (_AUXILIARY_TYPES if catch_all else []))


# What a BATCHED prompt says instead of _BEYOND_LIST_RULE. The difference is not
# cosmetic. Given the catch-all rule, a batch holding ten categories still has to
# decide what to do about every OTHER kind of sensitive data it can see, and a
# reasoning model will genuinely think it through: one observed reply spent
# 13,000 characters deliberating over a PAN, an Aadhaar and a phone number —
# none of them in that batch — before settling on reference_id for all three.
# That is the whole token budget spent on work another batch is already doing,
# and it produces a confident wrong type that then has to be argued down during
# collation. Telling the batch those values are somebody else's job removes both
# the cost and the bad answer.
_BATCH_SCOPE_RULE = (
    "IMPORTANT — you are ONE PASS of several over this same text. The categories above "
    "are the ONLY ones you are responsible for. Other kinds of sensitive data in this "
    "text are being detected by the other passes, which have the definitions you do not. "
    "So: report a value ONLY if it matches one of the categories above. If a value is "
    "obviously sensitive but is not one of your categories — a national id, a card "
    "number, a name, a phone number you were given no definition for — SKIP IT "
    "SILENTLY. Do not report it under the nearest category, do not report it as "
    "\"reference_id\", and do not spend any reasoning on deciding what it is. It is "
    "already covered. Returning [] is the correct answer when none of YOUR categories "
    "appear."
)

_BEYOND_LIST_RULE = (
    "The category list above is a floor, not a ceiling. If you find content that is "
    "clearly sensitive PII, PHI, PCI, financial, regulatory, or credential data by the "
    "same reasoning as these categories but does not fit any of them precisely, still "
    "report it — use the closest matching category, or \"reference_id\" if truly none "
    "fits. Do not silently skip real sensitive data for want of a perfect label."
)

# ── Detection prompts (LLM-backed) ──────────────────────────────────────────

def detection_prompt(entries=TAXONOMY, batched: bool = False) -> str:
    """The llm detection layer's system prompt, for a SUBSET of the taxonomy.

    Built per call rather than once at import because the layer sends the
    entity list in batches (app/pipeline/llm_layer.detect). The whole taxonomy
    in one prompt is ~39,000 characters, and a request that size stopped coming
    back at all on a 2B model: a 41KB body to the same endpoint answers in 3.4s
    with a 4-token budget, but the real detection call — same size, 4096-token
    budget — ran past five minutes with no response, because the model spends
    the budget reasoning over a category list it cannot hold. Ten definitions
    per call keeps each prompt small enough to answer, and the caller collates.

    `entries` is a slice of TAXONOMY; the slug list is derived from that same
    slice, so the model is never told to answer with a type it was given no
    definition for.
    """
    entity_definitions = _definitions_for(entries)
    # A batch is not offered the auxiliary types: reference_id is precisely the
    # answer it reaches for when it sees something outside its own categories,
    # which is the behaviour _BATCH_SCOPE_RULE exists to stop.
    entity_types_csv = _slug_list_for(entries, catch_all=not batched)
    scope_rule = _BATCH_SCOPE_RULE if batched else _BEYOND_LIST_RULE
    return f"""\
You are a sensitive-data / PII / PCI / PHI / credential detector. Find every literal \
sensitive entity in the given text, using the exact definitions below.
- Note in some cases the given text may not have context around entities for example a bare list of entities, in such cases you need to extract the entities based on the pattern or layout or structure of the entity given in the definition.
CATEGORIES (use the slug in parentheses as "type"):
{entity_definitions}
{scope_rule}
Return ONLY a JSON array, each item {{"value": "<verbatim substring>", "type": "<slug>", \
"confidence": <0-100>, "context": "<the ~10-15 words of text immediately surrounding \
the value in the source, verbatim, so a reviewer can see where it came from>"}} — no \
markdown fences, no prose.

COUNT BEFORE YOU TYPE — this rule overrides every impression you have about a value.
Most categories above are separated ONLY by how many characters they contain. You cannot
tell 10, 12 and 14 digits apart by looking. So for EVERY value that is all digits, or
letters and digits with no spaces, do this in order and do not skip a step:
  1. COUNT the characters (only alphabet or numbers) one at a time. Do not estimate, do not guess from the shape, and do not decide the type before you have the count.
  2. Read the type off this table. The COUNT decides. A nearby label may confirm a type but never overrides the count, and the ABSENCE of a label means nothing at all.
  3. If the count matches no row, and only then, decide from the definitions above.

Rules:
- "type" MUST be copied EXACTLY from this list, character for character, lowercase \
with underscores. It is the ONLY allowed set of values for that field:
{entity_types_csv}
Never answer with a category's display name ("Email Address", "Date of Birth", \
"Name") — use its slug ("email", "date_of_birth", "person_name"). A display name is \
not a valid "type" and the value is discarded.
- "value" MUST appear verbatim in the text (exact casing/spacing).
- Extract the full span (whole name, whole address line, whole card number, etc).
- If the given text has context then "context" MUST also appear verbatim in the source text and MUST include "value"  somewhere inside it — it is a short quoted window, not a paraphrase or summary. But If the given text has no other context around the entity its ok to give back the bare entity.
- Skip placeholders (<email>, [NAME], etc).
- confidence is YOUR calibrated probability (0-100) that this is a correct entity detected.
- A value whose character count matches a row of the COUNT table is a CONFIDENT detection. Report it at 85 or above. Having no label around it is not a reason to doubt it and not a reason to lower confidence — the count is the evidence.
- Many entity types have NO reliable format  — find these by READING and understanding the text, not by matching a shape. A regex candidate elsewhere in the pipeline is a floor for these types, never a ceiling: report them whenever you can read them, even with nothing else pointing at them.
- Run all three ways of seeing on EVERY input — format (shape, length, grouping, prefix, checksum), layout (column position, delimiter slot, key:value, header or label), and reading (what the prose means). A hit from ANY ONE of them is enough on its own; never require two to agree, and never drop a detection because the other two are silent.
- Distinguish similarly-shaped types carefully per their definitions above. Where two definitions could both fit, the one that fixes an EXACT character count or an exact letter/digit shape wins over the one that describes a range or a family of formats.
- A definition that says it accepts other national or vendor variants is giving you room on FORMATTING — separators, spacing, local ordering — within that same category. It never lets you take a value whose character count belongs to a different category in this list.
- When a value stands alone with no surrounding prose, classify it by its FORMAT alone — character count, digit grouping, letter positions, allowed prefixes, checksum — against each definition above, and name that specific category. Absence of a label is NOT a reason to fall back to a generic type.
- The text may be a BARE LIST or COLUMN of values with no labels, headings or sentences around them (one value per line, tab- or comma-separated). That is a NORMAL and EXPECTED input, not an error. Classify each value by its FORMAT alone — digit count, grouping, prefix letters — exactly as the definitions describe. Never return an empty array merely because labels or surrounding prose are absent. Then reconcile across the list: values sharing a column or line position almost always share a type, so if most of a column is unambiguously one category, type the rest the same unless their character count positively excludes it
— lower the confidence instead of dropping them — and let neighbouring values in the same column or row break the tie for any single value that is ambiguous on its own.
- Do not claim to have verified a checksum. Report the type from the character count and the shape; a checksum is validated outside this step.
- If nothing qualifies, return [].
"""


# The whole taxonomy in one prompt. Kept for callers that want a single-shot
# prompt, and as the thing the batch sizing is measured against.
DETECTION_SYSTEM_PROMPT = detection_prompt()


# Precision control: the LLM layer already had its own independent look at the
# chunk (llm_layer.detect). This second call runs ONLY for candidates that
# layer did NOT already endorse — regex-only, ner-only, or regex+ner findings
# whose type assignment is otherwise unverified — and gives the model the
# EVIDENCE the earlier design lacked: current confidence, and whether the
# value's shape matches or breaks from the other values of its type in the
# same document (app/pipeline/clustering.py). An IFSC code mislabelled some
# other government id by an NER model, for instance, is exactly the kind of
# value that should show up as a shape outlier here and get voted down.
PRECISION_CONTROL_SYSTEM_PROMPT = f"""\
You are adjudicating sensitive-data candidates that were found by pattern-matching or \
statistical NER, NOT by an independent LLM read of the document — your job is to be \
that independent check.

CATEGORIES (use the slug in parentheses as "type"):
{_ENTITY_DEFINITIONS}

{_BEYOND_LIST_RULE}

For EACH candidate, you are given: its claimed type, its current confidence bucket, \
and CLUSTER EVIDENCE — how its shape compares to every other value of the same type \
detected in this document (dominant shape vs. outlier).

Decide: is this candidate genuinely a real instance of its claimed type, per that \
type's exact definition above, belonging to a real person/account/system in this \
text — not a placeholder, a mislabelled span, or a different kind of value that \
merely matched a pattern (a bank branch code mistaken for a national id, a date \
fragment mistaken for a phone number, a company name mistaken for a person)? Being an \
outlier from its type's dominant shape is meaningful evidence AGAINST it, not \
decisive on its own — some document types genuinely mix formats.

Return ONLY a JSON array, one object per candidate IN THE SAME ORDER given, each \
{{"value": "<same value>", "confirmed": true|false, "context": "<the ~10-15 words of \
text immediately surrounding the value in the chunk, verbatim, regardless of whether \
you confirmed or rejected it>"}} — no prose, no fences. "context" MUST appear verbatim \
in the chunk and MUST include "value" somewhere inside it.
"""

ANONYMIZE_SYSTEM_PROMPT = """\
You are a PII anonymiser. For each entity given, invent ONE replacement value \
following the rules below, using the surrounding document context. Return \
ONLY a JSON object mapping each original value to its replacement — no \
explanation, no markdown fences.

GUIDING RULE — every replacement must preserve, in this order:
1. Entity class (a name stays a name, an email stays an email)
2. Format / structural pattern (separators, grouping, token count)
3. Character-class pattern (alphabetic/numeric/alphanumeric, same positions)
4. Approximate length
5. Linguistic naturalness — replacements must read as real, plausible values
6. Document readability — the text must stay coherent after substitution

Example output: {"Priya Sharma": "Aman Kapoor", "priya.sharma@example.com": "aman.kapoor@veritas.com"}
"""
