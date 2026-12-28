"""Text out of documents that are not text: Office, PDF, images, mail.

The scanner reads text. A `.docx` is a zip, a `.pdf` is a binary container
and a scanned invoice is a picture of words -- none of them survive a UTF-8
decode, so before this module they were skipped, and a folder of contracts
came back "clean" because nothing in it could be read.

Apache Tika does the reading, in its own container. It is Java, so it cannot
be embedded in a pip-installed agent; it lives next to the control plane
instead, and the agent uploads the file bytes for extraction here. That is a
real change in posture and it is stated plainly in the docs: for these
formats the document itself leaves the machine, where a source scan only
ever sent text the agent had already decoded.

OCR is the expensive half. Images always go through it -- a picture has no
text layer to find. PDFs are asked for their embedded text first and only
re-read with OCR when that comes back empty, because Tika's own guidance is
that any OCR strategy other than `no_ocr` is dramatically slower, and most
PDFs in a repository are born digital.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import httpx

from control_plane.core.config import settings

log = logging.getLogger("jarvis.extract")

# Suffixes worth handing to Tika. Everything here is a container format that
# holds text; anything that does not (executables, archives, audio, video,
# fonts) is skipped before it is ever read.
OFFICE_SUFFIXES = frozenset({
    ".docx", ".doc", ".docm", ".dotx",
    ".xlsx", ".xls", ".xlsm", ".xltx",
    ".pptx", ".ppt", ".pptm", ".potx",
    ".odt", ".ods", ".odp", ".rtf",
    ".pages", ".numbers", ".key",
})
PDF_SUFFIXES = frozenset({".pdf"})
IMAGE_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp",
})
MAIL_SUFFIXES = frozenset({".eml", ".msg"})

EXTRACT_SUFFIXES = (OFFICE_SUFFIXES | PDF_SUFFIXES | IMAGE_SUFFIXES
                    | MAIL_SUFFIXES)

# Past this a document is not worth the extraction time; the agent refuses to
# upload one this large and the server refuses it again, because a limit only
# the client enforces is not a limit.
MAX_EXTRACT_BYTES = 25_000_000

# A PDF whose text layer yields less than this is treated as a scan and
# re-read with OCR. Deliberately small: a cover page of boilerplate is still
# "no real text", and the cost of being wrong is one extra extraction.
_EMPTY_TEXT_CHARS = 48


@dataclass(frozen=True)
class Extracted:
    """What came out of one document."""
    text: str
    ocr: bool = False          # OCR produced this, not an embedded text layer
    note: str = ""             # why there is no text, when there is none

    @property
    def ok(self) -> bool:
        return bool(self.text.strip())


def wants_extraction(path: str) -> bool:
    """True when this path needs Tika rather than a UTF-8 decode."""
    name = path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower()
    dot = name.rfind(".")
    return dot > 0 and name[dot:] in EXTRACT_SUFFIXES


def _suffix(path: str) -> str:
    name = path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower()
    dot = name.rfind(".")
    return name[dot:] if dot > 0 else ""


def _headers(filename: str, *, ocr_strategy: str) -> dict[str, str]:
    # The filename is what lets Tika pick a parser without us guessing a MIME
    # type. Quotes are stripped rather than escaped: a header value that
    # breaks mid-way is worse than a slightly wrong filename.
    safe = filename.rsplit("/", 1)[-1].replace('"', "").replace("\r", "").replace("\n", "")
    h = {
        "Accept": "text/plain",
        "Content-Disposition": f'attachment; filename="{safe}"',
        "X-Tika-OCRLanguage": settings.tika_ocr_languages,
    }
    if ocr_strategy:
        # Case-sensitive in Tika: a lowercasing proxy in front of it silently
        # drops the setting (TIKA-3320).
        h["X-Tika-PDFOcrStrategy"] = ocr_strategy
    return h


async def _put(client: httpx.AsyncClient, filename: str, data: bytes,
               *, ocr_strategy: str) -> str:
    r = await client.put(f"{settings.tika_url.rstrip('/')}/tika",
                         content=data,
                         headers=_headers(filename, ocr_strategy=ocr_strategy))
    r.raise_for_status()
    return r.text or ""


def _why(exc: Exception) -> str:
    """A reason a person reading a report can act on.

    This note is shown next to a file in the scan report. "unreadable
    (HTTPStatusError)" names the class of the Python object that failed,
    which tells the reader nothing about their document and nothing about
    what to do next.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 422:
            return "unreadable: the file is corrupt or not the format its name claims"
        if code == 413:
            return "unreadable: too large for the extractor"
        if code >= 500:
            return "unreadable: the extractor failed on this file"
        return f"unreadable: the extractor refused it (HTTP {code})"
    if isinstance(exc, httpx.TimeoutException):
        return "unreadable: extraction timed out"
    if isinstance(exc, httpx.ConnectError):
        return "unreadable: the extractor could not be reached"
    return "unreadable: extraction failed"


async def extract(filename: str, data: bytes,
                  client: httpx.AsyncClient | None = None) -> Extracted:
    """The document's text, or an `Extracted` saying why there is none.

    Never raises: an extraction that fails has to leave the rest of the scan
    running, and the report says the file was unreadable rather than
    pretending it was clean.
    """
    if not settings.tika_url:
        return Extracted("", note="extraction is not configured")
    if len(data) > MAX_EXTRACT_BYTES:
        return Extracted("", note=f"larger than {MAX_EXTRACT_BYTES // 1_000_000} MB")

    suffix = _suffix(filename)
    is_image = suffix in IMAGE_SUFFIXES
    is_pdf = suffix in PDF_SUFFIXES
    mode = settings.tika_ocr        # auto | always | off

    if is_image and mode == "off":
        return Extracted("", note="OCR is switched off")

    owned = client is None
    client = client or httpx.AsyncClient(timeout=settings.tika_timeout)
    try:
        # First pass. For a PDF that means "give me the text layer" unless
        # OCR was explicitly demanded; for everything else the strategy
        # header is irrelevant and Tika picks the parser itself.
        first = "ocr_and_text" if (is_pdf and mode == "always") else (
            "no_ocr" if is_pdf else "")
        try:
            text = await _put(client, filename, data, ocr_strategy=first)
        except httpx.HTTPError as exc:
            log.info("tika could not read %s: %s", filename, type(exc).__name__)
            return Extracted("", note=_why(exc))

        if text.strip():
            return Extracted(text, ocr=is_image or first == "ocr_and_text")

        # Nothing came back. A PDF with no text layer is a scan: read it
        # again, this time through OCR. Any other format is simply empty.
        if is_pdf and mode == "auto" and len(text.strip()) < _EMPTY_TEXT_CHARS:
            try:
                text = await _put(client, filename, data,
                                  ocr_strategy="ocr_and_text")
            except httpx.HTTPError as exc:
                return Extracted("", note=f"OCR failed: {_why(exc)}")
            if text.strip():
                return Extracted(text, ocr=True)

        return Extracted("", note="no text found")
    finally:
        if owned:
            await client.aclose()


async def extract_many(files: list[tuple[str, bytes]]) -> list[Extracted]:
    """Extract a batch, a few at a time.

    Bounded because Tika forks a JVM per document: twenty at once does not
    finish sooner, it just runs the container out of memory.
    """
    if not files:
        return []
    sem = asyncio.Semaphore(max(1, settings.tika_concurrency))

    async with httpx.AsyncClient(timeout=settings.tika_timeout) as client:
        async def one(name: str, data: bytes) -> Extracted:
            async with sem:
                return await extract(name, data, client)

        return list(await asyncio.gather(*(one(n, d) for n, d in files)))


async def healthy() -> bool:
    """Whether Tika is answering, for the health endpoint."""
    if not settings.tika_url:
        return False
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(f"{settings.tika_url.rstrip('/')}/tika")
            return r.status_code < 500
    except httpx.HTTPError:
        return False
