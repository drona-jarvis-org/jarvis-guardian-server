"""
Where models run — resolved once, read by every adapter.

This exists because `JG_DEVICE` was set by docker-compose.gpu.yml and read by
nothing. `token_classification_adapter.py` passed `device=-1` (an explicit
"CPU") and the GLiNER adapter passed no device at all, so a host that had
rebuilt with the CUDA wheels, mounted its GPUs and set `JG_DEVICE=cuda` still
ran every model on the CPU. The documentation said otherwise.

Resolution order: JG_DEVICE -> "auto" -> cuda if torch reports one, else cpu.
`auto` is the default so that a GPU host gets its GPU without being told to,
and a CPU host never pays an import cost for asking.

Presidio's spaCy engine is deliberately NOT covered here: it is CPU-only by
design (app/models/presidio_adapter.py), so `local` mode's always-on model
gains nothing from a GPU and this module never claims otherwise.
"""
from __future__ import annotations

import os

from app.core.logging import pipeline_log

_VALID = ("auto", "cpu", "cuda", "mps")
_resolved: str | None = None


def _torch_device() -> str:
    """What torch can actually offer, or 'cpu' if torch is absent/unhappy.

    Never raises: a GPU probe that throws must degrade to CPU, not take the
    service down at import time.
    """
    try:
        import torch
    except Exception as exc:                        # torch not installed
        pipeline_log.info("device: torch unavailable (%s) — using cpu", exc)
        return "cpu"
    try:
        if torch.cuda.is_available():
            return "cuda"
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and mps.is_available():
            return "mps"
    except Exception as exc:                        # driver/runtime mismatch
        pipeline_log.warning("device: GPU probe failed (%s) — using cpu", exc)
    return "cpu"


def resolve() -> str:
    """The device string every adapter should use: "cpu", "cuda" or "mps"."""
    global _resolved
    if _resolved is not None:
        return _resolved
    want = (os.environ.get("JG_DEVICE") or "auto").strip().lower()
    if want not in _VALID:
        pipeline_log.warning("device: unknown JG_DEVICE=%r — expected one of %s; "
                             "falling back to auto", want, ", ".join(_VALID))
        want = "auto"
    if want == "auto":
        _resolved = _torch_device()
    elif want in ("cuda", "mps"):
        actual = _torch_device()
        if actual != want:
            # Asking for a GPU that is not there is a configuration error worth
            # saying out loud: the usual cause is the CPU-only torch the default
            # image ships (see docs/MODELS.md), not a missing card.
            pipeline_log.warning(
                "device: JG_DEVICE=%s requested but torch reports %s — running on "
                "%s. The default image ships CPU-only torch; rebuild with "
                "--build-arg TORCH_INDEX_URL=https://pypi.org/simple to use a GPU.",
                want, actual, actual)
        _resolved = actual
    else:
        _resolved = "cpu"
    pipeline_log.info("device: %s (JG_DEVICE=%s)", _resolved, want)
    return _resolved


def is_gpu() -> bool:
    """True when a real accelerator is in use.

    This is what selects kev-4b as the default precision backend, so it must
    mean "a GPU is actually available", not "a GPU was asked for".
    """
    return resolve() in ("cuda", "mps")


def hf_pipeline_device() -> int | str:
    """The `device=` value for a transformers pipeline.

    transformers wants -1 for CPU and an index or device string otherwise.
    """
    dev = resolve()
    return -1 if dev == "cpu" else dev


def reset_for_tests() -> None:
    """Clear the memoised value so a test can change JG_DEVICE."""
    global _resolved
    _resolved = None
