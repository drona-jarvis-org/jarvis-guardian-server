"""Document extraction: what gets sent to Tika, and what comes back.

No Tika here. The HTTP call is stubbed, because what is worth testing is
the policy around it -- which files are offered, what OCR strategy each
one asks for, and what happens when the answer is empty or the server is
down. Those are the decisions; Tika reading a PDF is Tika's problem.
"""
from __future__ import annotations

import asyncio
import base64

import httpx
import pytest

from control_plane.core.config import settings
from control_plane.services import extract

# ── Which files are offered at all ──────────────────────────────────────────

@pytest.mark.parametrize("name", [
    "contract.pdf", "Q3.xlsx", "notes.docx", "deck.pptx", "scan.PNG",
    "photo.jpeg", "letter.rtf", "sheet.ods", "mail.eml", "x.msg",
])
def test_documents_are_offered_for_extraction(name):
    assert extract.wants_extraction(name)


@pytest.mark.parametrize("name", [
    "main.py", "README.md", "config.yml", "Makefile", "noextension",
    "archive.zip", "app.exe", "clip.mp4", "font.woff2",
])
def test_everything_else_is_not(name):
    assert not extract.wants_extraction(name)


def test_a_dotfile_is_not_mistaken_for_a_suffix():
    """`.pdf` as a whole filename is a dotfile, not a PDF."""
    assert not extract.wants_extraction(".pdf")


def test_the_suffix_is_read_from_the_last_path_segment():
    assert extract.wants_extraction("a.py/b/c.pdf")
    assert not extract.wants_extraction("reports.pdf/main.py")


# ── The call itself ─────────────────────────────────────────────────────────

class _FakeResponse:
    def __init__(self, text: str, status: int = 200):
        self.text = text
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("boom", request=None, response=None)


class _FakeClient:
    """Records every PUT so a test can assert on the headers Tika saw."""

    def __init__(self, *answers: str, fail: bool = False):
        self.answers = list(answers)
        self.calls: list[dict] = []
        self.fail = fail

    async def put(self, url, content=None, headers=None):
        self.calls.append({"url": url, "headers": headers or {},
                           "bytes": len(content or b"")})
        if self.fail:
            raise httpx.ConnectError("no tika here")
        return _FakeResponse(self.answers.pop(0) if self.answers else "")

    async def aclose(self):
        pass


def _run(coro):
    return asyncio.run(coro)


def test_text_comes_back_from_the_first_pass():
    client = _FakeClient("Aadhaar 4321 8765 2109")
    got = _run(extract.extract("notes.docx", b"PK\x03\x04", client))
    assert got.ok and "Aadhaar" in got.text
    assert not got.ocr
    assert len(client.calls) == 1


def test_a_pdf_asks_for_its_text_layer_first():
    """Tika's own guidance: any strategy but no_ocr is dramatically slower,
    and most PDFs in a repository are born digital."""
    client = _FakeClient("real text in here, plenty of it")
    _run(extract.extract("spec.pdf", b"%PDF-1.7", client))
    assert client.calls[0]["headers"]["X-Tika-PDFOcrStrategy"] == "no_ocr"


def test_an_empty_pdf_is_read_again_through_ocr():
    client = _FakeClient("", "SCANNED CONTRACT\nAadhaar 4321 8765 2109")
    got = _run(extract.extract("scan.pdf", b"%PDF-1.7", client))
    assert got.ok and got.ocr
    assert len(client.calls) == 2
    assert client.calls[1]["headers"]["X-Tika-PDFOcrStrategy"] == "ocr_and_text"


def test_a_pdf_with_text_is_never_ocrd():
    client = _FakeClient("a text layer that is long enough to count")
    _run(extract.extract("spec.pdf", b"%PDF", client))
    assert len(client.calls) == 1


def test_an_image_is_ocrd_without_a_pdf_strategy():
    client = _FakeClient("INVOICE 4821")
    got = _run(extract.extract("receipt.png", b"\x89PNG", client))
    assert got.ok and got.ocr
    assert "X-Tika-PDFOcrStrategy" not in client.calls[0]["headers"]


def test_the_filename_is_sent_so_tika_can_pick_a_parser():
    client = _FakeClient("x")
    _run(extract.extract("deep/path/Q3 report.xlsx", b"PK", client))
    cd = client.calls[0]["headers"]["Content-Disposition"]
    assert 'filename="Q3 report.xlsx"' in cd


def test_a_quote_in_the_filename_cannot_break_the_header():
    client = _FakeClient("x")
    _run(extract.extract('we"ird\r\nname.pdf', b"%PDF", client))
    cd = client.calls[0]["headers"]["Content-Disposition"]
    assert "\r" not in cd and "\n" not in cd
    assert cd.count('"') == 2


def test_the_ocr_language_is_passed_through():
    client = _FakeClient("x")
    _run(extract.extract("a.png", b"\x89PNG", client))
    assert client.calls[0]["headers"]["X-Tika-OCRLanguage"] == settings.tika_ocr_languages


# ── When it does not work ───────────────────────────────────────────────────

def test_a_dead_tika_never_raises():
    """One unreadable file must not take the rest of the scan with it."""
    client = _FakeClient(fail=True)
    got = _run(extract.extract("a.pdf", b"%PDF", client))
    assert not got.ok
    assert "unreadable" in got.note


def test_an_oversize_document_is_refused_without_a_call():
    client = _FakeClient("never reached")
    big = b"x" * (extract.MAX_EXTRACT_BYTES + 1)
    got = _run(extract.extract("huge.pdf", big, client))
    assert not got.ok and "MB" in got.note
    assert client.calls == []


def test_nothing_is_tried_when_extraction_is_switched_off(monkeypatch):
    monkeypatch.setattr(settings, "tika_url", "")
    got = _run(extract.extract("a.pdf", b"%PDF"))
    assert not got.ok and "not configured" in got.note


def test_an_empty_answer_is_reported_as_no_text_not_as_clean():
    """The difference that matters: a file we could not read is not a file
    with nothing in it."""
    client = _FakeClient("", "")
    got = _run(extract.extract("blank.pdf", b"%PDF", client))
    assert not got.ok
    assert got.note == "no text found"


def test_ocr_can_be_switched_off_for_images(monkeypatch):
    monkeypatch.setattr(settings, "tika_ocr", "off")
    client = _FakeClient("should not be asked")
    got = _run(extract.extract("a.png", b"\x89PNG", client))
    assert not got.ok and client.calls == []


def test_ocr_always_skips_the_text_layer_pass(monkeypatch):
    monkeypatch.setattr(settings, "tika_ocr", "always")
    client = _FakeClient("ocr'd on the first try")
    _run(extract.extract("a.pdf", b"%PDF", client))
    assert client.calls[0]["headers"]["X-Tika-PDFOcrStrategy"] == "ocr_and_text"


# ── The batch path through the scan service ─────────────────────────────────

def test_uploaded_documents_are_decoded_and_replaced_with_their_text(monkeypatch):
    from control_plane.services import security_scan_service as svc

    async def fake_many(files):
        return [extract.Extracted(f"text of {name}", ocr=name.endswith(".png"))
                for name, _ in files]

    monkeypatch.setattr(svc.extract, "extract_many", fake_many)
    files = [
        {"path": "a.py", "content": "import os", "encoding": "text"},
        {"path": "b.pdf", "content": base64.b64encode(b"%PDF").decode(),
         "encoding": "base64"},
        {"path": "c.png", "content": base64.b64encode(b"\x89PNG").decode(),
         "encoding": "base64"},
    ]
    out = _run(svc._extract_documents(files))
    assert out[0]["content"] == "import os"          # text is untouched
    assert out[1]["content"] == "text of b.pdf"
    assert out[1]["extracted"] is True and out[1]["ocr"] is False
    assert out[2]["ocr"] is True
    assert all(f["encoding"] == "text" for f in out)


def test_a_corrupt_upload_is_dropped_not_crashed(monkeypatch):
    from control_plane.services import security_scan_service as svc

    async def fake_many(files):
        return [extract.Extracted("never") for _ in files]

    monkeypatch.setattr(svc.extract, "extract_many", fake_many)
    files = [{"path": "bad.pdf", "content": "!!!not base64!!!",
              "encoding": "base64"}]
    out = _run(svc._extract_documents(files))
    assert out[0]["content"] == ""
    assert out[0]["note"] == "corrupt upload"


def test_a_batch_of_only_text_never_calls_tika(monkeypatch):
    from control_plane.services import security_scan_service as svc

    async def boom(files):
        raise AssertionError("Tika should not be involved")

    monkeypatch.setattr(svc.extract, "extract_many", boom)
    files = [{"path": "a.py", "content": "x = 1", "encoding": "text"}]
    assert _run(svc._extract_documents(files)) == files


# ── Extracted text has to reach the detectors ───────────────────────────────

def test_extracted_text_is_entity_scanned_despite_its_suffix():
    """Regression. Tika turns a .docx into text, and then the suffix gate --
    written to keep people's names out of .ico files -- threw it away. The
    scan reported the document as extracted and clean, which is the worst
    of both: the work was done and the answer was wrong."""
    from scanning import walk

    seen = []

    def detect(text):
        seen.append(text)
        return [{"type": "in_pan", "value": "ABCDE1234F", "start": 0}]

    found = walk.scan_text("docs/onboarding.docx", "PAN: ABCDE1234F",
                           detect_entities=detect, extracted=True)
    assert seen, "the extracted text never reached entity detection"
    assert [f["type"] for f in found] == ["in_pan"]


def test_an_unextracted_binary_suffix_is_still_gated():
    """The gate itself stays: a name found in an .ico is a false positive by
    construction, and nothing extracted it."""
    from scanning import walk

    found = walk.scan_text("img/logo.ico", "Priya Sharma",
                           detect_entities=lambda t: [
                               {"type": "person", "value": "Priya", "start": 0}],
                           extracted=False)
    assert found == []


def test_source_files_are_unaffected():
    from scanning import walk

    found = walk.scan_text("src/app.py", "email = 'a@example.com'",
                           detect_entities=lambda t: [
                               {"type": "email_address", "value": "a@example.com",
                                "start": 0}])
    assert [f["type"] for f in found] == ["email_address"]


# ── a file detection never examined is not a clean file ─────────────────────
# Found end to end: the first scan after a restart hit a cold engine, every
# detect_entities call raised, scan_text logged a warning and returned the
# secrets, and the report published "No sensitive data found" over a folder
# of PAN and Aadhaar numbers. Re-running it warm found eleven.

def test_scan_text_reports_a_detection_failure_to_a_caller_that_asks():
    from scanning import walk

    seen = []

    def boom(_text):
        raise RuntimeError("engine is cold")

    out = walk.scan_text("notes.txt", "Ravi Menon, PAN ABCDE1234F",
                         detect_entities=boom,
                         on_detect_error=lambda rel, exc: seen.append((rel, type(exc))))
    assert seen == [("notes.txt", RuntimeError)]
    assert out == []  # no secrets in that text, and no invented entities


def test_scan_text_without_a_callback_still_swallows_it():
    """A local CLI wants the secrets it did find, not a traceback."""
    from scanning import walk

    def boom(_text):
        raise RuntimeError("engine is cold")

    aws = "AKIA" + "IOSFODNN7EXAMPLE"
    out = walk.scan_text("conf.py", f'key = "{aws}"', detect_entities=boom)
    assert [f["kind"] for f in out] == ["secret"]


def test_a_file_detection_failed_on_is_not_counted_as_scanned(monkeypatch):
    """The inventory is what the report calls clean. It must not include a
    file the engine never looked at."""
    import asyncio

    from control_plane.services import security_scan_service as svc

    captured = {}

    async def fake_add_findings(_scan, findings):
        return len(findings)

    async def fake_add_files(_scan, inventory):
        captured["inv"] = inventory

    async def fake_bump(_scan, **kw):
        captured["bump"] = kw

    monkeypatch.setattr(svc.secscan_repo, "add_findings", fake_add_findings)
    monkeypatch.setattr(svc.secscan_repo, "add_files", fake_add_files)
    monkeypatch.setattr(svc.secscan_repo, "bump_progress", fake_bump)
    monkeypatch.setattr(svc.scan_support, "classify", lambda t: ("high", "pii"))

    def boom(_text):
        raise RuntimeError("engine is cold")

    out = asyncio.run(svc.ingest_batch(
        "scan_x",
        [{"path": "finance/clients.csv", "content": "Ravi Menon ABCDE1234F"}],
        detect_entities=boom, workers=1))

    row = captured["inv"][0]
    assert row["readable"] is False
    assert "detection unavailable" in row["note"]
    assert out["files"] == 0 and out["skipped"] == 1


def test_the_detector_raises_rather_than_returning_an_empty_list(monkeypatch):
    """[] means "nothing in this file". An unreachable engine is not that.

    This is what actually produced the false clean: the callback added for
    it could never fire, because nothing below ever raised.
    """
    import pytest

    from control_plane.services import scan_support

    def boom(_text):
        raise ConnectionError("engine is cold")

    monkeypatch.setattr(scan_support.guard_client, "sensitivity_scan", boom)
    with pytest.raises(scan_support.DetectionUnavailable):
        scan_support.detect_entities("Ravi Menon, PAN ABCDE1234F")


def test_an_unreachable_engine_still_reports_secrets():
    """Degrading the scan was the right instinct; it just has to say so."""
    from control_plane.services import scan_support
    from scanning import walk

    def boom(_text):
        raise scan_support.DetectionUnavailable("cold")

    aws = "AKIA" + "IOSFODNN7EXAMPLE"
    marked = []
    out = walk.scan_text("conf.py", f'key = "{aws}"',
                         detect_entities=boom,
                         on_detect_error=lambda r, e: marked.append(r))
    assert [f["kind"] for f in out] == ["secret"]
    assert marked == ["conf.py"]


def test_a_folder_walk_does_not_count_unexaminable_files_as_scanned(tmp_path):
    """The same hole on the folder-walk path the repo scanner uses."""
    from scanning import walk

    (tmp_path / "notes.txt").write_text("Ravi Menon, PAN ABCDE1234F")

    def boom(_text):
        raise ConnectionError("engine is cold")

    _findings, prog = walk.scan_project(tmp_path, detect_entities=boom)
    assert prog.files_scanned == 0
    assert prog.files_skipped == 1
    assert any("not scanned" in e for e in prog.errors)


def test_a_refused_engine_call_is_not_a_clean_verdict(monkeypatch):
    """The client reports a refusal as an envelope, not an exception, and a
    refused call has no "entities" key. Reading entities off it gives [],
    which is the same answer as "nothing in this file".

    This is what actually happened: the engine answered 401 on stale
    service credentials for every file, and the scan reported clean.
    """
    import pytest

    from control_plane.services import scan_support

    refusal = {"ok": False, "error": "detection engine HTTP 401: invalid credentials"}
    monkeypatch.setattr(scan_support.guard_client, "sensitivity_scan",
                        lambda _t: refusal)
    with pytest.raises(scan_support.DetectionUnavailable, match="401"):
        scan_support.detect_entities("Ravi Menon, PAN ABCDE1234F")


def test_a_genuinely_empty_result_is_still_a_clean_file():
    """The opposite mistake would be just as bad: an engine that answers
    properly and finds nothing must not be reported as a failure."""
    import types

    from control_plane.services import scan_support
    fake = types.SimpleNamespace(sensitivity_scan=lambda _t: {"ok": True, "entities": []})
    scan_support.guard_client, real = fake, scan_support.guard_client
    try:
        assert scan_support.detect_entities("nothing of interest here") == []
    finally:
        scan_support.guard_client = real


# ── the note is read by a person, not a debugger ────────────────────────────

def test_the_unreadable_note_says_something_actionable():
    import httpx

    from control_plane.services.extract import _why

    req = httpx.Request("PUT", "http://tika:9998/tika")

    corrupt = httpx.HTTPStatusError(
        "", request=req, response=httpx.Response(422, request=req))
    assert "corrupt" in _why(corrupt)
    assert "HTTPStatusError" not in _why(corrupt)

    assert "too large" in _why(httpx.HTTPStatusError(
        "", request=req, response=httpx.Response(413, request=req)))
    assert "timed out" in _why(httpx.TimeoutException("", request=req))
    assert "could not be reached" in _why(httpx.ConnectError("", request=req))


def test_an_unknown_failure_still_gets_a_plain_note():
    from control_plane.services.extract import _why

    note = _why(RuntimeError("something odd"))
    assert note == "unreadable: extraction failed"
