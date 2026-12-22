"""
Installer / binary distribution — the server hosts the Guardian binary per OS
so the download page and the self-contained setup scripts pull everything from
the same control plane the client will talk to.

Layout under {data_dir}/installers/:
    manifest.json                        # latest per os/kind
    <os>/<kind>/<version>/<filename>     # uploaded artifacts (kept, versioned)

Upload via POST /api/v1/install/upload (admin api-key). The setup scripts are
generated on the fly with the server URL injected (installer_templates), so a
machine that downloads from https://X installs a client already pointed at X.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from control_plane.core.config import settings

OSES = ("macos", "windows", "linux")


def _root() -> Path:
    d = settings.data_dir / "installers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _manifest_path() -> Path:
    return _root() / "manifest.json"


def _load_manifest() -> dict:
    p = _manifest_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {}


def _save_manifest(m: dict) -> None:
    _manifest_path().write_text(json.dumps(m, indent=2), encoding="utf-8")


KINDS = ("binary", "installer")   # raw executable (used by setup scripts) · GUI package (.pkg/.msi)

# A version string becomes a path segment, so it is constrained to characters
# that cannot traverse out of the data directory. `Path(filename).name` already
# flattens the filename; this does the same job for the one other caller-
# supplied component of the path.
_SAFE_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")


def _os_bucket(m: dict, os_name: str) -> dict:
    """The per-OS dict: {"binary": entry, "installer": entry}."""
    return m.get(os_name) or {}


def save_binary(os_name: str, version: str, filename: str, data: bytes, kind: str = "binary") -> dict:
    """Persist an uploaded artifact (binary or installer) and mark it latest."""
    os_name, kind = os_name.lower(), (kind or "binary").lower()
    if os_name not in OSES:
        raise ValueError(f"os must be one of {OSES}")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    version = (version or "0.0.0").strip()
    if not _SAFE_VERSION.match(version):
        raise ValueError("version may contain only letters, digits, dot, underscore, plus and hyphen")
    safe_name = Path(filename).name or f"jarvis-guardian-{os_name}"
    dest = _root() / os_name / kind / version
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / safe_name
    path.write_bytes(data)
    entry = {"version": version, "filename": safe_name, "sha256": hashlib.sha256(data).hexdigest(),
             "size": len(data), "uploaded_at": int(time.time())}
    m = _load_manifest()
    bucket = _os_bucket(m, os_name)
    bucket[kind] = entry
    m[os_name] = bucket
    _save_manifest(m)
    return entry


def latest(os_name: str, kind: str = "binary") -> dict | None:
    bucket = _os_bucket(_load_manifest(), (os_name or "").lower())
    entry = bucket.get(kind)
    if not entry:
        return None
    path = _root() / os_name.lower() / kind / entry["version"] / entry["filename"]
    return {**entry, "kind": kind, "path": str(path)} if path.exists() else None


def manifest() -> dict:
    """What the download page shows: per OS, the binary and/or installer info."""
    out: dict = {}
    for os_name in OSES:
        info = {}
        for kind in KINDS:
            e = latest(os_name, kind)
            if e:
                info[kind] = {"version": e["version"], "filename": e["filename"],
                              "size": e["size"], "sha256": e["sha256"], "uploaded_at": e["uploaded_at"]}
        if info:
            # top-level version/size reflect the preferred download (installer if present)
            pref = info.get("installer") or info.get("binary")
            out[os_name] = {**pref, "has_installer": "installer" in info, "has_binary": "binary" in info,
                            "binary": info.get("binary"), "installer": info.get("installer")}
    return out
