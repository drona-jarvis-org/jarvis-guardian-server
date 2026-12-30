# Running the model hosts yourself

Guardian's two heavy models do not run inside the engine container. They run
as separate processes on the GPU box and the engine calls them over the
docker bridge:

| Host | Serves | Port | Started by |
|---|---|---|---|
| **NER host** | the GLiNER ensemble — every enabled `*_NER_*_REPO` slot | 8020 | `python -m ner_server` |
| **KEV host** | precision control — `kev_seclore_v9`, a pointer head on `Qwen/Qwen3.5-4B-Base` | 8009 | `python -m kev.serve` |

This page is the configuration for both, so you can run either one on its
own — without the engine, without docker, and without this repo's compose
files. [GPU.md](GPU.md) covers *why* the NER ensemble is hosted this way and
what it is worth; this page is *how to start them*.

Nothing here is specific to one deployment. Substitute your own paths.

Neither host is required. Guardian's default configuration loads no
transformer checkpoints and needs no GPU — see **[CPU.md](CPU.md)** for what
that costs and what it finds.

---

## 1 · The NER host

### What it needs

A Python environment with **torch built for CUDA** and **gliner**. Not the
engine's own environment: the engine ships `torch` CPU wheels on purpose, so
that the container stays small and starts without a GPU.

```bash
python -c "import torch, gliner; print(torch.__version__, torch.cuda.is_available())"
# 2.8.0+cu128 True
```

`ner_server` itself is in this repo and has no dependencies beyond those two
and the standard library.

### Starting it

```bash
PYTHONPATH=/path/to/jarvis-guardian-server \
HF_HUB_OFFLINE=1 \
python -m ner_server \
    --model <engine-name>=<host-path> \
    --model <engine-name>=<host-path> \
    --host 172.17.0.1 --port 8020 --device cuda --dtype fp16
```

### Every flag

| Flag | Default | What it does |
|---|---|---|
| `--model NAME=PATH` | — | One per checkpoint, repeatable. See below. Max 32. |
| `--host` | `127.0.0.1` | Interface to bind. |
| `--port` | `8020` | |
| `--device` | `cuda` | `cuda`, `cpu`, or `cuda:N`. |
| `--dtype` | `fp16` | `fp16`, `bf16` or `fp32`. |
| `--no-warmup` | off | Skip the warm-up pass. The port then opens sooner and the first real request pays for it instead. |

`HF_HUB_OFFLINE=1` matters: without it, a checkpoint whose config names a
base model will try to reach the Hub on load, and on a gated or air-gapped
box that is a hang, not an error.

### `NAME=PATH`, and why it is two things

**NAME** is the checkpoint as the **engine** names it — the value of that
slot's `*_REPO` in the engine's configuration, which on a containerised
engine is a path *inside the container*. **PATH** is where the same
checkpoint lives on **this** host.

```
--model /local-models/pattern-1/model=/srv/models/pattern-1/model
         └── what the engine asks for ──┘ └── where it actually is ──┘
```

Where a directory is bind-mounted at the same path on both sides, the two
halves are identical and you can write it once with an `=` between.

This keeps the engine's own config the only place a checkpoint is chosen.
The engine asks for the repo id it was configured with; the host resolves it.
Neither side can drift from the other, and nothing has to be renamed on the
GPU box to match the container.

A request may also address a model by a bare name if you gave it one —
`--model fast=/srv/models/pattern-1/model` is addressable as `fast`.

### Checking it

```bash
curl -s localhost:8020/health
```

```json
{"ok": true, "ready": true, "device": "cuda", "dtype": "fp16",
 "models": ["..."], "runners": {"...": {"requests": 412, "batches": 361}}}
```

**`ready` is not the same as started.** The port answers as soon as the
process is up, but `/health` returns **503** with `"ready": false` until
every checkpoint has been loaded *and* warmed. Loading alone is not enough:
the first call into a freshly loaded GLiNER costs ~490 ms against ~35 ms
warm, so a host that answered while still cold would hand its first real
caller a four-hundred-millisecond penalty that looks like a slow model.
Wait for `ready` before sending traffic — with seven checkpoints this takes
a few minutes.

`requests` ÷ `batches` is the batching ratio. At 1.00 nothing is sharing a
pass; above it, concurrent callers are being coalesced.

### Asking it something directly

```bash
curl -s localhost:8020/v1/ner -H 'Content-Type: application/json' -d '{
  "model": "/srv/models/pattern-1/model",
  "text": "Ravi Menon, PAN ABCDE1234F",
  "labels": ["person", "identifier"],
  "threshold": 0.5
}'
```

Returns `{"entities": [{"text", "label", "score", "start", "end"}], "took_ms"}`.

Errors are explicit, never an empty answer: **404** for a model it does not
hold, **400** for empty labels, **413** for a body over 4 MB, **500** if the
model itself fails. A caller must be able to tell "nothing found" from
"nothing ran".

---

## 2 · The KEV host

### Starting it

```bash
HF_HUB_OFFLINE=1 \
python -m kev.serve \
    --run /srv/models/kev/kev_seclore_v9 \
    --host 172.17.0.1 --port 8009
```

That is the whole configuration. **There are deliberately no `KEV_*`
overrides**, because on CUDA `kev.serve` already selects its fastest
supported path by itself:

- **bf16** — 2–4.5× over fp32
- the **LoRA folded into the base weights** — about 15%
- **CUDA graphs** — a pass is roughly 2,000 kernel launches to replay
- the **fused Qwen3.5 Triton kernels**, whenever the pinned
  flash-linear-attention is importable — about a third less GPU time per batch

Every available `KEV_*` setting would turn one of those *off*. The only
dtype the library accepts is `KEV_DTYPE=bf16|fp16|fp32`; it has **no int4,
int8 or fp8 path** to ask for. Measured warm: **16.1 ms** per adjudication.

### Warming it

`kev.serve` captures its CUDA graphs **lazily, per request shape**, so the
first adjudication at each new shape pays for the capture. Left alone, that
cost lands in whichever scan happens to be first.

[`deploy/kev_warm.py`](../deploy/kev_warm.py) walks the shapes Guardian
actually asks in, right after start:

```bash
KEV_URL=http://172.17.0.1:8009 python3 deploy/kev_warm.py
```

It waits for the server, then warms short and long inputs at batch 1, 4 and
8. Run it as `ExecStartPost=-` so a failed warm-up is logged rather than
fatal — the server is serving either way.

### Checking it

```bash
curl -s localhost:8009/v1/models
```

Reports the run, base model, LoRA rank, device, dtype and the CUDA-graph
counts. `captured` should climb and `failed` should stay at 0.

---

## 3 · Pointing the engine at them

Two variables on the engine, and one on its detection concurrency:

```bash
JG_NER_SERVER_URL=http://172.17.0.1:8020   # unset = load the models in-process
JG_PRECISION_KEV_URL=http://172.17.0.1:8009
JGS_DETECTION_CONCURRENCY=8                # match the host's MAX_BATCH
JG_NER_SERVER_TIMEOUT=120                  # seconds, per request
```

With `JG_NER_SERVER_URL` set, the engine's GLiNER adapters **do not import
gliner and load no weights at all** — they return before that point. This is
what takes the engine's own memory from 13.3 GB to 1.19 GB.

`JGS_DETECTION_CONCURRENCY` is what lets the host batch: the NER host groups
jobs that arrive within 4 ms and share labels and threshold, up to 8 per
pass. One request at a time gives it nothing to group, and the measured
per-chunk cost falls from 62.8 ms at batch 1 to 8.3 ms at batch 8.

### Binding, and why not `0.0.0.0`

Both hosts bind the **docker bridge gateway** — `172.17.0.1` on a default
install, or the gateway of whichever network the engine is on (`docker
network inspect <net> -f '{{(index .IPAM.Config 0).Gateway}}'`).

Neither host carries any authentication of its own. Bind the bridge so the
engine container can reach them and nothing off the machine can. Do not bind
`0.0.0.0`.

### When a host is down

The NER adapters raise `NerServerUnavailable` rather than returning an empty
result, and — unlike an in-process adapter failure — the ensemble
deliberately lets it through. A scan then **reports that it could not read
the file**, which is the honest outcome. The alternative is worse than an
error: a document full of PII coming back clean because the models were not
running.

Verified by stopping the host mid-scan: the scan reported
`4 file(s) could not be read and were NOT scanned`, and the regex
credential layer still reported its own finding.

---

## 4 · Running both as services

[`deploy/systemd/jarvis-ner.service`](../deploy/systemd/jarvis-ner.service)
and [`deploy/systemd/jarvis-kev.service`](../deploy/systemd/jarvis-kev.service)
are templates with every path marked for substitution.

```bash
sudo cp deploy/systemd/jarvis-{ner,kev}.service /etc/systemd/system/
sudo cp deploy/kev_warm.py /opt/jarvis/
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis-ner jarvis-kev
```

Both carry `Restart=always` and `TimeoutStartSec=900` — the NER host's
warm-up legitimately takes minutes with a full ensemble, and a shorter
timeout kills it mid-load and then restarts it into the same wall.

Logs: `journalctl -u jarvis-ner -f`, or the `StandardOutput=append:` path.

---

## 5 · What this costs and buys

Measured on one L40S (46 GB, compute capability 8.9), 8-core host.

| | engine, CPU fp32 | GPU host, fp16 |
|---|---|---|
| contextual GLiNER, 58 labels | 1203 ms | **34.5 ms** |
| pattern NuNER-Zero, 31 labels | 1341 ms | **34.8 ms** |

| | before | after |
|---|---|---|
| 4-file fixture, 25 findings | 17.3 s | **3.1 s** |
| 2-file fixture, 11 findings | 8.4 s | **2.2 s** |
| engine container RSS | 13.3 GB | **1.19 GB** |

Seven checkpoints occupy **6.3 GB** of GPU; KEV holds about 19 GB.

fp16 against fp32 across all seven checkpoints, 15 texts, 22 labels: **351
hits against 352** — 104 of 105 identical, **nothing lost**, one added.
That is the evidence for defaulting to fp16; see
[GPU.md](GPU.md#does-fp16-change-what-is-detected) for the method.
