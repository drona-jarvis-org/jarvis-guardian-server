# Running the NER ensemble on a GPU

The engine image ships **CPU-only torch**, deliberately: the CUDA build takes it
from 2.13 GB to 9.13 GB, and most deployments have no card to spend that on. On
a host that *does* have one, that trade is backwards — the ensemble is the
slowest thing in the pipeline and the GPU sits idle.

`ner_server` closes that gap without touching the image. It holds the same
checkpoints in a process that owns the GPU; the engine asks it over HTTP.

## What it is worth

Measured on an L40S (Ada, 46 GB) against the deployed CPU path, per 1.1 kB
chunk, same checkpoints and same labels:

| | CPU fp32, in-process | GPU fp16, hosted |
|---|---|---|
| contextual GLiNER-PII, 58 labels | 1203 ms | 8.3 ms |
| pattern NuNER-Zero, 31 labels | 1341 ms | 8.6 ms |

Most of that is **batching, not the card**. A single 1.1 kB chunk is far too
little work to fill an L40S, so one request at a time costs 62.8 ms of which
almost all is fixed overhead:

| batch | total | per chunk | throughput |
|---|---|---|---|
| 1 | 62.8 ms | 62.83 ms | 15.9 chunks/s |
| 2 | 36.3 ms | 18.17 ms | 55.0 chunks/s |
| 4 | 40.5 ms | 10.13 ms | 98.7 chunks/s |
| **8** | **66.4 ms** | **8.30 ms** | **120.5 chunks/s** |
| 16 | 144.6 ms | 9.04 ms | 110.6 chunks/s |
| 32 | 325.5 ms | 10.17 ms | 98.3 chunks/s |

Past eight the batch is genuinely compute-bound and per-chunk time climbs
again, so the host collects at most eight and waits at most 4 ms for them. The
engine sends one chunk per request and knows nothing about any of this.

End to end on a seven-model ensemble, the same folder of four documents:
**17.3 s → 3.1 s**, with byte-identical findings. The engine's resident memory
drops from **13.3 GB to 1.19 GB**, because it no longer holds any weights.

## Does fp16 change what is detected?

No. All seven deployed checkpoints, 15 varied texts, 22 labels, fp32 against
fp16 on the same card:

| | fp32 | fp16 |
|---|---|---|
| hits | 351 | 352 |

104 of 105 model/text pairs are identical, **nothing was lost**, and the single
difference is one extra borderline span (`884-221-9` read as a medical record)
that fp32 scored just under the threshold. For a recall instrument that is the
safe direction, and precision control sees it either way.

## Running it

> The full configuration for both model hosts — every flag, how to start
> each one standalone, and how to point the engine at them — is
> **[MODEL_HOSTS.md](MODEL_HOSTS.md)**. What follows is the short version.
>
> Running with **no GPU at all** is [CPU.md](CPU.md): the default
> configuration is 1.2 GB and 15 ms a document on a laptop, and none of
> this page is needed for it.


It is standard library only — no fastapi, no uvicorn, nothing to resolve. Run
it inside whatever environment on the host already has CUDA torch and `gliner`:

```bash
python -m ner_server \
    --model /path/as/the/engine/names/it=/path/as/this/host/sees/it \
    --host 172.17.0.1 --port 8020 --device cuda --dtype fp16
```

`--model` is `NAME=PATH`. **NAME is the checkpoint as the engine names it** —
its `*_REPO`, which is a path inside the container — and PATH is the same
checkpoint as the host sees it. Naming them this way keeps the engine's own
config the only place a checkpoint is chosen, so the two sides cannot drift
apart. Pass `--model` once per enabled slot; a slot the host does not hold is a
404 and the scan fails loudly rather than quietly missing that model.

Bind the **docker bridge gateway**, not `0.0.0.0`: the host carries no
authentication of its own and must not be reachable from off the machine.

Then point the engine at it:

```yaml
JG_NER_SERVER_URL: http://172.17.0.1:8020
JGS_DETECTION_CONCURRENCY: "8"
```

Without `JG_NER_SERVER_URL` nothing changes at all — the adapters load
in-process on the CPU exactly as before. `JGS_DETECTION_CONCURRENCY` defaults
to 2, which was sized for in-process models where each extra pipeline in
flight cost its own peak memory; with the models remote that cap only starves
the batcher.

`JG_NER_SERVER_TIMEOUT` (default 120 s) bounds the wait. It is generous on
purpose: a cold host is still loading checkpoints, and the alternative to
waiting is reporting a file unscanned.

## When the host is down

The adapter **raises**; it does not return an empty result. An ensemble that
quietly contributes nothing is indistinguishable from "this text is clean", so
every file would be recorded as scanned and clean — the one failure mode a
detection engine must not have.

Verified by stopping the host mid-scan: the four documents came back as
*"4 file(s) could not be read and were NOT scanned"*, not as a clean verdict.
The credential scanner is regex-based and tier-neutral, so it keeps working and
still reported its finding.

## Checking on it

`GET /health` reports the device, the dtype, the checkpoints held, and the
batching actually achieved:

```json
{"ok": true, "device": "cuda", "dtype": "fp16",
 "runners": {"...[58 labels @ 0.5]": {"batches": 98, "requests": 112}}}
```

`requests / batches` is the number to watch. At 1.00 nothing is batching and
each chunk costs 62.8 ms instead of 8.3 — raise `JGS_DETECTION_CONCURRENCY`.

## Memory

Seven checkpoints in fp16 occupy **6.3 GB** of GPU. In fp32 they are roughly
double that. Peak during a batch of 8 measured 2.02 GB above the weights.

## A note on int8, int4 and fp8

Not implemented, and on this evidence not where the time is. At batch 1 the
models are overhead-bound — fp32, fp16 and bf16 all land within a few ms of
each other — so narrowing the weights buys nothing there. At batch 8 and above
the work is real, but these are DeBERTa-v3 backbones whose disentangled
attention has no fused low-precision kernel; the honest expectation is well
under 2x for an ONNX/TensorRT export that has to be re-validated for span
accuracy. The 145x already on the table came from moving off the CPU and
batching. Spend the effort there first.

## Keeping both hosts up

`deploy/systemd/` carries unit templates for the NER host and for the KEV
precision-control host. Both restart on failure and come back after a reboot,
which a `nohup` does not.

KEV needs no tuning flags. `kev.serve` already picks its fastest supported path
on CUDA by itself — bf16 (2–4.5x over fp32), the LoRA folded into the base
weights (~15%), CUDA graphs, and the fused Qwen3.5 Triton kernels when the
pinned `flash-linear-attention` is importable. Every `KEV_*` override would
turn one of those *off*. Confirm what it chose at `GET /v1/models`:

```json
{"device": "cuda", "backend": "torch", "dtype": "bfloat16",
 "cuda_graphs": {"captured": 26, "kept": 26, "failed": 0}}
```

`captured` climbing with `failed` at zero means the graphs are live. There is
no int4, int8 or fp8 path in the library to ask for.

## Loaded is not ready

A freshly loaded GLiNER still owes cuDNN algorithm selection and allocator
growth on its first real forward pass. Measured on an L40S, the same request
to the same checkpoint:

| | first | second | steady |
|---|---|---|---|
| contextual GLiNER-PII | 492.5 ms | 118.7 ms | 35 ms |

So the host warms every checkpoint at three shapes before it opens the port,
and `GET /health` answers **503** with `"ready": false` until it has. A scan
that arrives the moment the service comes up waits for a ready model instead
of being the one that pays for it. `--no-warmup` skips it.

KEV has the same property for a different reason: it captures its CUDA graphs
lazily, per request shape. `deploy/kev_warm.py` walks the shapes Guardian asks
in straight after start, wired as `ExecStartPost` in the unit.

One model is deliberately **not** preloaded: the NLI precision backend
(`JG_PRECISION_NLI_REPO`). It is the fallback for when KEV stops answering, it
is a 1.7 GB DeBERTa that would sit in the engine's resident memory for a path
that normally never runs, and loading it eagerly would undo most of the
13.3 GB -> 1.19 GB the engine just gave back. It loads on first adjudication,
and `available()` reports which state it is in.
