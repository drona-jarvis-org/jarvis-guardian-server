"""Split input text into bounded chunks before it hits any model — mirrors
the fixed-size, whitespace-aware chunking the client used to do itself."""
from __future__ import annotations


def chunk_text(text: str, chunk_chars: int) -> list[str]:
    if not text:
        return []
    if len(text) <= chunk_chars:
        return [text]
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + chunk_chars, n)
        if end < n:
            # Prefer to cut on whitespace so we don't split a word/entity in half.
            cut = text.rfind(" ", start, end)
            if cut == -1 or cut <= start:
                cut = end
            else:
                cut += 1
        else:
            cut = end
        chunks.append(text[start:cut])
        start = cut
    return chunks
