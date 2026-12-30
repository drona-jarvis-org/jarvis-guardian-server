"""Answer a document we have already scanned without scanning it again.

Large documents dominate scan cost -- the NER ensemble is seven models over
every chunk -- and the same contract, policy or export is submitted over and
over. jarvis-dedup already solves recognising that: MinHash shingles, LSH
banding, exact-or-near tiers. This is the thin layer that puts it in front
of the pipeline. The matching is entirely the library's; nothing here
reimplements it.

WHAT IS STORED, AND WHAT IS NOT. Fingerprints and entity TYPES. Never the
document, never the extracted text, never a detected value. A MinHash
signature is not reversible to the text it came from, and the Deduper is
built with `with_text=False` so the library does not keep text either. The
cached answer is "this looked like something seen before, and that had a
PAN and an email in it" -- not which PAN, and not which email.

That is also why a hit CANNOT serve mask or anonymise. Those need the exact
spans to rewrite, and the spans are precisely what is not kept. Only the
reporting endpoints are short-circuited; see `lookup`.

THE THRESHOLD IS 1000 CHARACTERS because below it the pipeline is already
fast and a near-duplicate judgement on a sentence is not worth making -- two
short notices differing only in a name are "near-duplicates" by any shingle
measure, and that is exactly the difference that matters.

OPTIONAL BY DESIGN. jarvis-dedup is a separate project and may not be
installed. If it is not importable the cache reports itself off, every scan
runs normally, and the reason is logged once. A scanner that refused to
start because a cache was missing would be a worse scanner.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings

log = logging.getLogger("jarvis.pipeline")

MIN_CHARS = 1000

_lock = threading.Lock()
_deduper = None
_unavailable: str | None = None


@dataclass(frozen=True)
class CachedVerdict:
    """What a duplicate hit can honestly say: the types, and how it matched."""
    types: list[str]
    message: str
    tier: str
    similarity: float


def _cache_dir() -> Path:
    """The cache directory, always absolute.

    A relative path here is a trap rather than a convenience. The store DSN
    is "sqlite://" + path, and jarvis-dedup strips exactly that prefix --
    so a relative "data/dedup" becomes sqlite:///data/dedup/..., which
    strips to /data/dedup: an absolute path at the filesystem root. In the
    container that is a permission error, and the cache silently turns
    itself off. Resolving here means the DSN is always the documented
    sqlite:///abs/path form.
    """
    d = Path(settings.dedup_cache_dir).expanduser()
    if not d.is_absolute():
        d = Path.cwd() / d
    return d.resolve()


def _side_db() -> Path:
    p = _cache_dir() / "verdicts.sqlite3"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


# How long a side-store write waits for another writer before giving up.
# Short on purpose: lookup() and remember() run on the event loop thread, so
# a long block here stalls every other request, and losing a cache write
# costs one re-scan. sqlite3's own default is 5s, which is far too long to
# hold the loop for an optimisation.
_BUSY_TIMEOUT_MS = 250


def _side_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_side_db(), timeout=_BUSY_TIMEOUT_MS / 1000)
    conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
    conn.execute("CREATE TABLE IF NOT EXISTS verdicts ("
                 "file_id TEXT PRIMARY KEY, types TEXT NOT NULL, "
                 "message TEXT NOT NULL, ts REAL NOT NULL)")
    return conn


def _get_deduper():
    """The library's Deduper, or None with the reason logged once."""
    global _deduper, _unavailable
    if _deduper is not None or _unavailable is not None:
        return _deduper
    try:
        from jarvis_dedup import Deduper
    except ImportError as exc:
        _unavailable = str(exc)
        log.info("dedup cache off: jarvis-dedup is not installed (%s). Scans "
                 "run normally; `pip install jarvis-dedup` to enable it.", exc)
        return None
    # The cache indexes text it already holds and probes without writing,
    # so it needs the library's plain-text pair: add_text and its read-only
    # twin check. Before those existed a caller had to hand-roll a one-item
    # Source and a pass-through extractor to keep Tika out of the path.
    # save() is required too: add_text does not commit (see remember), and a
    # cache whose corpus never reaches disk is worse than no cache -- it
    # holds the store's write lock and forgets everything on restart.
    # An older library is not an error -- the cache reports itself off,
    # exactly as it does when the library is absent.
    missing = [n for n in ("add_text", "check", "save")
               if not hasattr(Deduper, n)]
    if missing:
        _unavailable = ("jarvis-dedup is missing Deduper."
                        + ", Deduper.".join(missing))
        log.info("dedup cache off: this jarvis-dedup is too old (%s). "
                 "Scans run normally; upgrade to get the cache.", _unavailable)
        return None

    try:
        store = _cache_dir() / "fingerprints.sqlite3"
        store.parent.mkdir(parents=True, exist_ok=True)
        # "sqlite://" + an absolute path: the library strips the two-slash
        # prefix, so the path's own leading slash is the third slash of the
        # documented sqlite:///abs/path.db form.
        _deduper = Deduper(
            store=f"sqlite://{store}",
            threshold=settings.dedup_threshold,
            with_text=False,          # never persist extracted text
        )
    except Exception as exc:          # a bad DSN, an unwritable dir
        _unavailable = str(exc)
        log.warning("dedup cache off: could not open the store (%s)", exc)
        return None
    return _deduper


def enabled(text: str) -> bool:
    return (settings.dedup_cache_enabled
            and len(text) >= MIN_CHARS
            and _get_deduper() is not None)


def lookup(text: str) -> CachedVerdict | None:
    """A previous scan's verdict for text that matches one, else None.

    Only IDENTICAL and SAME_CONTENT count. A NEAR_DUPLICATE is a different
    document -- the usual difference between two copies of a form is the
    person named on it, so answering a near-miss from cache would report the
    wrong person's data as found and the right person's as absent.
    """
    dd = _get_deduper()
    if dd is None:
        return None
    try:
        with _lock:
            # check(), not find_similar(): the read-only twin. A lookup must
            # not index the text it is asking about, or every first scan
            # would seed the corpus before its verdict even existed.
            matches = dd.check(text, limit=5)
    except Exception as exc:
        log.warning("dedup lookup failed, scanning normally: %s", exc)
        return None

    # The library's own constants, never string literals: the tiers are
    # hyphenated ("same-content"), so a literal with an underscore matches
    # nothing while looking perfectly correct. They are not re-exported at
    # the package root as of 0.4.0, hence the .api path.
    from jarvis_dedup.api import IDENTICAL, SAME_CONTENT

    exact = {IDENTICAL, SAME_CONTENT}
    for m in matches:
        tier = str(getattr(m, "tier", "") or "")
        if tier not in exact:
            continue
        try:
            with _side_conn() as conn:
                row = conn.execute(
                    "SELECT types, message FROM verdicts WHERE file_id = ?",
                    (m.file_id,)).fetchone()
        except sqlite3.Error as exc:
            log.warning("dedup side-store read failed: %s", exc)
            return None
        if row:
            return CachedVerdict(types=json.loads(row[0]), message=row[1],
                                 tier=tier,
                                 similarity=float(getattr(m, "similarity", 1.0)))
    return None


def remember(text: str, findings: list[dict]) -> None:
    """Record the fingerprint and the TYPES this scan found. Never values."""
    dd = _get_deduper()
    if dd is None:
        return
    types = sorted({str(f.get("type")) for f in findings if f.get("type")})
    message = (f"{len(findings)} finding(s) across {len(types)} entity type(s)"
               if findings else "no sensitive data found")
    try:
        # The key is the caller's to choose, and a content hash is the
        # right one: re-submitting the same document overwrites its entry
        # instead of growing a second copy of the same fingerprint.
        key = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
        with _lock:
            file_id = dd.add_text(key, text, name="scan")
            # add_text UPSERTS AND DOES NOT COMMIT. In jarvis-dedup 0.4.0
            # only add_folder, add_files and close() call store.save(); the
            # plain-text path leaves the row in the backend connection's
            # open transaction. A long-lived server never calls close(), so
            # without this the corpus exists only in memory:
            #   * every fingerprint is lost when the process restarts, while
            #     the verdicts table beside it (short `with conn:` blocks,
            #     which do commit) keeps growing -- the observed state was 6
            #     verdicts against 0 fingerprints, so the cache answered
            #     nothing it had learned before the last restart;
            #   * the uncommitted transaction holds SQLite's write lock for
            #     the life of the process, so any other reader-writer of the
            #     same store gets "database is locked".
            # It is not visible in-process, because the same connection sees
            # its own uncommitted rows -- which is exactly why a scan and its
            # repeat looked right while nothing survived a restart.
            dd.save()
        with _side_conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO verdicts (file_id, types, message, ts) "
                "VALUES (?, ?, ?, strftime('%s','now'))",
                (file_id, json.dumps(types), message))
    except Exception as exc:
        # A cache that cannot write must not fail the scan that produced the
        # answer -- the caller already has a correct result in hand.
        log.warning("dedup remember failed (scan result unaffected): %s", exc)
