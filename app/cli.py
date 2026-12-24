"""Operational commands: `python -m app.cli <command>`.

  migrate   apply every pending migration
  seed      load the seed CSVs into the entity store (idempotent)
  reseed    overwrite built-in rows from the seed, keeping custom ones
  banks     fill each entity's surrogate bank with generated values
  export    write the live entity store back out as CSV
  check     report what the current configuration would actually do

These are deliberately a CLI and not an admin HTTP endpoint. Schema changes
and bulk definition reloads are operator actions; putting them behind a
request handler means a bug in authentication becomes a schema change.
"""
from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
from pathlib import Path
from typing import Any

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
log = logging.getLogger("app.cli")

_ROOT = Path(__file__).resolve().parents[1]
# The SAME directory app/core/entity_taxonomy.py loads from, env var included.
# These used to disagree: with JG_TAXONOMY_DIR set, the pipeline ran on the
# trained 89-entity set while `seed`, `reseed` and the portal's "restore the
# shipped definition" button all read config/entities/ -- so a reset wrote a
# definition from a taxonomy that was not loaded.
SEED_DIR = Path(os.environ.get("JG_TAXONOMY_DIR", _ROOT / "config" / "entities_trained"))

# Written by seed/reseed; every other column falls back to the table default.
_COLUMNS = (
    "slug", "entity_name", "description", "regex_patterns", "validator",
    "context_keywords", "ner_labels", "layers", "llm_validated",
    "label_required", "score", "category", "jurisdictions", "regulations", "risk",
    "surrogate_bank",
)
_BOOL = {"llm_validated", "label_required"}


def _seed_rows() -> list[dict[str, Any]]:
    """Every row from every CSV under config/entities/, later files winning.

    Split per jurisdiction so a reviewer can see which identifiers a change
    touches from the filename in the diff, and so an operator can drop a file
    they have no use for.
    """
    merged: dict[str, dict[str, Any]] = {}
    files = sorted(SEED_DIR.glob("*.csv"))
    if not files:
        log.warning("no seed CSVs under %s", SEED_DIR)
    for path in files:
        with path.open(newline="", encoding="utf-8") as fh:
            for raw in csv.DictReader(fh):
                slug = (raw.get("slug") or "").strip()
                if not slug:
                    continue
                row: dict[str, Any] = {}
                for col in _COLUMNS:
                    v = (raw.get(col) or "").strip()
                    if col in _BOOL:
                        row[col] = v.lower() in ("1", "true", "yes")
                    elif col == "score":
                        row[col] = float(v) if v else 0.85
                    else:
                        row[col] = v
                row["slug"] = slug
                if not row.get("entity_name"):
                    row["entity_name"] = slug.replace("_", " ").title()
                merged[slug] = row
        log.info("read %s", path.name)
    return list(merged.values())


def _require_db() -> None:
    from app.db.session import db_enabled
    if not db_enabled():
        sys.exit("JG_DATABASE_URL is not set — nothing to do.")


def cmd_migrate(_: argparse.Namespace) -> None:
    _require_db()
    from app.db.session import init_db
    init_db()


def _write(rows: list[dict[str, Any]], *, overwrite_builtin: bool) -> tuple[int, int]:
    """Upsert seed rows. Returns (inserted, updated).

    On `seed` an existing row is left exactly as it is, including a built-in
    one an operator has edited — re-running seed after a restart must never
    silently revert someone's tuning. `reseed` is the explicit opt-in that
    does overwrite built-ins, and it still never touches a custom entity.
    """
    from sqlalchemy import text

    from app.db.session import session_scope

    cols = ", ".join(_COLUMNS)
    binds = ", ".join(f":{c}" for c in _COLUMNS)
    if overwrite_builtin:
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in _COLUMNS if c != "slug")
        conflict = (f"DO UPDATE SET {updates}, updated_at = now() "
                    "WHERE entities.is_builtin = TRUE")
    else:
        conflict = "DO NOTHING"

    sql = text(
        f"INSERT INTO entities ({cols}, is_builtin) VALUES ({binds}, TRUE) "
        f"ON CONFLICT (slug) {conflict} RETURNING (xmax = 0) AS inserted"
    )
    ins = upd = 0
    with session_scope() as s:
        for row in rows:
            r = s.execute(sql, row).first()
            if r is None:
                continue
            ins, upd = (ins + 1, upd) if r[0] else (ins, upd + 1)
    return ins, upd


def cmd_seed(_: argparse.Namespace) -> None:
    _require_db()
    rows = _seed_rows()
    ins, upd = _write(rows, overwrite_builtin=False)
    log.info("seed: %d read, %d inserted, %d already present (left untouched)",
             len(rows), ins, len(rows) - ins)


def cmd_reseed(_: argparse.Namespace) -> None:
    _require_db()
    rows = _seed_rows()
    ins, upd = _write(rows, overwrite_builtin=True)
    log.info("reseed: %d read, %d inserted, %d built-in rows overwritten "
             "(custom entities untouched)", len(rows), ins, upd)


def cmd_banks(args: argparse.Namespace) -> None:
    """Generate surrogate values for entities whose bank is empty.

    Idempotent and non-destructive: an entity that already has a bank is left
    alone unless --force, because a bank is something an operator tunes to
    their own data and regenerating it silently would discard that.

    The report separates values the entity's OWN detection rule confirmed
    from values it could not judge. Most rules need surrounding context to
    fire at all -- a bare three-digit number is not a CVV until the word
    "CVV" is in front of it -- so for those the only honest statement is that
    the value was generated to the entity's definition and not machine-checked.
    """
    _require_db()
    from sqlalchemy import text as sql_text

    from app.core.entity_taxonomy import TAXONOMY, reload_taxonomy
    from app.db.session import session_scope
    from app.pipeline import surrogates

    wanted = {s.strip() for s in (args.entity or "").split(",") if s.strip()}
    stmt = sql_text("UPDATE entities SET surrogate_bank = :bank, updated_at = now() "
                    "WHERE slug = :slug")
    written, skipped = 0, 0
    by_how: dict[str, int] = {}
    with session_scope() as s:
        for entry in TAXONOMY:
            if wanted and entry.slug not in wanted:
                continue
            if entry.surrogate_bank and not args.force:
                skipped += 1
                continue
            values, how = surrogates.generate(entry, args.count, seed=args.seed)
            if not values:
                log.warning("no surrogates could be generated for '%s'", entry.slug)
                continue
            by_how[how] = by_how.get(how, 0) + 1
            s.execute(stmt, {"bank": surrogates.format_bank(values), "slug": entry.slug})
            written += 1
    reload_taxonomy()
    log.info("banks: %d entities filled, %d left alone (already had one)",
             written, skipped)
    for how, label in (("value", "confirmed by the entity's own rule"),
                       ("context", "confirmed with the entity's own context keyword"),
                       ("unverified", "generated to the definition, NOT machine-checked")):
        if by_how.get(how):
            log.info("  %4d  %s", by_how[how], label)


def cmd_export(args: argparse.Namespace) -> None:
    _require_db()
    from app.db.session import fetch_entities
    rows = fetch_entities()
    out = Path(args.out) if args.out else None
    fh = out.open("w", newline="", encoding="utf-8") if out else sys.stdout
    try:
        w = csv.DictWriter(fh, fieldnames=_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    finally:
        if out:
            fh.close()
            log.info("wrote %d entities to %s", len(rows), out)


def cmd_check(_: argparse.Namespace) -> None:
    """Print what this configuration will actually do, and exit non-zero if
    it cannot work. Catches the two failures that otherwise surface as an
    empty result set: a mode needing an LLM with no provider configured, and
    a database named but unreachable."""
    from app.core.config import settings
    from app.db.session import db_enabled, fetch_entities

    print(f"mode                 {settings.mode}")
    print(f"  regex layer        {settings.regex_layer_enabled}")
    print(f"  ner layer          {settings.ner_layer_enabled}")
    print(f"  llm layer          {settings.llm_layer_enabled}")
    print(f"  precision control  {settings.precision_control_enabled}")
    print(f"anonymisation        {settings.anonymisation_strategy}")

    problems: list[str] = []
    if settings.llm_layer_enabled or settings.precision_control_enabled:
        p = settings.llm_provider
        print(f"llm provider         {p.provider} model={p.model or '(unset)'} url={p.url or '(unset)'}")
        if p.provider in ("litellm", "ollama") and not p.url:
            problems.append("llm layer is on but JG_LLM_URL is unset")
        if not p.model:
            problems.append("llm layer is on but JG_LLM_MODEL is unset")
    else:
        print("llm provider         not used in this mode")

    if db_enabled():
        n = len(fetch_entities())
        print(f"entity store         postgres, {n} enabled entities")
        if n == 0:
            problems.append("entity store is reachable but empty — run `seed`")
    else:
        print("entity store         seed CSV (JG_DATABASE_URL unset)")

    if problems:
        print("\nPROBLEMS")
        for p_ in problems:
            print(f"  ! {p_}")
        sys.exit(1)
    print("\nconfiguration is coherent")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="app.cli", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="apply pending migrations").set_defaults(fn=cmd_migrate)
    sub.add_parser("seed", help="load seed CSVs; existing rows untouched").set_defaults(fn=cmd_seed)
    sub.add_parser("reseed", help="overwrite built-in rows from the seed").set_defaults(fn=cmd_reseed)
    ex = sub.add_parser("export", help="write the live store out as CSV")
    ex.add_argument("-o", "--out", help="file to write (default: stdout)")
    ex.set_defaults(fn=cmd_export)
    bk = sub.add_parser("banks", help="fill empty surrogate banks with generated values")
    bk.add_argument("--count", type=int, default=12, help="values per entity (default 12)")
    bk.add_argument("--entity", help="comma-separated slugs (default: all)")
    bk.add_argument("--seed", help="seed for reproducible banks (default: random)")
    bk.add_argument("--force", action="store_true",
                    help="regenerate banks that already have values, discarding them")
    bk.set_defaults(fn=cmd_banks)
    sub.add_parser("check", help="report what this configuration will do").set_defaults(fn=cmd_check)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
