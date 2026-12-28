"""Scan a whole project: every file, in parallel, into one findings list.

The shape of the problem is not the shape of a single /scan call. A repo is
thousands of files, most of them uninteresting, and the expensive part --
the NER ensemble -- must only see the ones worth the cost. So the work is
staged:

  1. WALK and filter. Binaries, vendored trees and lockfiles are skipped by
     path, before anything is read. This is the single biggest speedup
     available and it costs one `fnmatch`.
  2. SECRETS first, on every text file, with regex only. It is microseconds
     per file and it is what a code scan is mostly for.
  3. ENTITIES second, in batches, through the real pipeline -- but only for
     files that plausibly carry prose. Running seven models over a lockfile
     is how a scan comes to take an hour.

Parallelism is threads, not processes. The expensive stage releases the GIL
(model inference and I/O both do), and threads keep one copy of the models
in memory instead of one per worker, which on a scan of any size is the
difference between fast and out of memory.

NOTHING HERE RETURNS A SECRET VALUE. Secret findings carry a masked
preview; entity findings carry the value only when `include_values` is set,
which the API never sets for a stored report. See secret_bank.mask.
"""
from __future__ import annotations

import fnmatch
import hashlib
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

from scanning import secret_bank

log = logging.getLogger("jarvis.scanning")

# Read no more of one file than this. A 40 MB minified bundle has nothing
# to say that its first megabyte did not.
MAX_FILE_BYTES = 1_000_000
# Below this a file cannot hold a credential worth reporting.
MIN_FILE_BYTES = 8
# Files per entity batch. Large enough to amortise the call, small enough
# that one slow file does not stall the pool.
BATCH_FILES = 8
DEFAULT_WORKERS = min(16, (os.cpu_count() or 4) * 2)

# Skipped before reading. Dependencies are someone else's code, build
# output is generated, and version-control internals are not source.
SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "vendor", "venv", ".venv",
    "env", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "dist", "build", "target", "out", ".next", ".nuxt", ".gradle",
    ".idea", ".vscode", "site-packages", ".terraform", "coverage",
    ".tox", ".eggs", "bower_components", ".cache", ".parcel-cache",
})
SKIP_GLOBS = (
    "*.min.js", "*.min.css", "*.map", "*.lock", "package-lock.json",
    "yarn.lock", "poetry.lock", "Pipfile.lock", "go.sum", "Cargo.lock",
    "*.pyc", "*.pyo", "*.so", "*.dylib", "*.dll", "*.exe", "*.bin",
    "*.zip", "*.tar", "*.gz", "*.bz2", "*.xz", "*.7z", "*.rar",
    "*.jpg", "*.jpeg", "*.png", "*.gif", "*.bmp", "*.ico", "*.svg",
    "*.webp", "*.mp3", "*.mp4", "*.avi", "*.mov", "*.woff", "*.woff2",
    "*.ttf", "*.eot", "*.pdf", "*.class", "*.jar", "*.war", "*.o", "*.a",
)
# Entity detection runs only on these. A credential can hide in any file,
# but a person's name in a .ico is a false positive by construction.
PROSE_SUFFIXES = frozenset({
    ".md", ".markdown", ".rst", ".txt", ".csv", ".tsv", ".json", ".yaml",
    ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".properties",
    ".xml", ".html", ".htm", ".sql", ".log", ".tf", ".tfvars",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rb", ".java", ".kt",
    ".cs", ".php", ".rs", ".swift", ".c", ".h", ".cpp", ".hpp", ".sh",
})


@dataclass
class ScanProgress:
    files_seen: int = 0
    files_scanned: int = 0
    files_skipped: int = 0
    bytes_read: int = 0
    findings: int = 0
    errors: list[str] = field(default_factory=list)


def should_skip(rel: str) -> bool:
    """True for a path not worth opening."""
    parts = Path(rel).parts
    if any(p in SKIP_DIRS for p in parts):
        return True
    name = Path(rel).name
    return any(fnmatch.fnmatch(name, g) for g in SKIP_GLOBS)


def discover(root: str | Path, *, follow_symlinks: bool = False) -> list[Path]:
    """Every candidate file under `root`, skip rules already applied.

    Symlinks are not followed: a link into /etc or out of the project would
    put files in the report that are not the project's, and a cycle would
    never finish.
    """
    root = Path(root)
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=follow_symlinks):
        # Prune in place so os.walk never descends into them at all.
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = Path(dirpath) / fn
            try:
                if not follow_symlinks and p.is_symlink():
                    continue
                st = p.stat()
            except OSError:
                continue
            if st.st_size < MIN_FILE_BYTES:
                continue
            rel = str(p.relative_to(root))
            if should_skip(rel):
                continue
            found.append(p)
    return sorted(found)


def read_text(path: Path, limit: int = MAX_FILE_BYTES) -> str | None:
    """The file's text, or None if it is binary or unreadable."""
    try:
        raw = path.open("rb").read(limit)
    except OSError:
        return None
    if b"\x00" in raw[:8192]:       # NUL in the head: binary
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("latin-1")
        except Exception:
            return None


def _default_severity(entity_type: str) -> tuple[str, str]:
    """Fallback when no classifier is supplied: unknown, so medium / pii.

    The real answer comes from the taxonomy's own `risk` and `category`
    columns. The engine reads them directly; the control plane fetches
    them from the engine. Neither is available here, which is the point --
    see this package's docstring.
    """
    return "medium", "pii"


def scan_text(rel: str, text: str, *, detect_entities=None,
              classify=None, include_values: bool = False,
              extracted: bool = False, on_detect_error=None) -> list[dict]:
    """Findings for one file: secrets always, entities when asked.

    `classify(entity_type) -> (severity, category)` supplies the grading.
    Injected rather than imported because the two tiers get it from
    different places; without one everything grades medium / pii.

    `extracted` says the text did not come from the file's own bytes -- Tika
    read it out of a PDF, a spreadsheet or an image. The suffix is then
    meaningless as a signal: `.docx` is not in PROSE_SUFFIXES, so without
    this flag a contract full of PAN numbers is extracted, handed over, and
    then skipped by the gate that was written to keep names out of `.ico`
    files.

    `on_detect_error(rel, exc)` is called when entity detection raises. A
    caller that passes one is saying it needs to know, because the file was
    NOT scanned for sensitive data and must not be reported as clean -- a
    cold or unreachable engine is otherwise indistinguishable from a file
    with nothing in it, and only one of those should reassure anybody.
    Without a callback the failure is logged and the secrets stand, which is
    what a local CLI wants.
    """
    classify = classify or _default_severity
    findings: list[dict] = []
    for f in secret_bank.scan(text):
        findings.append({**f, "file": rel})

    prose = extracted or Path(rel).suffix.lower() in PROSE_SUFFIXES
    if detect_entities is None or not prose:
        return findings

    try:
        hits = detect_entities(text) or []
    except Exception as exc:
        log.warning("entity detection failed for %s: %s", rel, exc)
        if on_detect_error is not None:
            on_detect_error(rel, exc)
        return findings

    # Group by type so a file with 200 emails is one finding with a count,
    # not 200 rows nobody will read.
    by_type: dict[str, list[dict]] = {}
    for h in hits:
        by_type.setdefault(str(h.get("type")), []).append(h)
    for etype, group in by_type.items():
        first = group[0]
        value = str(first.get("value") or "")
        severity, category = classify(etype)
        findings.append({
            "file": rel,
            "type": etype,
            "name": etype.replace("_", " ").title(),
            "kind": category,
            "severity": severity,
            "preview": value if include_values else secret_bank.mask(value),
            "line": 1 + text.count("\n", 0, int(first.get("start") or 0)),
            "count": len(group),
            "note": "",
        })
    return findings


def scan_paths(root: str | Path, paths: list[Path], *, detect_entities=None,
               classify=None, workers: int = DEFAULT_WORKERS,
               include_values: bool = False,
               progress: ScanProgress | None = None) -> list[dict]:
    """Scan the given files in parallel. Returns every finding.

    Threads, not processes: inference and I/O both release the GIL, and one
    copy of the models shared across workers is the difference between a
    scan that fits in memory and one that does not.
    """
    root = Path(root)
    prog = progress or ScanProgress()
    prog.files_seen += len(paths)
    out: list[dict] = []

    # Byte-identical files are scanned once and the findings copied to
    # every path that holds them. A vendored licence, a shared CI config
    # or a template committed into forty repositories costs one pass
    # through the ensemble instead of forty. The guard is a content hash,
    # so this can never merge two files that differ.
    seen: dict[str, list[dict]] = {}
    seen_lock = Lock()

    def one(p: Path) -> list[dict]:
        text = read_text(p)
        if text is None:
            prog.files_skipped += 1
            return []
        rel = str(p.relative_to(root))
        prog.bytes_read += len(text)
        prog.files_scanned += 1

        digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
        with seen_lock:
            cached = seen.get(digest)
        if cached is not None:
            # Same content, different path: re-file the findings.
            return [{**f, "file": rel} for f in cached]

        def detection_failed(_rel: str, exc: Exception) -> None:
            # Same reason as the batch path: a file detection could not
            # examine has not been cleared, so it does not count as
            # scanned and the reason goes in the scan's errors.
            prog.files_scanned -= 1
            prog.files_skipped += 1
            prog.errors.append(f"{rel}: not scanned ({type(exc).__name__})")

        found = scan_text(rel, text, detect_entities=detect_entities,
                          classify=classify, include_values=include_values,
                          on_detect_error=detection_failed)
        with seen_lock:
            seen.setdefault(digest, found)
        return found

    with ThreadPoolExecutor(max_workers=max(1, workers),
                            thread_name_prefix="projscan") as pool:
        futures = {pool.submit(one, p): p for p in paths}
        for fut in as_completed(futures):
            p = futures[fut]
            try:
                out.extend(fut.result())
            except Exception as exc:
                prog.errors.append(f"{p}: {exc}")

    prog.findings += len(out)
    return out


def scan_project(root: str | Path, *, detect_entities=None, classify=None,
                 workers: int = DEFAULT_WORKERS,
                 include_values: bool = False) -> tuple[list[dict], ScanProgress]:
    """Walk a directory and scan everything in it."""
    prog = ScanProgress()
    paths = discover(root)
    findings = scan_paths(root, paths, detect_entities=detect_entities,
                          classify=classify, workers=workers,
                          include_values=include_values, progress=prog)
    return findings, prog


SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def summarise(findings: list[dict]) -> dict:
    """The numbers a report leads with."""
    by_sev: dict[str, int] = {}
    by_type: dict[str, int] = {}
    files: set[str] = set()
    for f in findings:
        by_sev[f.get("severity", "medium")] = by_sev.get(f.get("severity", "medium"), 0) + 1
        by_type[f.get("type", "?")] = by_type.get(f.get("type", "?"), 0) + 1
        files.add(f.get("file", ""))
    return {
        "total": len(findings),
        "secrets": sum(1 for f in findings if f.get("kind") == "secret"),
        "files_with_findings": len(files),
        "by_severity": by_sev,
        "by_type": dict(sorted(by_type.items(), key=lambda kv: -kv[1])),
    }
