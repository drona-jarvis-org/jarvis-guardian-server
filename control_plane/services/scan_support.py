"""Control-plane wiring for a project scan.

The control plane has no model stack and no taxonomy -- that is the whole
reason it is a separate 200 MB image that starts instantly. So the two
things a scan needs beyond pure file walking are fetched from the engine
over HTTP, exactly as every other engine-dependent feature here does.

Importing `app.*` from this tier is what broke the control plane the first
time this feature shipped: the module imported fine in the test venv,
where both packages are on the path, and the container crash-looped on
`ModuleNotFoundError: No module named 'app'`.
"""
from __future__ import annotations

import logging
import time

from control_plane.services import guard_client

log = logging.getLogger("jarvis.control_plane")

_GRADES: dict[str, tuple[str, str]] = {}
_FETCHED_AT = 0.0
_TTL_S = 900.0


def _refresh_grades() -> None:
    """Pull every entity's risk and category from the engine, once in a while.

    One call for the whole taxonomy rather than one per finding: a scan of
    a large repository produces thousands of findings and an HTTP round
    trip each would cost more than the detection did.
    """
    global _FETCHED_AT
    status, body, err = guard_client.request("GET", "/api/v1/entities")
    if status != 200 or not isinstance(body, (list, dict)):
        log.info("entity grades unavailable (%s %s); findings grade medium",
                 status, err or "")
        _FETCHED_AT = time.time()      # do not hammer a down engine
        return
    rows = body if isinstance(body, list) else (body.get("entities") or [])
    grades: dict[str, tuple[str, str]] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        slug = str(r.get("slug") or r.get("entity_type") or "")
        if not slug:
            continue
        risk = str(r.get("risk") or "").strip().lower()
        cat = str(r.get("category") or "pii").strip().lower() or "pii"
        grades[slug] = (
            risk if risk in ("critical", "high", "medium", "low") else "medium",
            cat)
    if grades:
        _GRADES.clear()
        _GRADES.update(grades)
    _FETCHED_AT = time.time()


def classify(entity_type: str) -> tuple[str, str]:
    """(severity, category) for an entity, from the engine's taxonomy."""
    if not _GRADES or time.time() - _FETCHED_AT > _TTL_S:
        try:
            _refresh_grades()
        except Exception as exc:
            log.warning("could not fetch entity grades: %s", exc)
    return _GRADES.get(entity_type, ("medium", "pii"))


class DetectionUnavailable(RuntimeError):
    """The engine could not be asked, so this file was not examined."""


def detect_entities(text: str) -> list[dict]:
    """Entity detection, over HTTP to the engine.

    Raises DetectionUnavailable when the engine cannot be reached. It used
    to return [] instead, on the reasoning that degrading a scan beats
    failing it -- and the degrading part was right. What was wrong is that
    [] is the same answer as "there is nothing in this file", so a scan run
    against a cold engine published a clean verdict over a folder of PAN
    and Aadhaar numbers. The caller found eleven findings in it a minute
    later.

    Degrading still happens, one level up: scan_text collects secrets
    before it calls detection and returns them on this path, so a scan that
    cannot reach the engine still reports every credential. It just no
    longer claims to have looked for anything else.
    """
    try:
        res = guard_client.sensitivity_scan(text) or {}
    except Exception as exc:
        log.warning("engine scan failed during project scan: %s", exc)
        raise DetectionUnavailable(str(exc)) from exc

    # The client reports a refused or failed call as {"ok": false, "error":
    # ...} rather than by raising, and a failed call has no "entities" key --
    # so reading entities off it yields [], which is indistinguishable from
    # a clean file. That is not theoretical: the engine answered 401 on
    # stale service credentials for every file in a scan, and the report
    # said "No secrets or sensitive data found". A refusal is not a verdict.
    if res.get("ok") is False or res.get("error"):
        err = str(res.get("error") or "engine refused the scan")
        log.warning("engine refused a project scan: %s", err)
        raise DetectionUnavailable(err)
    out: list[dict] = []
    for e in res.get("entities") or []:
        etype = e.get("entity_type") or e.get("type")
        if not etype:
            continue
        values = e.get("entity_value")
        if isinstance(values, list):
            for v in values:
                out.append({"type": etype, "value": v, "start": 0})
        else:
            out.append({"type": etype, "value": values or "", "start": 0})
    return out
