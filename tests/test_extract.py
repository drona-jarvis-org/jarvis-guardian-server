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
