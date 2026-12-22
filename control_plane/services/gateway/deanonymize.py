"""
Response-path de-anonymisation — restore original PII values in the model's
reply before it reaches the user's screen.

The model only ever saw anonymised pseudonyms ("Aman Kapoor"); its reply
naturally repeats them. The gateway swaps them back to the originals on the
way to the user, so the person reads their own real data while the wire to
the provider never carried it.

Why this must be SSE-aware
──────────────────────────
Anthropic streams a reply as Server-Sent Events, ONE TOKEN PER EVENT:

    event: content_block_delta
    data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Aman"}}

    event: content_block_delta
    data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":" Kap"}}

So a pseudonym like "Aman Kapoor" never appears as one contiguous run of
bytes on the wire — JSON + SSE framing sits between every token. A naive
substring replace over the raw stream therefore matches nothing. The
SSEDeanonymizer reassembles the text-delta content across events, runs the
anon→original replacement on the reassembled text, and re-emits valid
content_block_delta events carrying the restored text. Non-text events
(message_start, tool-use input_json_delta, ping, usage, stops) pass through
untouched.

A streaming-safe replacer holds back only the shortest suffix that could
still be the start of a pseudonym, so a value split across events (or network
chunks) is still caught, while output stays streaming.
"""
from __future__ import annotations

import codecs
import json


class _Replacer:
    """Longest-first anon→original substitution with occurrence counting."""

    def __init__(self, reverse_map: dict[str, str]):
        self._subs: list[tuple[str, str]] = sorted(
            ((a, o) for a, o in reverse_map.items() if a and a != o),
            key=lambda kv: len(kv[0]), reverse=True,
        )
        self._longest = max((len(a) for a, _ in self._subs), default=0)
        self.hits: dict[str, int] = {}

    @property
    def active(self) -> bool:
        return bool(self._subs)

    def replace(self, text: str) -> str:
        for anon, orig in self._subs:
            if anon in text:
                self.hits[anon] = self.hits.get(anon, 0) + text.count(anon)
                text = text.replace(anon, orig)
        return text

    def safe_split(self, buf: str) -> tuple[str, str]:
        """Split `buf` into (emit_now, hold). `hold` is the longest suffix of
        buf that is a proper prefix of some pseudonym — it might be the start
        of a value whose remainder hasn't streamed yet, so we keep it back.

        Callers want `replace_and_split`, not this. Splitting raw text cuts
        through pseudonyms that are already complete; see that method.
        """
        if not self._subs:
            return buf, ""
        limit = min(len(buf), self._longest - 1)
        hold = 0
        for k in range(limit, 0, -1):
            suf = buf[-k:]
            if any(len(a) > k and a.startswith(suf) for a, _ in self._subs):
                hold = k
                break
        return buf[:len(buf) - hold], buf[len(buf) - hold:]

    def replace_and_split(self, buf: str) -> tuple[str, str]:
        """Restore every COMPLETE pseudonym in `buf`, then hold back only a
        genuinely partial one at the end. Returns (emit_now, hold).

        The order matters, and getting it wrong silently destroys the value.
        A pseudonym is `<type>random<type>`, so its closing tag is also a
        prefix of itself: splitting first, on a buffer that ends with a
        complete pseudonym, holds that closing tag back and emits
        `<type>random` on its own. The two halves are then never adjacent
        again, the replace never matches, and the reader sees raw pseudonym
        text instead of their own data.

        It survived testing because a buffer only lands exactly on that
        boundary when a chunk ends there — rare with large deltas, routine
        with the one- and two-character deltas real providers stream.
        """
        text = self.replace(buf)
        return self.safe_split(text)


class SSEDeanonymizer:
    """Stream transformer for Anthropic `text/event-stream` responses."""

    def __init__(self, reverse_map: dict[str, str]):
        self._r = _Replacer(reverse_map)
        self._dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._raw = ""          # buffered text, split into SSE events on \n\n
        self._pending = ""      # reassembled text-delta content not yet safe to emit
        self._index = 0         # current content block index

    @property
    def active(self) -> bool:
        return self._r.active

    @property
    def hits(self) -> dict[str, int]:
        return self._r.hits

    def _text_delta_event(self, text: str) -> str:
        if not text:
            return ""
        payload = {"type": "content_block_delta", "index": self._index,
                   "delta": {"type": "text_delta", "text": text}}
        return f"event: content_block_delta\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    def _drain(self) -> str:
        emit, self._pending = self._r.replace_and_split(self._pending)
        return self._text_delta_event(emit) if emit else ""

    def _flush_pending(self) -> str:
        if not self._pending:
            return ""
        out = self._r.replace(self._pending)
        self._pending = ""
        return self._text_delta_event(out)

    def _process_event(self, evt: str) -> str:
        data = None
        for line in evt.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                break
        obj = None
        if data and data != "[DONE]":
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                obj = None
        etype = obj.get("type") if isinstance(obj, dict) else None

        if etype == "content_block_start":
            flushed = self._flush_pending()
            self._index = obj.get("index", self._index)
            return flushed + evt
        if (etype == "content_block_delta" and isinstance(obj.get("delta"), dict)
                and obj["delta"].get("type") == "text_delta"):
            self._index = obj.get("index", self._index)
            self._pending += obj["delta"].get("text", "")
            return self._drain()                     # drop original delta, emit our re-chunked one
        if etype == "content_block_stop":
            return self._flush_pending() + evt
        return evt                                    # everything else passes through

    def feed(self, chunk: bytes) -> bytes:
        self._raw += self._dec.decode(chunk)
        out: list[str] = []
        while "\n\n" in self._raw:
            evt, self._raw = self._raw.split("\n\n", 1)
            out.append(self._process_event(evt + "\n\n"))
        return "".join(out).encode("utf-8")

    def flush(self) -> bytes:
        self._raw += self._dec.decode(b"", final=True)
        out: list[str] = []
        if self._raw.strip():
            out.append(self._process_event(self._raw))
            self._raw = ""
        out.append(self._flush_pending())
        return "".join(out).encode("utf-8")


def deanonymize_json_bytes(raw: bytes, reverse_map: dict[str, str]) -> tuple[bytes, dict[str, int]]:
    """Non-streaming path: replace pseudonyms in every string field of a JSON
    body. Returns (bytes, hits). On invalid JSON, returns the input unchanged."""
    r = _Replacer(reverse_map)
    if not r.active:
        return raw, {}
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return raw, {}

    def walk(v):
        if isinstance(v, str):
            return r.replace(v)
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v

    return json.dumps(walk(obj), ensure_ascii=False).encode("utf-8"), r.hits


class OpenAISSEDeanonymizer:
    """The same job for an OpenAI-compatible `text/event-stream` reply.

    The framing differs from Anthropic's, so it needs its own reader, but the
    reason is identical: the stream carries one fragment of text per event,

        data: {"choices":[{"index":0,"delta":{"content":"Aman"}}]}

        data: {"choices":[{"index":0,"delta":{"content":" Kap"}}]}

        data: [DONE]

    so a pseudonym is never a contiguous run of bytes and a naive replace
    over the raw stream matches nothing.

    Covers OpenAI itself and everything that speaks its chat-completions
    dialect — Azure OpenAI, LiteLLM, vLLM, TGI, Ollama, Together, Groq.

    Each choice index carries its own hold-back buffer. With `n > 1` the
    choices interleave on one stream, and a single shared buffer would splice
    one completion's tail onto another's head.
    """

    def __init__(self, reverse_map: dict[str, str]):
        self._r = _Replacer(reverse_map)
        self._dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._raw = ""
        self._pending: dict[int, str] = {}
        # Last chunk seen per index, reused as the envelope for anything still
        # held back when the stream ends.
        self._template: dict[int, dict] = {}

    @property
    def active(self) -> bool:
        return self._r.active

    @property
    def hits(self) -> dict[str, int]:
        return self._r.hits

    @staticmethod
    def _chunk(obj: dict, index: int, text: str) -> str:
        out = json.loads(json.dumps(obj))        # cheap deep copy
        for choice in out.get("choices") or []:
            if choice.get("index", 0) == index and isinstance(choice.get("delta"), dict):
                choice["delta"]["content"] = text
        return f"data: {json.dumps(out, ensure_ascii=False)}\n\n"

    def _flush_pending(self) -> str:
        out = []
        for index, buf in list(self._pending.items()):
            if not buf:
                continue
            template = self._template.get(index)
            self._pending[index] = ""
            if template is None:
                continue
            out.append(self._chunk(template, index, self._r.replace(buf)))
        return "".join(out)

    def _process_event(self, evt: str) -> str:
        data = None
        for line in evt.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                break
        if data is None:
            return evt
        if data == "[DONE]":
            return self._flush_pending() + evt
        try:
            obj = json.loads(data)
        except json.JSONDecodeError:
            return evt
        choices = obj.get("choices") if isinstance(obj, dict) else None
        if not isinstance(choices, list):
            return evt

        emitted, touched = [], False
        for choice in choices:
            delta = choice.get("delta") if isinstance(choice, dict) else None
            if not isinstance(delta, dict) or not isinstance(delta.get("content"), str):
                continue
            index = choice.get("index", 0)
            touched = True
            self._template[index] = obj
            self._pending[index] = self._pending.get(index, "") + delta["content"]
            emit, self._pending[index] = self._r.replace_and_split(
                self._pending[index])
            # An empty-content chunk is valid and keeps the event count and
            # ordering intact while a possible pseudonym is held back.
            emitted.append(self._chunk(obj, index, emit))
        return "".join(emitted) if touched else evt

    def feed(self, chunk: bytes) -> bytes:
        self._raw += self._dec.decode(chunk)
        out: list[str] = []
        while "\n\n" in self._raw:
            evt, self._raw = self._raw.split("\n\n", 1)
            out.append(self._process_event(evt + "\n\n"))
        return "".join(out).encode("utf-8")

    def flush(self) -> bytes:
        self._raw += self._dec.decode(b"", final=True)
        out: list[str] = []
        if self._raw.strip():
            out.append(self._process_event(self._raw))
            self._raw = ""
        out.append(self._flush_pending())
        return "".join(out).encode("utf-8")
