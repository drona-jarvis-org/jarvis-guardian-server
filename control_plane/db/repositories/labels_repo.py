"""Sensitivity labels, and which entity types each one claims.

Labels are deployment-wide: one deployment is one organisation here, so
there is no tenant column to scope them by. Everyone sees the same set and
only an admin changes it.

PII, PCI and PHI are rows in this table like any other label. They are
seeded as builtins from the taxonomy's own `category` column so a fresh
install is useful before anyone has configured anything, and they can be
renamed or re-scoped afterwards -- but not deleted, because the findings
already graded by them would lose their meaning.
"""
from __future__ import annotations

from control_plane.db.database import connect

# Seeded on first boot. The slug matches the `category` the taxonomy uses,
# which is what lets `sync_builtin_entities` map entities onto them without
# anyone writing the mapping out by hand.
BUILTIN_LABELS: tuple[dict, ...] = (
    {"slug": "pii", "name": "PII", "severity": "high", "colour": "#6d5ae6",
     "description": "Personal data that identifies someone directly or "
                    "together with other fields."},
    {"slug": "pci", "name": "PCI", "severity": "critical", "colour": "#e8590c",
     "description": "Cardholder data in scope for PCI DSS."},
    {"slug": "phi", "name": "PHI", "severity": "critical", "colour": "#2f9e44",
     "description": "Health information tied to an identifiable person."},
    {"slug": "secret", "name": "Secrets", "severity": "critical",
     "colour": "#e03131",
     "description": "Credentials, API keys and private keys. Detected by "
                    "pattern, not by the entity taxonomy."},
)

_COLS = ("id, slug, name, description, colour, severity, sensitive, "
         "builtin, created_by, created_at")


async def ensure_builtins() -> int:
    """Create the shipped labels if they are not there. Returns how many."""
    made = 0
    async with connect() as db:
        for spec in BUILTIN_LABELS:
            cur = await db.execute("SELECT id FROM labels WHERE slug=?",
                                   (spec["slug"],))
            if await cur.fetchone():
                continue
            await db.execute(
                "INSERT INTO labels (slug, name, description, colour, "
                "severity, sensitive, builtin) VALUES (?,?,?,?,?,?,?)",
                (spec["slug"], spec["name"], spec["description"],
                 spec["colour"], spec["severity"], True, True))
            made += 1
        if made:
            await db.commit()
    return made


async def list_all() -> list[dict]:
    """Every label, each with the entity types it claims."""
    async with connect() as db:
        cur = await db.execute(
            f"SELECT {_COLS} FROM labels ORDER BY builtin DESC, name ASC")
        labels = [dict(r) for r in await cur.fetchall()]
        cur = await db.execute(
            "SELECT label_id, entity_type FROM label_entities "
            "ORDER BY entity_type")
        by_label: dict[int, list[str]] = {}
        for r in await cur.fetchall():
            by_label.setdefault(int(r["label_id"]), []).append(r["entity_type"])
    for lab in labels:
        lab["entities"] = by_label.get(int(lab["id"]), [])
    return labels


async def get(label_id: int) -> dict | None:
    async with connect() as db:
        cur = await db.execute(f"SELECT {_COLS} FROM labels WHERE id=?",
                               (label_id,))
        row = await cur.fetchone()
        if not row:
            return None
        lab = dict(row)
        cur = await db.execute(
            "SELECT entity_type FROM label_entities WHERE label_id=? "
            "ORDER BY entity_type", (label_id,))
        lab["entities"] = [r["entity_type"] for r in await cur.fetchall()]
        return lab


async def get_by_slug(slug: str) -> dict | None:
    async with connect() as db:
        cur = await db.execute("SELECT id FROM labels WHERE slug=?",
                               (slug.strip().lower(),))
        row = await cur.fetchone()
    return await get(int(row["id"])) if row else None


async def create(*, slug: str, name: str, description: str = "",
                 colour: str = "#6d5ae6", severity: str = "high",
                 sensitive: bool = True, created_by: int | None = None) -> dict:
    async with connect() as db:
        await db.execute(
            "INSERT INTO labels (slug, name, description, colour, severity, "
            "sensitive, builtin, created_by) VALUES (?,?,?,?,?,?,?,?)",
            (slug, name, description, colour, severity, sensitive, False,
             created_by))
        await db.commit()
    created = await get_by_slug(slug)
    assert created is not None       # just inserted under a unique slug
    return created


async def update(label_id: int, **fields) -> dict | None:
    """Change a label. Only the named columns move; `slug` never does.

    The slug is the join key for every mapping and every seeded builtin, so
    letting it be edited would silently orphan them.
    """
    allowed = ("name", "description", "colour", "severity", "sensitive")
    sets = [(k, v) for k, v in fields.items() if k in allowed and v is not None]
    if not sets:
        return await get(label_id)
    clause = ", ".join(f"{k}=?" for k, _ in sets)
    async with connect() as db:
        await db.execute(f"UPDATE labels SET {clause} WHERE id=?",
                         (*[v for _, v in sets], label_id))
        await db.commit()
    return await get(label_id)


async def delete(label_id: int) -> bool:
    """Remove a label. Builtins refuse; the mappings cascade."""
    async with connect() as db:
        cur = await db.execute("SELECT builtin FROM labels WHERE id=?",
                               (label_id,))
        row = await cur.fetchone()
        if not row or row["builtin"]:
            return False
        await db.execute("DELETE FROM labels WHERE id=?", (label_id,))
        await db.commit()
    return True


async def set_entities(label_id: int, entity_types: list[str]) -> int:
    """Replace the label's mapping wholesale. Returns how many it now has."""
    clean = sorted({e.strip().lower() for e in entity_types if e and e.strip()})
    async with connect() as db:
        await db.execute("DELETE FROM label_entities WHERE label_id=?",
                         (label_id,))
        if clean:
            await db.executemany(
                "INSERT INTO label_entities (label_id, entity_type) "
                "VALUES (?,?)", [(label_id, e) for e in clean])
        await db.commit()
    return len(clean)


async def mapping() -> dict[str, list[dict]]:
    """entity_type -> the labels claiming it.

    One query, because grading a report means asking this for every finding
    in it and a round trip each would cost more than the scan did.
    """
    async with connect() as db:
        cur = await db.execute(
            "SELECT le.entity_type, l.id, l.slug, l.name, l.colour, "
            "       l.severity, l.sensitive "
            "FROM label_entities le JOIN labels l ON l.id = le.label_id "
            "ORDER BY l.builtin DESC, l.name")
        rows = [dict(r) for r in await cur.fetchall()]
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r.pop("entity_type"), []).append(r)
    return out


async def sync_builtin_entities(by_category: dict[str, list[str]]) -> dict:
    """Point each builtin label at the entity types of its category.

    `by_category` comes from the engine's taxonomy -- {"pii": [...], ...}.
    Only entity types that are not already claimed by that label are added,
    and nothing an admin mapped by hand is removed: this is a top-up for a
    taxonomy that gained entities, not a reset.
    """
    added = 0
    touched: list[str] = []
    async with connect() as db:
        for slug, types in by_category.items():
            cur = await db.execute("SELECT id FROM labels WHERE slug=?",
                                   (slug,))
            row = await cur.fetchone()
            if not row:
                continue
            label_id = int(row["id"])
            cur = await db.execute(
                "SELECT entity_type FROM label_entities WHERE label_id=?",
                (label_id,))
            have = {r["entity_type"] for r in await cur.fetchall()}
            new = sorted({t.strip().lower() for t in types if t.strip()} - have)
            if not new:
                continue
            await db.executemany(
                "INSERT INTO label_entities (label_id, entity_type) VALUES (?,?)",
                [(label_id, t) for t in new])
            added += len(new)
            touched.append(slug)
        if added:
            await db.commit()
    return {"added": added, "labels": touched}
