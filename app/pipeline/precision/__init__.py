"""
Precision control's adjudicator, and how one gets chosen.

Precision control re-examines the candidates the LLM layer did not already
endorse — regex-only, ner-only, regex+ner — and moves each one bucket up or
down. Until now the only thing that could do that was a chat LLM, so the
stage was unavailable in `local` mode: no provider, no adjudication, and no
way for a finding to ever reach `low`. `local` mode detected and never
second-guessed itself.

Four backends now answer the same question, behind one call:

    laya   local decision model, in-process, CPU           no network
    nli    local zero-shot entailment, in-process, CPU     no network
    kev    kev-4b decision model over HTTP                 to JG_PRECISION_KEV_URL
    llm    chat adjudication via LiteLLM/Ollama/Bedrock    to the provider

Every backend obeys one contract, the same one `llm_layer.precision_control`
always had:

    adjudicate(chunk, candidates) -> {value: {"confirmed": bool, "context": str|None}}

A value absent from the result is left exactly where layer agreement put it.
That is what makes a failed or undecided adjudication safe: it is not
evidence either way, so it must not move a bucket.

THE DEFAULT IS kev, AND IT FALLS BACK
-------------------------------------
`precision.backend` ships as `kev`. On the ten-case probe
(scripts/probe_precision.py) kev-v9 is the only backend that scored without
a single wrong reject — it never deleted a real value — where nli rejects
one real value and laya three. That is the property that decides this
choice: a precision check that removes true findings is worse than none.

kev is also the only backend that is not in-process, so the default cannot
be "kev or nothing": an operator who has not stood a kev server up would get
a hard failure on a stage that is supposed to be an improvement. When kev is
not usable `resolve()` falls back to the llm if that layer is enabled (the
provider is already reading every chunk) and to nli otherwise, logging which
one it took. Nothing silently degrades.

AUTO SELECTION, and the one rule it will not break
--------------------------------------------------
`backend: auto` resolves to:

    llm mode                                   -> llm
    a GPU is present and a kev URL is set      -> kev
    a GPU is present and no kev URL is set     -> laya/nli, and says so
    otherwise                                  -> laya, or nli if laya is absent

`auto` NEVER selects a backend that would send the scanned text off the host
in a mode whose contract says it does not. `local` mode promises no outbound
call, and a default that quietly broke that promise would be the same class
of defect as the gateway failing open: the operator reads the mode name, and
the mode name is no longer true. An operator who wants a remote adjudicator
in `local` mode has to name it — `JG_PRECISION_BACKEND=kev` with a remote
URL, or `=llm` — and `/health` reports it from then on.
"""
from __future__ import annotations

from app.core import device
from app.core.logging import pipeline_log
from app.pipeline.precision import (
    kev_backend,
    laya_backend,
    llm_backend,
    nli_backend,
    questions,
)

__all__ = ["adjudicate", "resolve", "status", "questions", "BACKENDS"]

BACKENDS = ("auto", "laya", "nli", "kev", "llm", "none")

# Hosts whose name means "this machine or this Compose network". A kev URL on
# one of these keeps local mode's promise; anything else is a remote call.
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0", "kev", "host.docker.internal")


def _container_default_gateway() -> str | None:
    """The address of THIS host, as seen from inside a bridged container.

    A kev server on the host, reached from a container over the docker
    bridge, is addressed by the gateway's IP -- 172.17.0.1 on a stock
    install, but Docker picks the subnet, so it is not a constant and
    cannot be hard-coded in the list above. By hostname alone that address
    is indistinguishable from a machine across the network, so a genuinely
    local kev was reported as "not local" and `auto` refused to select it.

    Deliberately NOT "any RFC1918 address is local". Another box on the
    same private network is private and is not this host, and getting that
    wrong would silently send scanned text off the machine in the one mode
    whose whole contract is that it does not.
    """
    try:
        with open("/proc/net/route", encoding="ascii") as fh:
            for line in fh.read().splitlines()[1:]:
                parts = line.split()
                # destination 00000000 is the default route; gateway is
                # little-endian hex.
                if len(parts) > 2 and parts[1] == "00000000":
                    raw = int(parts[2], 16)
                    return ".".join(str((raw >> (8 * i)) & 0xFF) for i in range(4))
    except (OSError, ValueError):
        pass
    return None


def _is_local_url(url: str) -> bool:
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    if host in _LOCAL_HOSTS or host.endswith(".localhost"):
        return True
    return bool(host) and host == _container_default_gateway()


def resolve() -> str:
    """The backend actually in use: one of laya, nli, kev, llm, none."""
    from app.core.config import settings
    if not settings.precision_control_enabled:
        return "none"
    cfg = settings.precision
    want = (cfg.backend or "auto").strip().lower()
    if want not in BACKENDS:
        pipeline_log.warning("unknown precision backend %r — expected one of %s; "
                             "using auto", want, ", ".join(BACKENDS))
        want = "auto"
    if want != "auto":
        if want == "kev":
            # kev is the only backend that is not in-process: it answers over
            # HTTP, so "configured" and "usable" are different questions. The
            # default IS kev (it is the only backend measured with zero wrong
            # rejects — see docs/BENCHMARK.md), but a default that hard-fails
            # for every operator who has not stood a kev server up would be a
            # worse default than a slightly weaker one that always answers.
            # So: kev when kev is there, nli when it is not, and a log line
            # either way so the fallback is never silent.
            ok, detail = kev_backend.available(cfg)
            if not ok:
                # Fall back to the llm when that layer is already enabled --
                # the provider is configured and is reading every chunk
                # anyway, so adjudicating with anything weaker would be
                # strange, and it is what `auto` has always done in llm mode.
                # Otherwise nli, which is in-process and always loadable.
                fallback = "llm" if settings.llm_layer_enabled else "nli"
                pipeline_log.info(
                    "precision backend kev is not usable (%s) — falling back to "
                    "%s. Run a kev server (docker-compose.kev.yml) and set "
                    "JG_PRECISION_KEV_URL to use it; set "
                    "JG_PRECISION_BACKEND=%s to silence this.",
                    detail, fallback, fallback)
                return fallback
        return want
    if settings.llm_layer_enabled:
        # llm mode: the provider is already configured and already reading
        # every chunk, so adjudicating with anything else would be stranger
        # than using it.
        return "llm"
    if device.is_gpu():
        if cfg.kev_url and _is_local_url(cfg.kev_url):
            return "kev"
        if cfg.kev_url:
            # A kev URL IS set, but it points off this machine. `local` mode's
            # contract is that the scanned text stays here, so auto will not
            # take it — the operator has to name `kev` explicitly, and then
            # /health reports leaves_host: true from that point on.
            pipeline_log.warning(
                "precision backend: JG_PRECISION_KEV_URL=%s is not local, so "
                "auto will not select it in %s mode — the text being scanned "
                "would leave this host. Set JG_PRECISION_BACKEND=kev to choose "
                "it deliberately.", cfg.kev_url, settings.mode)
        else:
            pipeline_log.info(
                "precision backend: a GPU is available but JG_PRECISION_KEV_URL "
                "is not set, so kev-4b cannot be used — falling back to a "
                "CPU-sized backend. Run a kev server (see docker-compose.kev.yml) "
                "and set that variable to use the GPU for adjudication.")
    # nli, not laya. `auto` preferred laya until its accuracy was actually
    # measured: on the ten-case probe (scripts/probe_precision.py) nli scores
    # 5/10 and wrongly rejects one real value, laya 4/10 and wrongly rejects
    # three. nli also ships with the image, where laya needs an extra install
    # that has to pin transformers (see requirements.txt). Better score, no
    # extra dependency -- there is nothing left for `auto` to prefer laya for.
    # Naming laya explicitly still selects it.
    return "nli"


def downgrades_enabled() -> bool:
    """May the current backend's "no" verdict drop a finding?

    A downgrade lands a candidate in `low`, and finalize drops `low` — so this
    is the question "may this model delete a detection". The chat LLM has
    always been allowed to, and `llm` mode depends on it. The local decision
    backends are not, unless an operator sets `precision.allow_downgrade`
    after measuring one on their own data (scripts/probe_precision.py): both
    of the shipped zero-shot backends were observed rejecting real PII.
    """
    from app.core.config import settings
    return resolve() == "llm" or settings.precision.allow_downgrade


def status() -> dict:
    """What /health reports about this stage.

    `leaves_host` is the field that matters: it is the honest answer to "does
    turning this on mean my text goes somewhere", and it is computed from the
    backend actually resolved, not from the mode name.
    """
    from app.core.config import settings
    backend = resolve()
    cfg = settings.precision
    if backend == "none":
        return {"backend": "none", "usable": None, "leaves_host": False,
                "detail": "precision control is disabled"}
    if backend == "laya":
        ok, detail = laya_backend.available()
        leaves = False
    elif backend == "nli":
        ok, detail = nli_backend.available()
        leaves = False
    elif backend == "kev":
        ok, detail = kev_backend.available(cfg)
        leaves = bool(cfg.kev_url) and not _is_local_url(cfg.kev_url)
    else:
        ok, detail = llm_backend.available(cfg)
        leaves = True
    return {"backend": backend, "usable": ok, "leaves_host": leaves,
            "detail": detail, "threshold": cfg.threshold,
            "can_drop_findings": downgrades_enabled()}


def adjudicate(chunk: str, candidates: list[dict]) -> dict[str, dict]:
    """Adjudicate candidates with whichever backend is in force.

    Never raises: every backend already degrades to an empty result, and an
    empty result means "leave the buckets alone".
    """
    if not candidates:
        return {}
    from app.core.config import settings
    backend = resolve()
    if backend == "none":
        return {}
    cfg = settings.precision
    if backend == "kev" and cfg.kev_url and not _is_local_url(cfg.kev_url) \
            and not settings.llm_layer_enabled:
        # Chosen explicitly (auto would not have), but still worth one line in
        # the log per request: in local mode this is the one configuration
        # where the scanned text leaves the machine.
        pipeline_log.warning(
            "precision backend 'kev' is pointed at %s, which is not local — the "
            "text being scanned leaves this host, which %s mode otherwise does "
            "not do", cfg.kev_url, settings.mode)
    impl = {"laya": laya_backend, "nli": nli_backend,
            "kev": kev_backend, "llm": llm_backend}[backend]
    try:
        return impl.adjudicate(chunk, candidates, cfg)
    except Exception as exc:
        pipeline_log.warning("precision backend %r raised (%s) — %d candidate(s) "
                             "left unchanged", backend, exc, len(candidates))
        return {}


def reset_for_tests() -> None:
    laya_backend.reset_for_tests()
    nli_backend.reset_for_tests()
    kev_backend.reset_for_tests()
    device.reset_for_tests()
