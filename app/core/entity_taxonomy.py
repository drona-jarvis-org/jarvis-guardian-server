"""
app/core/entity_taxonomy.py

Single source of truth for the full entity taxonomy — every type the pipeline
detects, its exact definition, and (where the definition itself specifies one)
the regex/validator/label evidence a deterministic recognizer can use.

The table is LOADED FROM config/entity_taxonomy.csv at import time. It used to
be a hardcoded Python list, which meant editing the CSV changed nothing at
runtime: the LLM detection prompt is built from TAXONOMY (app/core/prompts.py),
so a trimmed CSV still produced the full prompt and the same results. The CSV
is now the actual source, and scripts/build_entity_taxonomy.py regenerates it
from an authored definition list plus a term list.

Add a row to the CSV and it automatically (a) becomes a canonical type other
modules can reference, (b) is offered to GLiNER as a zero-shot label, (c) is
described in full to the LLM detection and precision-control prompts, and
(d) if it has regex_patterns, gets a Presidio recognizer registered for it with
no code change (app/models/presidio_adapter.py's `build_pattern_recognizers()`
walks this table).

A row with an EMPTY regex_patterns cell is intentional and supported. Things
like Name, Health Vitals, or Medication and Dosage are read by MEANING, not
shape — a regex would either miss most real instances or false-positive
constantly. Those rely on the ner layer's zero-shot label and, decisively, on
the llm layer's full-text read with the description below verbatim in its
prompt.

CSV columns
-----------
slug             canonical type string used throughout the pipeline (required)
entity_name      display name (required)
description      full definition, verbatim — fed to the LLM prompts (required)
regex_patterns   zero or more regexes, ONE PER LINE, combined here into one
                 alternation. Newline is the only separator: several real
                 patterns contain a top-level literal space — the SSN
                 "\\d{3} \\d{2} \\d{4}" form, the VAT "AT U\\d{8}" form, the
                 "-----BEGIN ... PRIVATE KEY-----" blocks — so splitting on
                 spaces cut them into fragments. See _split_patterns.
context_keywords words that support a match (Presidio context boost)
ner_labels       other model-label spellings that mean this type -> aliases
layers           informational: which layers this entity is expected to come
                 from. Not gating — an entry without regex_patterns simply
                 never reaches the regex layer, which is the same thing.
llm_validated    informational.

Optional columns, honoured if you add them (absent in the current CSV):
validator        "luhn" / "verhoeff" — a checksum NAME, resolved to the real
                 function by app/pipeline/regex_bank.py
label_required   "TRUE" to DROP a match unless a context keyword appears within
                 LABEL_WINDOW chars before it — for shapes ("\\d{9,18}",
                 "\\d{3,4}") where the shape alone is not evidence at all
score            base confidence when accepted (default 0.85)

Multi-value cells (context_keywords, ner_labels, layers) split on commas when
commas are present. context_keywords additionally splits on whitespace, since
context words are matched individually and are a score BOOST only, never a
gate (label_required is what gates, and it defaults off). ner_labels does NOT
split on whitespace: aliases feed label normalisation, so a stray "number"
alias would silently capture every model label containing that word.

This module stays a dependency-free leaf: `validator` is a NAME, not the
function itself, resolved by app/pipeline/regex_bank.py — importing the real
functions here would pull in regex_bank -> entity_types -> prompts -> (this
module), a cycle, since prompts.py builds its label lists and system prompts
FROM this table.
"""
from __future__ import annotations

import csv
import logging
import os
from dataclasses import dataclass
from pathlib import Path

# `regex`, not the stdlib `re`, and the same engine app/pipeline/regex_bank.py
# compiles these patterns with at runtime — validating here with a different
# engine than the one that runs them would be no validation at all.
#
# The reason for the third-party engine is variable-width lookbehind. Several
# patterns open by excluding a LABELLED value: a 12-digit run preceded by
# "A/c No", "RRN", "UTR", "MID" or "Policy" is that thing and not an Aadhaar,
# and the cleanest way to say so is a lookbehind over an alternation of labels
# of differing lengths. `re` rejects that outright ("look-behind requires
# fixed-width pattern"), which would have dropped 9 of the table's patterns.
import regex as re

_log = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
# The seed. Every *.csv here is read and merged, later files winning on a
# duplicate slug, so the set can be split per jurisdiction for reviewable
# diffs and an operator can delete a file they have no use for.
#
# The DEFAULT is the 89-entity trained list: exactly the entities the shipped
# NER checkpoints were taught, for India and the USA, and the only entities
# the published precision and recall numbers cover. Claiming an entity no
# model was trained for is how a DLP tool reports "clean" on data it cannot
# actually see.
#
# `config/entities/` is still here and holds the broader 133-entity set --
# more jurisdictions, and the `secret` category the credential gate blocks
# on, which the trained list does not contain. Select it with
#     JG_TAXONOMY_DIR=config/entities
# See docs/DEPLOYMENT.md.
_DEFAULT_SEED_DIR = _ROOT / "config" / "entities_trained"
_SEED_DIR = Path(os.environ.get("JG_TAXONOMY_DIR", _DEFAULT_SEED_DIR))


@dataclass(frozen=True)
class Pattern:
    """One deterministic-evidence rule for a taxonomy entry.

    regex            the format to match
    validator        None (format alone is evidence), or a validator NAME —
                     "luhn" / "verhoeff" — resolved to the real checksum
                     function by app/pipeline/regex_bank.py; returning False
                     drops the match entirely, True is strong confirming
                     evidence
    label_required   if True, `context_words` must appear within
                     LABEL_WINDOW chars before the match, or it's dropped —
                     for shapes ("\\d{9,18}", "\\d{3,4}") common enough that
                     the shape alone is not evidence at all
    context_words    keywords for label_required (also passed to Presidio's
                     own context-boost mechanism as a secondary signal)
    score            base confidence when accepted
    """
    regex: str
    validator: str | None = None
    label_required: bool = False
    context_words: tuple[str, ...] = ()
    score: float = 0.85


@dataclass(frozen=True)
class TaxonomyEntry:
    slug: str            # canonical type string used throughout the pipeline
    name: str             # display name, exactly as specified
    description: str      # full definition, verbatim — fed to the LLM prompts
    pattern: Pattern | None = None
    aliases: tuple[str, ...] = ()   # other model-label spellings that mean this type
    layers: tuple[str, ...] = ()    # informational, from the CSV
    llm_validated: bool = False     # informational, from the CSV
    # Classification, from the CSV. `category` is not decoration: the
    # credential gate selects the entities it blocks on by it, so "which
    # entities count as a secret" is answerable by editing the entity store
    # rather than by editing a second detector.
    category: str = "pii"
    risk: str = "medium"
    # The realistic fake values this entity is anonymised to, newest-wins from
    # the entity store. Empty means "generate one on demand" -- see
    # app/pipeline/surrogates.py. An operator edits this like any other
    # column, because the right surrogate for a column of employee IDs is a
    # question about their data, not about ours.
    surrogate_bank: tuple[str, ...] = ()


# ── Verhoeff-or-label special case ───────────────────────────────────────────
# Aadhaar cannot be expressed as a single Pattern: it's format AND (checksum OR
# label) rather than format AND validator. Kept as a first-class taxonomy
# constant so entity_types/prompts/GLiNER still treat it like every other
# entry; app/models/presidio_adapter.py special-cases only the *recognizer*
# construction for this one slug, not its presence in the taxonomy.
AADHAAR_SLUG = "aadhaar_number"


def _resolve_aadhaar_slug() -> str:
    """Find whatever this taxonomy calls Aadhaar.

    The recognizer below is keyed by slug, and a taxonomy that spells the
    entity differently -- `in_aadhaar` in the trained 89-entity set -- used to
    raise KeyError while BUILDING the Presidio analyzer, which took the whole
    pattern layer down with it: every score became 0.000 for every entity, not
    just Aadhaar. The slug is data, so it is looked up rather than assumed.

    The Virtual ID is a different entity (16 digits, revocable) and must not
    match here.
    """
    for entry in TAXONOMY:
        text = f"{entry.slug} {entry.name}".lower()
        if "aadhaar" in text and not any(
                w in text for w in ("vid", "virtual")):
            return entry.slug
    return "aadhaar_number"


# ── CSV parsing ──────────────────────────────────────────────────────────────

_TRUE = {"true", "1", "yes", "y"}

# A spreadsheet that saves the DISPLAYED cell rather than its contents writes a
# single-character ellipsis where it cut the text. That silently (a) truncates
# a description, which goes verbatim into the LLM prompt, and (b) can cut a
# regex mid-group, which then does not compile. Both are worth naming exactly,
# because the symptom otherwise is just "detects nothing".
_TRUNCATION_MARKER = "…"


def _split_patterns(cell: str) -> list[str]:
    """Split a regex_patterns cell into individual regexes on NEWLINES.

    A newline is the only separator, and nothing else may be treated as one.
    This used to split on any top-level whitespace, with bracket/paren depth
    tracking so that a space inside [...], (...) or {...} stayed part of the
    regex. That covered the patterns the table held at the time, but not
    patterns with a literal space at depth zero, and there are several:

        \\b(?!000|666|9\\d\\d)\\d{3} (?!00)\\d{2} (?!0000)\\d{4}\\b   space-separated SSN
        -----BEGIN [A-Z ]*PRIVATE KEY-----[\\s\\S]{20,}?...      PEM key block

    Each was silently cut into two or three fragments that matched something
    neither half described. Splitting only on newlines cannot misread a regex,
    because a regex never contains a raw newline — `\\n` is written as an
    escape, and an actual newline inside a quoted CSV cell is what separates
    two patterns.
    """
    return [line.strip() for line in (cell or "").splitlines() if line.strip()]


def _multi(cell: str, split_whitespace: bool) -> tuple[str, ...]:
    """Split a multi-value cell.

    NEWLINES always separate values — the CSV uses one label per line inside a
    quoted cell (e.g. ner_labels for driving_licence_number holds "driving
    licence number\\ndriver license number"). Keeping such a cell whole produced
    one unusable multi-line alias instead of two working ones.

    Commas separate values too (layers uses "ner, llm"). `split_whitespace`
    additionally breaks on spaces, which suits context_keywords — those are
    matched word-by-word as a score boost — but must stay OFF for ner_labels,
    where a stray "number" alias would capture every label containing the word.
    """
    cell = (cell or "").strip()
    if not cell:
        return ()
    parts: list[str] = []
    for line in cell.splitlines():
        line = line.strip()
        if not line:
            continue
        chunks = [c.strip() for c in line.split(",")] if "," in line else [line]
        for c in chunks:
            if not c:
                continue
            parts.extend(c.split()) if split_whitespace else parts.append(c)
    return tuple(dict.fromkeys(p for p in parts if p))   # de-duped, order kept


def _truncation_hint(cell: str) -> str:
    return (f"\n  The cell ends in '{_TRUNCATION_MARKER}', so it was saved truncated — "
            "a spreadsheet wrote the displayed text, not the full value. Re-export "
            "the CSV from the source data rather than from a view."
            ) if cell.rstrip().endswith(_TRUNCATION_MARKER) else ""


def _build_pattern(row: dict, slug: str, origin: str, lineno: int) -> Pattern | None:
    """One Pattern from a row, or None when the row carries no regex.

    Multiple alternatives are joined with `|`, matching how the hand-written
    table expressed them (see the old ssn entry: three alternatives in one
    regex string). Each is wrapped in a non-capturing group so alternation
    binds correctly — a bare `a|b` concatenated with a neighbour would
    otherwise re-associate and match something neither alternative describes.
    """
    cell = (row.get("regex_patterns") or "").strip()
    parts = _split_patterns(cell)
    if not parts:
        return None
    regex = parts[0] if len(parts) == 1 else "|".join(f"(?:{p})" for p in parts)

    # Compile now, not at recognizer-construction time. A rule that does not
    # compile means this entity is never matched by the regex layer — silent,
    # and indistinguishable from "the content was clean".
    try:
        re.compile(regex)
    except re.error as exc:
        raise RuntimeError(
            f"{origin}:{lineno}: entity '{slug}' has an invalid regex_patterns "
            f"cell — {exc}.{_truncation_hint(cell)}\n"
            f"  combined regex: {regex[:200]}{'...' if len(regex) > 200 else ''}"
        ) from exc

    validator = (row.get("validator") or "").strip() or None
    try:
        score = float((row.get("score") or "").strip() or 0.85)
    except ValueError:
        score = 0.85

    return Pattern(
        regex=regex,
        validator=validator,
        label_required=(row.get("label_required") or "").strip().lower() in _TRUE,
        context_words=_multi(row.get("context_keywords", ""), split_whitespace=True),
        score=score,
    )


def _seed_rows() -> list[tuple[str, int, dict]]:
    """(origin, lineno, row) for every row in every seed CSV."""
    if not _SEED_DIR.is_dir():
        raise RuntimeError(
            f"entity seed directory not found: {_SEED_DIR}\n"
            "Every detection layer and both LLM prompts are built from it. Restore "
            "the directory, or point JG_TAXONOMY_DIR at it."
        )
    out: list[tuple[str, int, dict]] = []
    for path in sorted(_SEED_DIR.glob("*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for lineno, row in enumerate(csv.DictReader(fh), start=2):
                out.append((str(path), lineno, row))
    if not out:
        raise RuntimeError(f"no entity rows in any CSV under {_SEED_DIR}")
    return out


def _db_rows() -> list[tuple[str, int, dict]] | None:
    """Rows from the entity store, or None to fall back to the seed.

    None, not an exception: a definitions database that is down must not stop
    the scanner, because the alternative is a scanner that refuses to scan.
    It falls back to the definitions it shipped with and says so in the log.
    """
    try:
        from app.db.session import db_enabled, fetch_entities
    except Exception:          # sqlalchemy not installed — a valid install
        return None
    if not db_enabled():
        return None
    rows = fetch_entities()
    if not rows:
        return None
    # Normalise to the shape the CSV reader produces -- every cell a string.
    # Postgres hands back a REAL as a float and a BOOLEAN as a bool, and the
    # row parsing below calls .strip() on cells; one input contract for _load
    # is worth more than two readers that each have to know the other's types.
    def _cell(v: object) -> str:
        if v is None:
            return ""
        if isinstance(v, bool):
            return "true" if v else "false"
        return str(v)

    return [("entity store", i, {k: _cell(v) for k, v in r.items()})
            for i, r in enumerate(rows, start=1)]


def _load(rows: list[tuple[str, int, dict]]) -> list[TaxonomyEntry]:
    """Build TaxonomyEntry objects from (origin, lineno, row) triples.

    Fails LOUDLY. This table is what every detection layer and both LLM prompts
    are built from, so a missing or empty source must not degrade quietly into
    "zero entities configured" — that looks exactly like "content is clean" at
    every layer above, which is the worst possible failure for a detector.
    """
    entries: list[TaxonomyEntry] = []
    seen: set[str] = set()
    if True:
        for path, lineno, row in rows:
            slug = (row.get("slug") or "").strip()
            if not slug or slug.startswith("#"):
                continue
            name = (row.get("entity_name") or "").strip()
            description = (row.get("description") or "").strip()
            if not name or not description:
                raise RuntimeError(
                    f"{path}:{lineno}: entity '{slug}' is missing "
                    f"{'entity_name' if not name else 'description'}. The description is "
                    "fed verbatim to the LLM prompts; an entity without one is undetectable "
                    "by the llm layer."
                )
            if slug in seen:
                raise RuntimeError(f"{path}:{lineno}: duplicate slug '{slug}'")
            seen.add(slug)

            entries.append(TaxonomyEntry(
                slug=slug,
                name=name,
                description=description,
                pattern=_build_pattern(row, slug, path, lineno),
                aliases=_multi(row.get("ner_labels", ""), split_whitespace=False),
                layers=_multi(row.get("layers", ""), split_whitespace=False),
                llm_validated=(row.get("llm_validated") or "").strip().lower() in _TRUE,
                category=(row.get("category") or "pii").strip().lower() or "pii",
                risk=(row.get("risk") or "medium").strip().lower() or "medium",
                surrogate_bank=tuple(
                    line.strip()
                    for line in (row.get("surrogate_bank") or "").splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ),
            ))

    if not entries:
        raise RuntimeError(
            "the entity taxonomy contains no rows — the pipeline would detect "
            "nothing while reporting every scan as clean."
        )
    return entries


def load_taxonomy() -> list[TaxonomyEntry]:
    """The live taxonomy: the entity store if it has rows, else the seed."""
    rows = _db_rows()
    if rows is not None:
        _log.info("entity taxonomy: %d entities from the entity store", len(rows))
        return _load(rows)
    entries = _load(_seed_rows())
    _log.info("entity taxonomy: %d entities from the seed under %s",
              len(entries), _SEED_DIR)
    return entries


TAXONOMY: list[TaxonomyEntry] = load_taxonomy()

TAXONOMY_BY_SLUG: dict[str, TaxonomyEntry] = {e.slug: e for e in TAXONOMY}

# Rebind now that the taxonomy is loaded: a custom JG_TAXONOMY_DIR may spell
# Aadhaar differently, and the Presidio recognizer is keyed by this slug.
AADHAAR_SLUG = _resolve_aadhaar_slug()


# ── Naming an entity by what it IS ───────────────────────────────────────────
#
# Two entity sets ship and they spell the same concepts differently: the
# default 89-entity trained list uses the ids its NER checkpoints were taught
# (`in_pan`, `in_aadhaar`, `email_address`), while `config/entities` uses its
# own (`pan`, `aadhaar_number`, `email`). Anything that needs "the Aadhaar
# entity" means the concept, not one taxonomy's spelling of it -- hardcoding
# a spelling is what _resolve_aadhaar_slug() above exists to undo, and it is
# what took the whole pattern layer down when the default changed.
#
# Spellings are listed most-established first; resolution returns the first
# one the LOADED taxonomy actually defines.
CONCEPT_SPELLINGS: dict[str, tuple[str, ...]] = {
    "aadhaar":       ("aadhaar_number", "in_aadhaar"),
    "pan":           ("pan", "in_pan"),
    "email":         ("email", "email_address"),
    "card":          ("payment_card", "payment_card_number"),
    "ssn":           ("ssn", "us_ssn"),
    "npi":           ("national_provider_identifier_npi", "us_npi"),
    "phone":         ("phone_number",),
    "person_name":   ("name", "person_name"),
    "address":       ("address", "postal_address"),
    "ip":            ("ipv4_address", "ip_address"),
    "passport":      ("passport_number", "in_passport_number",
                      "us_passport_number"),
    "employee_id":   ("employee_id",),
    "bank_account":  ("bank_account", "bank_account_number"),
    "date_of_birth": ("date_of_birth",),
    "driving_licence": ("driving_licence_number", "us_drivers_license",
                        "in_driving_licence"),
    "health_plan_id": ("health_insurance_member_id", "health_plan_member_id"),
}


def resolve_concept(concept: str) -> str | None:
    """Whatever the loaded taxonomy calls `concept`, or None if it has none.

    `concept` may also be a spelling: "pan" and "in_pan" both resolve to
    whichever of them this taxonomy defines, so a caller holding one
    vocabulary's id does not need to know the other's.
    """
    spellings = CONCEPT_SPELLINGS.get(concept)
    if spellings is None:
        for candidates in CONCEPT_SPELLINGS.values():
            if concept in candidates:
                spellings = candidates
                break
        else:
            spellings = (concept,)
    for name in spellings:
        if name in TAXONOMY_BY_SLUG:
            return name
    return None


def reload_taxonomy() -> int:
    """Re-read the taxonomy in place after an edit. Returns the entity count.

    TAXONOMY is mutated rather than rebound because modules imported it by
    value at startup (`from ... import TAXONOMY`); rebinding the name here
    would leave every one of them holding the old list and the reload would
    appear to do nothing.
    """
    fresh = load_taxonomy()
    TAXONOMY[:] = fresh
    TAXONOMY_BY_SLUG.clear()
    TAXONOMY_BY_SLUG.update({e.slug: e for e in fresh})

    # The compiled regex bank is DERIVED from this table, so a reload that
    # leaves it alone publishes a new entity list over old patterns. Imported
    # here rather than at module scope because regex_bank imports TAXONOMY.
    from app.pipeline.entity_types import rebuild_aliases
    from app.pipeline.regex_bank import rebuild_bank
    rebuild_bank()
    rebuild_aliases()
    return len(fresh)
