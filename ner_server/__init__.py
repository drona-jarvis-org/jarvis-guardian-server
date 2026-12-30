"""GPU host for the NER ensemble.

The detection engine ships CPU-only torch on purpose: the CUDA build takes the
image from 2.13 GB to 9.13 GB, which most deployments cannot use. On a host
that *does* have a GPU, that trade is backwards -- the ensemble is the slowest
thing in the pipeline and the card sits idle.

This package hosts the same GLiNER checkpoints in a separate process that owns
the GPU, and the engine calls it over HTTP (JG_NER_SERVER_URL). Measured on an
L40S against the deployed CPU path, per 1.1 kB chunk:

    contextual GLiNER-PII, 58 labels   1203 ms  ->  8.3 ms
    pattern NuNER-Zero,    31 labels   1341 ms  ->  8.6 ms

Deliberately standard library only. It runs inside whatever CUDA environment
the host already has, and a serving process that cannot be started because of a
dependency resolution is worse than no serving process at all.
"""
