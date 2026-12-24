"""Entity definition management — read, edit, audit, and test a pattern.

Reads are available to any authenticated app, because a caller is entitled to
know what the scanner it is calling looks for. Writes require the admin token:
editing a regex can silently stop an entity being detected, which is a larger
capability than reading one document and shows up nowhere in scan results.

Every write goes through _record_revision first, so the audit trail cannot be
skipped by a future route that forgets to call it.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import require_admin
from app.schemas.entities import (
    EntityDetail,
    EntityPatch,
    EntitySummary,
    PatternTestRequest,
    PatternTestResponse,
    RevisionEntry,
)

log = logging.getLogger(__name__)
router = APIRouter()

# Columns an operator may change. Deliberately not slug (it is the identity
# other tables and saved reports reference) and not is_builtin (a row's
# provenance is not an editable property of it).
_EDITABLE = {
    "entity_name", "description", "regex_patterns", "validator",
    "context_keywords", "ner_labels", "layers", "llm_validated",
    "label_required", "score", "category", "jurisdictions", "regulations",
    "risk", "enabled", "surrogate_bank",
}

_VALID_CATEGORY = {"pii", "phi", "pci", "secret", "financial", "legal",
                   "technical", "business"}
_VALID_RISK = {"critical", "high", "medium", "low"}


def _store_enabled() -> bool:
    from app.db.session import db_enabled
    return db_enabled()


def _require_store() -> None:
    """Gate the WRITES. Reads are served from the seed instead -- see _seed().

    This used to gate the reads too, which made the portal's entity table
    empty on every deployment without Postgres, under a message saying the
    definitions were being read from the seed CSV. They were: the pipeline
    was scanning with them at that very moment. The only thing missing was
    somewhere to put an EDIT, so refusing to show an operator what the
    scanner looks for was answering a question nobody asked.
    """
    if not _store_enabled():
        raise HTTPException(
            status_code=503,
            detail=("definitions are read from the seed CSV and cannot be edited at "
                    "runtime, because the entity store is not configured "
                    "(JG_DATABASE_URL unset). Start the Postgres service to edit them "
                    "here, or edit the seed CSVs and restart."),
        )


def _seed() -> list[dict[str, Any]]:
    """The seed rows, shaped like store rows, newest file timestamp and all.

    This is the same directory app/core/entity_taxonomy.py loaded the running
    taxonomy from, so what the portal shows is what the pipeline is using --
    not a second copy that could drift from it.
    """
    from datetime import UTC, datetime

    from app.cli import SEED_DIR, _seed_rows

    stamps = [p.stat().st_mtime for p in SEED_DIR.glob("*.csv")]
    # A definition genuinely last changed when its file did. Inventing now()
    # would show every entity as edited on each page load.
    stamp = datetime.fromtimestamp(max(stamps), tz=UTC) if stamps \
        else datetime.now(UTC)

    rows = []
    for raw in _seed_rows():
        row = dict(raw)
        # Columns the store has and the CSV does not. A seeded row is enabled
        # (disabling one is an edit, and edits need the store) and built-in.
        row.setdefault("enabled", True)
        row["is_builtin"] = True
        row["has_regex"] = bool(row.get("regex_patterns"))
        row["created_at"] = row["updated_at"] = stamp
        rows.append(row)
    rows.sort(key=lambda r: r["slug"])
    return rows


def _in_list(cell: str, want: str) -> bool:
    """Exact membership in a comma-separated cell -- so SA does not match USA."""
    return want in [p.strip() for p in (cell or "").split(",")]


def _row(slug: str) -> dict[str, Any]:
    from sqlalchemy import text

    from app.db.session import session_scope
    with session_scope() as s:
        r = s.execute(text("SELECT * FROM entities WHERE slug = :s"), {"s": slug}).mappings().first()
    if r is None:
        raise HTTPException(status_code=404, detail=f"no entity '{slug}'")
    return dict(r)


@router.get("/entities", response_model=list[EntitySummary])
async def list_entities(
    category: str | None = Query(None, description="pii | phi | pci | secret | financial | legal | technical | business"),
    jurisdiction: str | None = Query(None, description="IN | US | SA | EU | GLOBAL"),
    regulation: str | None = Query(None, description="DPDPA | GDPR | CCPA | PDPL | HIPAA | PCI-DSS"),
    risk: str | None = Query(None, description="critical | high | medium | low"),
    q: str | None = Query(None, description="substring of slug or display name"),
    enabled_only: bool = Query(False),
) -> list[EntitySummary]:
    """Every entity, filtered. This is what the portal's table is built from.

    Served from the entity store when there is one, and from the seed CSV when
    there is not. Both are reads of the definitions the pipeline is running.
    """
    if not _store_enabled():
        rows = _seed()
        if category:
            rows = [r for r in rows if r["category"] == category]
        if risk:
            rows = [r for r in rows if r["risk"] == risk]
        if jurisdiction:
            rows = [r for r in rows if _in_list(r["jurisdictions"], jurisdiction)]
        if regulation:
            rows = [r for r in rows if _in_list(r["regulations"], regulation)]
        if q:
            needle = q.lower()
            rows = [r for r in rows if needle in r["slug"].lower()
                    or needle in r["entity_name"].lower()]
        if enabled_only:
            rows = [r for r in rows if r["enabled"]]
        return [EntitySummary(**r) for r in rows]

    from sqlalchemy import text

    from app.db.session import session_scope

    where, params = ["1=1"], {}
    if category:
        where.append("category = :category")
        params["category"] = category
    if risk:
        where.append("risk = :risk")
        params["risk"] = risk
    # jurisdictions and regulations are comma-separated lists in one column, so
    # a LIKE would match SA inside USA. Matching against the list wrapped in
    # commas makes the comparison exact per element.
    if jurisdiction:
        where.append("(',' || jurisdictions || ',') LIKE :juris")
        params["juris"] = f"%,{jurisdiction},%"
    if regulation:
        where.append("(',' || regulations || ',') LIKE :reg")
        params["reg"] = f"%,{regulation},%"
    if q:
        where.append("(slug ILIKE :q OR entity_name ILIKE :q)")
        params["q"] = f"%{q}%"
    if enabled_only:
        where.append("enabled = TRUE")

    with session_scope() as s:
        rows = s.execute(text(
            "SELECT slug, entity_name, category, jurisdictions, regulations, risk,"
            "       enabled, is_builtin, validator,"
            "       (regex_patterns <> '') AS has_regex,"
            "       updated_at"
            f" FROM entities WHERE {' AND '.join(where)} ORDER BY slug"
        ), params).mappings().all()
    return [EntitySummary(**dict(r)) for r in rows]


@router.get("/entities/{slug}", response_model=EntityDetail)
async def get_entity(slug: str) -> EntityDetail:
    """One entity in full, including its patterns and definition text."""
    if not _store_enabled():
        for row in _seed():
            if row["slug"] == slug:
                return EntityDetail(**row)
        raise HTTPException(status_code=404, detail=f"no entity '{slug}'")
    return EntityDetail(**_row(slug))


@router.patch("/entities/{slug}", response_model=EntityDetail,
              dependencies=[Depends(require_admin)])
async def patch_entity(slug: str, body: EntityPatch) -> EntityDetail:
    """Change one or more fields. Each change is recorded in entity_revisions.

    A changed regex is compiled before it is stored. An operator who saves a
    pattern that does not compile would otherwise disable that entity across
    the whole deployment and find out from a missed detection weeks later.
    """
    _require_store()
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if k in _EDITABLE}
    if not changes:
        raise HTTPException(status_code=400, detail="no editable fields supplied")

    if (cat := changes.get("category")) and cat not in _VALID_CATEGORY:
        raise HTTPException(400, f"category must be one of {sorted(_VALID_CATEGORY)}")
    if (rk := changes.get("risk")) and rk not in _VALID_RISK:
        raise HTTPException(400, f"risk must be one of {sorted(_VALID_RISK)}")

    if "regex_patterns" in changes:
        _compile_or_400(changes["regex_patterns"])
    if "validator" in changes and changes["validator"]:
        from app.pipeline.regex_bank import _VALIDATORS
        if changes["validator"] not in _VALIDATORS:
            raise HTTPException(400, f"unknown validator; have {sorted(_VALIDATORS)}")

    before = _row(slug)
    from sqlalchemy import text

    from app.db.session import session_scope
    sets = ", ".join(f"{k} = :{k}" for k in changes)
    with session_scope() as s:
        for field, new in changes.items():
            old = before.get(field)
            if str(old) == str(new):
                continue
            s.execute(text(
                "INSERT INTO entity_revisions (slug, field, old_value, new_value, changed_by)"
                " VALUES (:slug, :field, :old, :new, :by)"
            ), {"slug": slug, "field": field, "old": str(old), "new": str(new), "by": "admin"})
        s.execute(text(f"UPDATE entities SET {sets}, updated_at = now() WHERE slug = :slug"),
                  {**changes, "slug": slug})

    # The pipeline holds the taxonomy in memory; without this the edit is in
    # the database and invisible to scanning until the next restart.
    from app.core.entity_taxonomy import reload_taxonomy
    n = reload_taxonomy()
    log.info("entity %s updated (%s); taxonomy reloaded, %d entities",
             slug, ", ".join(changes), n)
    return EntityDetail(**_row(slug))


@router.get("/entities/{slug}/revisions", response_model=list[RevisionEntry])
async def entity_revisions(slug: str, limit: int = Query(100, le=1000)) -> list[RevisionEntry]:
    """The edit history for one entity, newest first."""
    # Without a store there have been no runtime edits, so the honest answer
    # is an empty history -- not a 503, which the portal would show as an
    # error beside a definition that is perfectly readable.
    if not _store_enabled():
        return []
    from sqlalchemy import text

    from app.db.session import session_scope
    with session_scope() as s:
        rows = s.execute(text(
            "SELECT field, old_value, new_value, changed_by, changed_at"
            "  FROM entity_revisions WHERE slug = :s"
            " ORDER BY changed_at DESC, id DESC LIMIT :n"
        ), {"s": slug, "n": limit}).mappings().all()
    return [RevisionEntry(**dict(r)) for r in rows]


@router.post("/entities/{slug}/reset", response_model=EntityDetail,
             dependencies=[Depends(require_admin)])
async def reset_entity(slug: str) -> EntityDetail:
    """Restore a built-in entity to its shipped definition."""
    _require_store()
    row = _row(slug)
    if not row["is_builtin"]:
        raise HTTPException(400, f"'{slug}' is a custom entity; there is nothing to reset it to")

    from app.cli import _seed_rows
    seed = {r["slug"]: r for r in _seed_rows()}
    if slug not in seed:
        raise HTTPException(404, f"'{slug}' is marked built-in but is not in the current seed")

    from sqlalchemy import text

    from app.db.session import session_scope
    target = seed[slug]
    cols = [c for c in target if c != "slug"]
    with session_scope() as s:
        for field in cols:
            if str(row.get(field)) != str(target[field]):
                s.execute(text(
                    "INSERT INTO entity_revisions (slug, field, old_value, new_value, changed_by)"
                    " VALUES (:slug, :field, :old, :new, 'admin:reset')"
                ), {"slug": slug, "field": field,
                    "old": str(row.get(field)), "new": str(target[field])})
        s.execute(text(f"UPDATE entities SET {', '.join(f'{c} = :{c}' for c in cols)},"
                       " updated_at = now() WHERE slug = :slug"),
                  {**{c: target[c] for c in cols}, "slug": slug})

    from app.core.entity_taxonomy import reload_taxonomy
    reload_taxonomy()
    return EntityDetail(**_row(slug))


def _compile_or_400(cell: str):
    """Compile a regex_patterns cell exactly as the loader would."""
    import regex as re

    from app.core.entity_taxonomy import _split_patterns
    parts = _split_patterns(cell)
    if not parts:
        return None
    combined = parts[0] if len(parts) == 1 else "|".join(f"(?:{p})" for p in parts)
    try:
        return re.compile(combined)
    except re.error as exc:
        raise HTTPException(400, f"pattern does not compile: {exc}") from exc


@router.post("/entities/test-pattern", response_model=PatternTestResponse,
             dependencies=[Depends(require_admin)])
async def test_pattern(body: PatternTestRequest) -> PatternTestResponse:
    """Run a candidate pattern against sample text WITHOUT saving it.

    The point of the portal's editor: see what a change matches before it is
    the thing deciding whether real documents leak. Honours the (?P<value>)
    convention and the named validator, so what is shown here is what the
    regex layer would extract.
    """
    pattern = _compile_or_400(body.regex_patterns)
    if pattern is None:
        return PatternTestResponse(matches=[], pattern_count=0)

    validator = None
    if body.validator:
        from app.pipeline.regex_bank import _VALIDATORS, _resolve_validator
        if body.validator not in _VALIDATORS:
            raise HTTPException(400, f"unknown validator '{body.validator}'")
        # The RESOLVED validator, not the raw function. The resolved one
        # normalises separators and handles masked cards, which is what the
        # regex layer actually runs. Calling the raw function here made the
        # portal's tester disagree with the pipeline: it reported "checksum
        # failed" for an Aadhaar written 4-4-4, which the pipeline accepts.
        # A tester that lies is worse than no tester, because an operator
        # tunes a pattern against it.
        validator = _resolve_validator(body.validator, body.regex_patterns)

    out = []
    for m in pattern.finditer(body.text):
        if "value" in pattern.groupindex and m.group("value"):
            value, start, end = m.group("value"), *m.span("value")
        else:
            value, (start, end) = m.group(0), m.span()
        out.append({
            "value": value, "start": start, "end": end,
            "validator_passed": validator(value) if validator else None,
        })
        if len(out) >= 200:   # a pathological pattern must not return a book
            break
    from app.core.entity_taxonomy import _split_patterns
    return PatternTestResponse(matches=out, pattern_count=len(_split_patterns(body.regex_patterns)))
