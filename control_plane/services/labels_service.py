"""Sensitivity labels: seeding them, and grading a report with them.

A label is what this organisation calls sensitive. The taxonomy ships
`category` (pii / pci / phi) and the secret bank adds credentials; those
four arrive as builtin labels so the page means something before anyone
has configured it, and an admin can then add "Customer identity" or
"Trading data" and map the entity types that belong to each.

A file counts as sensitive when it holds a finding claimed by at least one
label whose `sensitive` flag is set. That is the number the folder tree
reports, so the definition lives here and nowhere else.
"""
from __future__ import annotations

import logging
import time

from control_plane.db.repositories import labels_repo, secscan_repo
from control_plane.services import guard_client, scan_support

log = logging.getLogger("jarvis.control_plane")

# The entity -> labels map is read for every finding on a report page, so it
# is cached. Short TTL: an admin who remaps a label expects the next page
# load to show it, not the one after lunch.
_MAP: dict[str, list[dict]] = {}
_MAP_AT = 0.0
_MAP_TTL_S = 30.0

# Secrets are not in the taxonomy -- they come from pattern rules, and their
# finding rows carry kind="secret" rather than a taxonomy slug. They are
# mapped onto the Secrets label by kind, below.
SECRET_KIND = "secret"


async def entity_catalogue() -> list[dict]:
    """Every entity the engine knows, for the mapping UI.

    Returns [] when the engine is unreachable rather than raising: the
    labels page is still worth showing -- you just cannot add new mappings
    until it answers.
    """
    status, body, err = guard_client.request("GET", "/api/v1/entities")
    if status != 200 or not isinstance(body, (list, dict)):
        log.info("entity catalogue unavailable (%s %s)", status, err or "")
        return []
    rows = body if isinstance(body, list) else (body.get("entities") or [])
    out: list[dict] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        slug = str(r.get("slug") or r.get("entity_type") or "").strip().lower()
        if not slug:
            continue
        out.append({
            "slug": slug,
            "name": str(r.get("entity_name") or r.get("name") or slug),
            "category": str(r.get("category") or "pii").strip().lower(),
            "risk": str(r.get("risk") or "medium").strip().lower(),
        })
    # Types that have shown up in findings but are not taxonomy entries --
    # `url` is one. They belong in the picker: otherwise a finding the
    # report calls "unlabelled" has no way to stop being unlabelled.
    known = {e["slug"] for e in out}
    try:
        for slug in await secscan_repo.known_entity_types():
            if slug and slug.lower() not in known:
                out.append({"slug": slug.lower(),
                            "name": slug.replace("_", " ").title(),
                            "category": "seen in scans", "risk": "medium"})
    except Exception as exc:
        log.info("could not list seen entity types: %s", exc)

    return sorted(out, key=lambda e: e["name"].lower())


async def seed() -> dict:
    """Create the builtin labels and point them at the taxonomy.

    Safe to call repeatedly: labels that exist are left alone and mappings
    are topped up, never reset, so an admin's own edits survive.
    """
    made = await labels_repo.ensure_builtins()
    catalogue = await entity_catalogue()
    by_category: dict[str, list[str]] = {}
    for e in catalogue:
        by_category.setdefault(e["category"], []).append(e["slug"])
    synced = await labels_repo.sync_builtin_entities(by_category) if catalogue \
        else {"added": 0, "labels": []}
    invalidate()
    return {"labels_created": made, "entities_mapped": synced["added"],
            "taxonomy_seen": len(catalogue)}


def invalidate() -> None:
    """Drop the cached map, after anything that changes a label."""
    global _MAP_AT
    _MAP_AT = 0.0


async def entity_map() -> dict[str, list[dict]]:
    """entity_type -> the labels claiming it, cached briefly."""
    global _MAP, _MAP_AT
    if not _MAP or time.time() - _MAP_AT > _MAP_TTL_S:
        try:
            _MAP = await labels_repo.mapping()
        except Exception as exc:
            log.warning("could not read the label map: %s", exc)
            return _MAP
        _MAP_AT = time.time()
    return _MAP


def _labels_for(finding: dict, mapping: dict[str, list[dict]],
                secret_labels: list[dict]) -> list[dict]:
    """The labels claiming one finding.

    A secret has no taxonomy slug, so it is claimed by kind. Everything
    else is claimed by entity type, which is how an admin mapped it.
    """
    if str(finding.get("kind") or "") == SECRET_KIND:
        return secret_labels
    return mapping.get(str(finding.get("entity_type") or "").lower(), [])


async def grade(findings: list[dict]) -> list[dict]:
    """Attach labels to each finding, in place-ish (returns the same list).

    Findings nobody has mapped come back with an empty `labels` list rather
    than a guessed one. That is deliberate and visible in the UI: an
    unlabelled finding is a gap in the configuration, and quietly filing it
    under PII would hide the gap instead of showing it.
    """
    mapping = await entity_map()
    secret_labels = mapping.get(SECRET_KIND) or []
    if not secret_labels:
        slug_secret = await labels_repo.get_by_slug(SECRET_KIND)
        if slug_secret:
            secret_labels = [{
                "id": slug_secret["id"], "slug": slug_secret["slug"],
                "name": slug_secret["name"], "colour": slug_secret["colour"],
                "severity": slug_secret["severity"],
                "sensitive": slug_secret["sensitive"],
            }]
    for f in findings:
        f["labels"] = _labels_for(f, mapping, secret_labels)
    return findings


def is_sensitive(finding: dict) -> bool:
    """Whether this finding makes the file holding it a sensitive file.

    Requires `grade` to have run. A finding with no label at all does not
    count -- see `grade` on why that is deliberate.
    """
    return any(lab.get("sensitive") for lab in (finding.get("labels") or []))


async def severity_of(finding: dict) -> str:
    """The severity a finding should display.

    The label wins when one claims it, because a label is the
    organisation's own judgement and the taxonomy's `risk` is a shipped
    default. With several labels the most severe wins.
    """
    order = {"critical": 3, "high": 2, "medium": 1, "low": 0}
    labels = finding.get("labels") or []
    if not labels:
        return str(finding.get("severity") or "medium")
    return max((str(lab.get("severity") or "medium") for lab in labels),
               key=lambda s: order.get(s, 1))


# Re-exported so callers do not have to know that the engine is where
# severities and categories come from.
classify = scan_support.classify
