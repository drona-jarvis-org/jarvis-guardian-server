"""The duplicate-scan cache: what it answers, and what it must never keep."""
import json

import pytest

from app.services import dedup_cache


def _has_plaintext_api() -> bool:
    """Does the installed jarvis-dedup expose the plain-text path?

    The cache needs Deduper.add_text and its read-only twin check. On an
    older release it reports itself off by design, so the tests that
    exercise a working cache have nothing to assert.
    """
    try:
        import jarvis_dedup
    except ImportError:
        return False
    return all(hasattr(jarvis_dedup.Deduper, n)
               for n in ("add_text", "check", "save"))


_needs_plaintext_api = pytest.mark.skipif(
    not _has_plaintext_api(),
    reason="jarvis-dedup lacks add_text / tier constants; cache is off by design",
)


BIG = ("Patient discharge summary. " * 60) + "PAN ABCDE1234F, email a@b.com."
SMALL = "PAN ABCDE1234F"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(dedup_cache.settings, "dedup_cache_dir", str(tmp_path))
    monkeypatch.setattr(dedup_cache.settings, "dedup_cache_enabled", True)
    dedup_cache._deduper = None
    dedup_cache._unavailable = None
    yield
    dedup_cache._deduper = None
    dedup_cache._unavailable = None


def test_short_text_never_touches_the_cache():
    """Below 1000 chars the pipeline is already fast, and a near-duplicate
    judgement on a sentence is not worth making."""
    assert len(SMALL) < dedup_cache.MIN_CHARS
    assert dedup_cache.enabled(SMALL) is False


def test_the_cache_is_optional(monkeypatch):
    """A scanner that refused to start because a cache was missing would be
    a worse scanner."""
    monkeypatch.setattr(dedup_cache, "_get_deduper", lambda: None)
    assert dedup_cache.enabled(BIG) is False
    assert dedup_cache.lookup(BIG) is None
    dedup_cache.remember(BIG, [{"type": "in_pan", "value": "ABCDE1234F"}])  # no raise


def test_disabled_by_config(monkeypatch):
    monkeypatch.setattr(dedup_cache.settings, "dedup_cache_enabled", False)
    assert dedup_cache.enabled(BIG) is False


def test_remember_stores_types_but_never_values(monkeypatch):
    """The whole privacy claim in one test: if a detected value can be read
    back out of the cache, the cache is a second copy of the data."""
    stored = {}

    class _FakeDeduper:
        def add_text(self, key, text, *, name=None, size=None):
            stored["indexed"] = True
            return key

        def save(self):
            stored["saved"] = True

    monkeypatch.setattr(dedup_cache, "_get_deduper", lambda: _FakeDeduper())
    findings = [{"type": "in_pan", "value": "ABCDE1234F"},
                {"type": "email_address", "value": "priya@example.com"},
                {"type": "in_pan", "value": "ZYXPV9876A"}]
    dedup_cache.remember(BIG, findings)

    with dedup_cache._side_conn() as conn:
        rows = conn.execute("SELECT types, message FROM verdicts").fetchall()
    assert rows, "nothing was written"
    blob = json.dumps(rows)
    for secret in ("ABCDE1234F", "priya@example.com", "ZYXPV9876A"):
        assert secret not in blob, f"{secret} leaked into the cache"
    assert sorted(json.loads(rows[0][0])) == ["email_address", "in_pan"]


def test_the_document_text_is_not_stored_either(monkeypatch):
    class _FakeDeduper:
        def add_text(self, key, text, *, name=None, size=None):
            return key

        def save(self):
            pass

    monkeypatch.setattr(dedup_cache, "_get_deduper", lambda: _FakeDeduper())
    dedup_cache.remember(BIG, [{"type": "in_pan", "value": "ABCDE1234F"}])
    raw = dedup_cache._side_db().read_bytes()
    assert b"Patient discharge summary" not in raw


@_needs_plaintext_api
def test_only_exact_tiers_answer_from_cache(monkeypatch):
    """A near-duplicate is a DIFFERENT document -- the usual difference
    between two copies of a form is the person named on it, so answering a
    near-miss would report the wrong person's data."""
    class _M:
        def __init__(self, tier):
            self.tier = tier
            self.file_id = "whatever"
            self.similarity = 0.96

    class _FakeDeduper:
        def check(self, text, limit=None):
            return [_M("near-duplicate")]

    monkeypatch.setattr(dedup_cache, "_get_deduper", lambda: _FakeDeduper())
    assert dedup_cache.lookup(BIG) is None


def test_a_lookup_failure_falls_back_to_scanning(monkeypatch):
    """The cache is an optimisation. It must never be able to fail a scan."""
    class _Boom:
        def check(self, text, limit=None):
            raise RuntimeError("store corrupt")

    monkeypatch.setattr(dedup_cache, "_get_deduper", lambda: _Boom())
    assert dedup_cache.lookup(BIG) is None


def test_a_remember_failure_does_not_lose_the_scan(monkeypatch):
    class _Boom:
        def add_text(self, key, text, *, name=None, size=None):
            raise RuntimeError("disk full")

        def save(self):
            pass

    monkeypatch.setattr(dedup_cache, "_get_deduper", lambda: _Boom())
    dedup_cache.remember(BIG, [{"type": "in_pan", "value": "X"}])  # must not raise


# ── Against the real library, not a fake ────────────────────────────────────
# The tests above pin the contract with stubs. These exercise jarvis-dedup
# itself, because the thing most likely to break is the assumption that
# add_source indexes in-memory bytes and find_similar then recognises them.

# The cache needs the library's plain-text path (Deduper.add_text) and its
# tier constants at the package root. On an older jarvis-dedup the cache
# reports itself off by design, so these have nothing to exercise.


@_needs_plaintext_api
def test_a_document_is_recognised_on_its_second_submission():
    findings = [{"type": "in_pan", "value": "ABCDE1234F"},
                {"type": "email_address", "value": "priya@example.com"}]
    assert dedup_cache.lookup(BIG) is None, "corpus should start empty"

    dedup_cache.remember(BIG, findings)

    hit = dedup_cache.lookup(BIG)
    assert hit is not None, "the same document was not recognised"
    from jarvis_dedup.api import IDENTICAL, SAME_CONTENT
    assert hit.tier in (IDENTICAL, SAME_CONTENT)
    assert sorted(hit.types) == ["email_address", "in_pan"]
    assert "2 finding(s)" in hit.message


@_needs_plaintext_api
def test_a_different_document_is_not_a_hit():
    dedup_cache.remember(BIG, [{"type": "in_pan", "value": "ABCDE1234F"}])
    other = ("Quarterly revenue commentary. " * 60) + "No personal data here."
    assert dedup_cache.lookup(other) is None


@_needs_plaintext_api
def test_indexing_writes_no_document_text_to_disk(tmp_path):
    """add_text must not spool the document through a temp file, and must
    not persist the text itself. If the library ever changed, this catches
    it -- the cache's privacy claim rests on it."""
    dedup_cache.remember(BIG, [{"type": "in_pan", "value": "ABCDE1234F"}])
    needle = b"Patient discharge summary"
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert needle not in p.read_bytes(), f"document text found in {p.name}"


@_needs_plaintext_api
def test_a_clean_document_caches_its_clean_verdict():
    """'Nothing found' is worth caching too -- re-scanning a known-clean
    export through seven models buys nothing."""
    clean = "Quarterly revenue commentary with no personal data. " * 30
    dedup_cache.remember(clean, [])
    hit = dedup_cache.lookup(clean)
    assert hit is not None
    assert hit.types == []
    assert hit.message == "no sensitive data found"


def test_the_store_dsn_is_always_absolute(monkeypatch, tmp_path):
    """A relative cache dir produced sqlite:///data/... which strips to
    /data -- an absolute path at the filesystem root. In the container that
    is a permission error and the cache turns itself off silently, which is
    how it reached a deployment before anyone noticed."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dedup_cache.settings, "dedup_cache_dir", "data/dedup")
    resolved = dedup_cache._cache_dir()
    assert resolved.is_absolute()
    assert resolved == tmp_path / "data" / "dedup"
    dsn = f"sqlite://{resolved / 'fingerprints.sqlite3'}"
    assert dsn.startswith("sqlite:///")       # three slashes, not two
    assert not dsn.startswith("sqlite:////")  # and not four
    # the library's own rule: strip "sqlite://", what is left must be the path
    assert dsn[len("sqlite://"):] == str(resolved / "fingerprints.sqlite3")


# ── The corpus has to outlive the process ───────────────────────────────────
# jarvis-dedup's add_text upserts into the fingerprint store and does NOT
# commit: only add_folder, add_files and close() call store.save(). A server
# never calls close(), so the rows sat in the backend connection's open
# transaction -- visible to that same connection, and to nothing else, ever.
# Every test above passed throughout, because they all run in one process on
# one connection. These are the ones that do not.

def test_remember_commits_after_indexing(monkeypatch):
    """add_text then save, in that order, under the same lock."""
    calls = []

    class _FakeDeduper:
        def add_text(self, key, text, *, name=None, size=None):
            calls.append("add_text")
            return key

        def save(self):
            calls.append("save")

    monkeypatch.setattr(dedup_cache, "_get_deduper", lambda: _FakeDeduper())
    dedup_cache.remember(BIG, [{"type": "in_pan", "value": "ABCDE1234F"}])
    assert calls == ["add_text", "save"]


def test_a_library_that_cannot_commit_turns_the_cache_off(monkeypatch):
    """A cache whose corpus never reaches disk is worse than no cache: it
    holds the store's write lock and forgets everything on restart. Report
    off, the same as for a library too old to have add_text."""
    import jarvis_dedup

    class _NoSave:
        add_text = jarvis_dedup.Deduper.add_text
        check = jarvis_dedup.Deduper.check

    monkeypatch.setattr(jarvis_dedup, "Deduper", _NoSave)
    assert dedup_cache._get_deduper() is None
    assert dedup_cache.enabled(BIG) is False


@_needs_plaintext_api
def test_the_fingerprint_reaches_disk_not_just_the_connection(tmp_path):
    """The bug in one assertion: a SECOND connection must see the row.

    Observed in deployment as 6 rows in the verdicts table against 0 in the
    fingerprint store -- the side store commits (short `with conn:` blocks),
    the corpus did not, so the cache could never answer anything learned
    before the last restart.
    """
    import sqlite3 as _sqlite3

    dedup_cache.remember(BIG, [{"type": "in_pan", "value": "ABCDE1234F"}])

    store = dedup_cache._cache_dir() / "fingerprints.sqlite3"
    assert store.exists(), "the store was never created"
    other = _sqlite3.connect(f"file:{store}?mode=ro", uri=True)
    try:
        assert other.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1
    finally:
        other.close()


@_needs_plaintext_api
def test_the_corpus_survives_a_restart():
    """Drop the cached Deduper the way a process restart does, and the
    document must still be recognised."""
    findings = [{"type": "in_pan", "value": "ABCDE1234F"},
                {"type": "email_address", "value": "priya@example.com"}]
    dedup_cache.remember(BIG, findings)

    # What a new process gets: the same directory, a brand new Deduper.
    dedup_cache._deduper = None
    dedup_cache._unavailable = None

    hit = dedup_cache.lookup(BIG)
    assert hit is not None, "the corpus did not survive the restart"
    assert sorted(hit.types) == ["email_address", "in_pan"]


@_needs_plaintext_api
def test_the_store_is_not_left_write_locked():
    """An uncommitted transaction holds SQLite's write lock for the life of
    the process, so anything else touching the same store -- another worker,
    an operator's query -- gets "database is locked"."""
    import sqlite3 as _sqlite3

    dedup_cache.remember(BIG, [{"type": "in_pan", "value": "ABCDE1234F"}])

    store = dedup_cache._cache_dir() / "fingerprints.sqlite3"
    writer = _sqlite3.connect(store, timeout=0.5)
    try:
        writer.execute("CREATE TABLE IF NOT EXISTS _probe (x INTEGER)")
        writer.commit()
    finally:
        writer.execute("DROP TABLE IF EXISTS _probe")
        writer.commit()
        writer.close()
