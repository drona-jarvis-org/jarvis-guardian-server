"""Engine-side wiring for a project scan.

The scanning itself lives in `scanning/`, which is stdlib-only and copied
into both images. This module supplies the two things only the engine can
answer: the real detection pipeline, and the taxonomy's grading.

The control plane has its own equivalent in
control_plane/services/scan_support.py, which gets both over HTTP.
"""
from __future__ import annotations

import logging
from functools import lru_cache

from app.core import entity_taxonomy
from scanning import walk
from scanning.walk import (  # re-exported so engine-side callers keep working
    DEFAULT_WORKERS,
    ScanProgress,
    discover,
    read_text,
    should_skip,
    summarise,
)

log = logging.getLogger("jarvis.pipeline")

__all__ = ["DEFAULT_WORKERS", "ScanProgress", "classify", "discover",
           "read_text", "scan_project", "should_skip", "summarise"]


@lru_cache(maxsize=1)
def _by_slug() -> dict:
    """The loaded taxonomy, keyed by slug.

    Cached because a scan asks for grading once per finding, and loading
    the CSV per finding would dominate the run.
    """
    try:
        return {e.slug: e for e in entity_taxonomy.load_taxonomy()}
    except Exception as exc:
        log.warning("taxonomy unavailable, grading defaults to medium: %s", exc)
        return {}


def classify(entity_type: str) -> tuple[str, str]:
    """(severity, category) from the taxonomy's own columns.

    `risk` already grades every entity critical / high / medium. Inventing
    a second scale here would mean two answers to the same question.
    """
    entry = _by_slug().get(entity_type)
    if not entry:
        return "medium", "pii"
    risk = (getattr(entry, "risk", "") or "").strip().lower()
    category = (getattr(entry, "category", "") or "pii").strip().lower() or "pii"
    return (risk if risk in ("critical", "high", "medium", "low") else "medium",
            category)


def _severity_for(entity_type: str) -> str:
    return classify(entity_type)[0]


def _category_for(entity_type: str) -> str:
    return classify(entity_type)[1]


def scan_text(rel: str, text: str, **kw):
    kw.setdefault("classify", classify)
    return walk.scan_text(rel, text, **kw)


def scan_paths(root, paths, **kw):
    kw.setdefault("classify", classify)
    return walk.scan_paths(root, paths, **kw)


def scan_project(root, **kw):
    """Walk a directory and scan it, graded by the taxonomy."""
    kw.setdefault("classify", classify)
    return walk.scan_project(root, **kw)
