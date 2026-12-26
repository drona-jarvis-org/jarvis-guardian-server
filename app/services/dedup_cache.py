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


def _side_db() -> Path:
    p = Path(settings.dedup_cache_dir) / "verdicts.sqlite3"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _side_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_side_db())
    conn.execute("CREATE TABLE IF NOT EXISTS verdicts ("
                 "file_id TEXT PRIMARY KEY, types TEXT NOT NULL, "
                 "message TEXT NOT NULL, ts REAL NOT NULL)")
    return conn


class _PlainTextExtractor:
    """The scan text is already text, so there is nothing to extract.

    Deduper's default extractor is a Tika client, which means a Java service
    on :9998 -- the right dependency for a corpus of PDFs and Office files,
    and the wrong one here: what arrives at a scan endpoint is a string the
    caller already decoded. Routing it through Tika would add an external
    service to parse something we hold in memory, and make every scan fail
    when that service is down.

    This is the library's own `extractor` injection point, not a
    reimplementation -- shingling, MinHash, LSH banding and tiering all
    remain jarvis-dedup's.
    """

    def extract_bytes(self, data: bytes, name: str = "document"):
        from jarvis_dedup.extract import Extraction
        return Extraction(text=data.decode("utf-8", "replace"),
                          content_type="text/plain", parsers=["passthrough"])

    def extract(self, path, name: str = ""):
        from pathlib import Path as _P
        return self.extract_bytes(_P(path).read_bytes(), name or str(path))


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
    try:
        store = Path(settings.dedup_cache_dir) / "fingerprints.sqlite3"
        store.parent.mkdir(parents=True, exist_ok=True)
        _deduper = Deduper(
            store=f"sqlite:///{store}",
            threshold=settings.dedup_threshold,
            with_text=False,          # never persist extracted text
            extractor=_PlainTextExtractor(),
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


def _as_source(text: str, name: str):
    """A one-item in-memory Source.

    add_source is the library's own no-disk path -- it reads items as bytes
    and extracts them without ever writing a temp file. Using it keeps the
    promise that scanned content never lands on disk; add_file would have
    required writing the document out first, which is the one thing this
    cache must not do.
    """
    from jarvis_dedup.sources.base import Source, SourceItem

    data = text.encode("utf-8", "replace")
    digest = hashlib.sha256(data).hexdigest()

    class _InMemory(Source):
        scheme = "jarvis-guardian"

        def list(self):
            yield SourceItem(key=digest, name=name, size=len(data),
                             content_hash=digest)

        def read(self, item):
            return data

        def open(self, item):
            import io
            return io.BytesIO(data)

    return _InMemory(), digest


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
            matches = dd.find_similar(text, limit=5)
    except Exception as exc:
        log.warning("dedup lookup failed, scanning normally: %s", exc)
        return None

    # The library's own constants, not string literals -- its tiers are
    # hyphenated ("same-content"), and a literal with an underscore matched
    # nothing while looking perfectly correct.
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
        source, digest = _as_source(text, name="scan.txt")
        with _lock:
            dd.add_source(source)
        with _side_conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO verdicts (file_id, types, message, ts) "
                "VALUES (?, ?, ?, strftime('%s','now'))",
                (digest, json.dumps(types), message))
    except Exception as exc:
        # A cache that cannot write must not fail the scan that produced the
        # answer -- the caller already has a correct result in hand.
        log.warning("dedup remember failed (scan result unaffected): %s", exc)
