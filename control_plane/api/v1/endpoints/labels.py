"""Sensitivity labels: what this organisation calls sensitive.

Reading is open to any signed-in user -- a label is how findings are
explained on every report page, so hiding the vocabulary from the people
reading the reports would be perverse. Changing one is admin-only, because
it changes what every other user's reports say.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from control_plane.api.deps import current_user, require_admin
from control_plane.db.repositories import labels_repo
from control_plane.services import labels_service

router = APIRouter(prefix="/labels", tags=["labels"])

_SLUG_OK = re.compile(r"^[a-z0-9][a-z0-9_-]{0,38}[a-z0-9]$")
_COLOUR_OK = re.compile(r"^#[0-9a-fA-F]{6}$")
_SEVERITIES = ("critical", "high", "medium", "low")


class LabelIn(BaseModel):
    name: str
    slug: str = ""
    description: str = ""
    colour: str = "#6d5ae6"
    severity: str = "high"
    sensitive: bool = True
    entities: list[str] = []


class LabelPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    colour: str | None = None
    severity: str | None = None
    sensitive: bool | None = None


class EntityMap(BaseModel):
    entities: list[str] = []


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return s[:40] or "label"


def _validate(colour: str | None, severity: str | None) -> None:
    if colour is not None and not _COLOUR_OK.match(colour):
        raise HTTPException(400, "colour must be a #rrggbb hex value")
    if severity is not None and severity not in _SEVERITIES:
        raise HTTPException(400, f"severity must be one of {_SEVERITIES}")


@router.get("")
async def list_labels(_: dict = Depends(current_user)):
    """Every label with the entity types it claims."""
    return {"ok": True, "labels": await labels_repo.list_all()}


@router.get("/catalogue")
async def catalogue(_: dict = Depends(current_user)):
    """Every entity the engine knows, so a label can be mapped onto them.

    Comes back empty when the engine is down; the page says so rather than
    showing an empty taxonomy as though it were the real one.
    """
    entities = await labels_service.entity_catalogue()
    return {"ok": True, "entities": entities,
            "engine_available": bool(entities)}


@router.post("/seed")
async def seed(_: dict = Depends(require_admin)):
    """Create the builtin labels and top up their mappings from the taxonomy.

    Idempotent: existing labels are untouched and hand-made mappings are
    never removed, so this is safe to press after the taxonomy grows.
    """
    return {"ok": True, **await labels_service.seed()}


@router.post("", status_code=201)
async def create_label(body: LabelIn, user: dict = Depends(require_admin)):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "name is required")
    _validate(body.colour, body.severity)
    slug = (body.slug.strip().lower() or _slugify(name))
    if not _SLUG_OK.match(slug):
        raise HTTPException(400, "slug must be lowercase letters, digits, - or _")
    if await labels_repo.get_by_slug(slug):
        raise HTTPException(409, f"a label named {slug} already exists")

    label = await labels_repo.create(
        slug=slug, name=name, description=body.description.strip(),
        colour=body.colour, severity=body.severity, sensitive=body.sensitive,
        created_by=user.get("user_id") or user.get("id"))
    if body.entities:
        await labels_repo.set_entities(int(label["id"]), body.entities)
        label = await labels_repo.get(int(label["id"]))
    labels_service.invalidate()
    return {"ok": True, "label": label}


@router.patch("/{label_id}")
async def update_label(label_id: int, body: LabelPatch,
                       _: dict = Depends(require_admin)):
    if not await labels_repo.get(label_id):
        raise HTTPException(404, "no such label")
    _validate(body.colour, body.severity)
    label = await labels_repo.update(label_id, **body.model_dump())
    labels_service.invalidate()
    return {"ok": True, "label": label}


@router.delete("/{label_id}")
async def delete_label(label_id: int, _: dict = Depends(require_admin)):
    existing = await labels_repo.get(label_id)
    if not existing:
        raise HTTPException(404, "no such label")
    if not await labels_repo.delete(label_id):
        raise HTTPException(
            409, "builtin labels cannot be deleted -- findings already "
                 "graded by them would lose their meaning. Unset "
                 "'counts as sensitive' instead.")
    labels_service.invalidate()
    return {"ok": True, "deleted": existing["slug"]}


@router.put("/{label_id}/entities")
async def set_entities(label_id: int, body: EntityMap,
                       _: dict = Depends(require_admin)):
    """Replace which entity types this label claims."""
    if not await labels_repo.get(label_id):
        raise HTTPException(404, "no such label")
    n = await labels_repo.set_entities(label_id, body.entities)
    labels_service.invalidate()
    return {"ok": True, "entities": n, "label": await labels_repo.get(label_id)}
