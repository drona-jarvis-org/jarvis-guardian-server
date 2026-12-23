"""
kev — a decision model served over HTTP, used as the precision adjudicator.

kev-4b is a LoRA adapter plus a pointer head on Qwen3.5-4B-Base (Apache-2.0).
Unlike laya it does not load through `transformers`; it runs as its own
server:

    uv sync --extra serve
    python -m kev.serve --run jaredpalmer/kev-4b        # POST /v1/systemone

so this backend is an HTTP client, not a model adapter. Point it at that
server with `JG_PRECISION_KEV_URL`. `docker-compose.kev.yml` in the repo root
is a ready-made override that runs one next to the engine on a GPU host.

The request schema is the same one laya answers, which is why
`precision/questions.py` builds both: a `state`, a dict of typed `questions`,
and calibrated probabilities back.

WHERE THE TEXT GOES. This backend posts the text being scanned to whatever
`JG_PRECISION_KEV_URL` names. A localhost or Compose-internal URL keeps
`local` mode's no-outbound-call promise intact; OpenRouter's hosted Decisions
API does not, and `backend=auto` will never select a non-local URL for you —
see precision/__init__.py.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from app.core.logging import pipeline_log
from app.pipeline.precision import questions as q

_last_error = ""
_last_ok: bool | None = None


def _record(ok: bool, error: str = "") -> None:
    global _last_ok, _last_error
    _last_ok, _last_error = ok, error


def available(cfg) -> tuple[bool, str]:
    """(usable, detail) — reports the last real call, not the configuration.

    Deliberately does not probe: /health must not fire a model request every
    time it is scraped. Before the first adjudication this says so plainly
    rather than claiming a health it has not observed.
    """
    if not cfg.kev_url:
        return False, "JG_PRECISION_KEV_URL is not set"
    if _last_ok is None:
        return True, f"configured ({cfg.kev_url}), not called yet"
    if _last_ok:
        return True, f"reachable ({cfg.kev_url})"
    return False, f"last call to {cfg.kev_url} failed: {_last_error}"


def _post(url: str, body: dict, timeout: int) -> dict | None:
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:200]
        _record(False, f"HTTP {exc.code}: {detail}")
        pipeline_log.warning("kev precision call failed: HTTP %s %s", exc.code, detail)
    except Exception as exc:
        _record(False, str(exc))
        pipeline_log.warning("kev precision call failed: %s", exc)
    return None


def adjudicate(chunk: str, candidates: list[dict], cfg) -> dict[str, dict]:
    if not cfg.kev_url:
        pipeline_log.warning(
            "precision backend 'kev' selected but JG_PRECISION_KEV_URL is empty "
            "— no adjudication will run")
        return {}
    url = cfg.kev_url.rstrip("/")
    if not url.endswith("/v1/systemone"):
        url = f"{url}/v1/systemone"
    out: dict[str, dict] = {}
    for state, group in q.states_for(chunk, candidates, cfg.window_chars,
                                     cfg.kev_max_chars):
        payload, by_qid = q.build(group)
        body = {"state": state, "questions": payload}
        if cfg.kev_model:
            body["model"] = cfg.kev_model
        result = _post(url, body, cfg.kev_timeout_s)
        if result is None:
            continue
        _record(True)
        out.update(q.read(result.get("answers") or {}, by_qid, cfg.threshold))
    return out


def reset_for_tests() -> None:
    global _last_ok, _last_error
    _last_ok, _last_error = None, ""
