# Models

Every model Jarvis Guardian can use, what it is for, and how to switch it.

Nothing here is required to run the scanner. In `regex` mode no model is
loaded at all. In the default `local` mode two are loaded — spaCy's NER engine
behind Presidio, and a small decision model that adjudicates the precision
check — and the rest are opt-in.

All weights are downloaded on first start into the `models` volume, so the
download happens once per host rather than once per image pull. In an
air-gapped install set `JG_OFFLINE=true` and pre-seed that volume; the service
then fails loudly if a model it needs is absent rather than reaching for the
network.

---

## 1. Always on in `local` mode — Presidio's NLP engine

| | |
|---|---|
| Model | [`en_core_web_lg`](https://spacy.io/models/en#en_core_web_lg) (spaCy) |
| Size | ~587 MB |
| Device | **CPU only**, by design — see `app/models/presidio_adapter.py` |
| Variable | `JG_SPACY_MODEL` |

Backs [Microsoft Presidio](https://github.com/microsoft/presidio)'s analyzer.
It supplies the general NER — people, organisations, locations, dates — that
the pattern recognizers cannot express, and the context boost that lets a
pattern's `context_keywords` raise or gate a match.

Smaller alternatives trade recall for memory: `en_core_web_md` (~40 MB),
`en_core_web_sm` (~12 MB). Use `sm` only for a smoke test; its NER is
noticeably weaker on names, which is the thing it is here for.

Other languages: any spaCy model works — `xx_ent_wiki_sm` is multilingual.
The *entity definitions* shipped here are written in English, so the LLM layer
still reasons in English even when the NER engine does not.

---

## 2. Optional NER ensemble

Off by default, so a first start is one download and not four. Each adds
recall on the things a regex genuinely cannot describe — a person's name, a
postal address, a free-text identifier — and each costs its weights in RAM,
or VRAM with the GPU override, **per worker**.

Turn one on and it joins the `ner` layer. Its findings are one vote; the
voting rules in `config.yml` decide what layer agreement reaches `high`.

| Model | Type | Size | Enable with | Good at |
|---|---|---|---|---|
| [`urchade/gliner_multi_pii-v1`](https://huggingface.co/urchade/gliner_multi_pii-v1) | GLiNER (zero-shot) | ~1.2 GB | `JG_GLINER_ENABLED=true` | **Zero-shot** — detects an entity from its *label text*, so a new entity added to the taxonomy is offered to it with no retraining. Multilingual. The best first one to enable. |
| [`iiiorg/piiranha-v1-detect-personal-information`](https://huggingface.co/iiiorg/piiranha-v1-detect-personal-information) | Token classification | ~1.1 GB | `JG_PIIRANHA_ENABLED=true` | Trained specifically for PII spans. Strong on names, addresses, account numbers in prose. |
| [`Isotonic/deberta-v3-base_finetuned_ai4privacy_v2`](https://huggingface.co/Isotonic/deberta-v3-base_finetuned_ai4privacy_v2) | Token classification (DeBERTa-v3) | ~750 MB | `JG_DEBERTA_ENABLED=true` | Fine-tuned on [ai4privacy](https://huggingface.co/datasets/ai4privacy/pii-masking-200k). A useful second opinion with different errors from Piiranha. |

Swap any of them for another checkpoint of the same architecture without
touching code — `JG_GLINER_REPO`, `JG_PIIRANHA_REPO`, `JG_DEBERTA_REPO`. The
adapter `type` in `config.yml` only tells the loader which wrapper to use.

GLiNER's labels come from `GLINER_PII_LABELS` in `app/core/prompts.py`, built
from the taxonomy, not from `config.yml`.

### CPU and GPU

| | CPU | GPU |
|---|---|---|
| How | the default | rebuild with the CUDA wheels, then `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d` |
| Needs | nothing | NVIDIA Container Toolkit; `JG_DEVICE=auto` or `cuda` |
| Affects | everything | **the ensemble and the precision backend** |

The shipped image carries **CPU-only torch**, and is 2.13 GB. The CUDA build
takes it to 9.13 GB for something the default configuration cannot use, so a
GPU host rebuilds:
`docker compose build --build-arg TORCH_INDEX_URL=https://pypi.org/simple api`.

Presidio's spaCy engine is CPU-only whatever is installed, so `regex` mode and
the Presidio half of `local` mode gain nothing from a GPU. Turn the ensemble
on, or point `JG_PRECISION_KEV_URL` at a kev server, before adding one — with
neither, the GPU sits idle.

`JG_DEVICE` defaults to `auto`, which uses an accelerator when torch reports
one. Before 2.3.0 it was read by nothing at all: `docker-compose.gpu.yml` set
it, the token-classification adapter passed a hardcoded `device=-1`, and
GLiNER was never moved off the CPU — so a host that had rebuilt with the CUDA
wheels and mounted its GPUs still ran every model on its CPU, while this page
said otherwise. Both adapters honour it now.

---

## 3. LLM layer — only in `llm` mode

Used for an independent read of each chunk, and for precision control, which
adjudicates candidates the LLM layer did not already confirm. Three providers,
chosen with `JG_LLM_PROVIDER`.

| Provider | `JG_LLM_PROVIDER` | Configure |
|---|---|---|
| Any OpenAI-compatible gateway ([LiteLLM](https://github.com/BerriAI/litellm), vLLM, TGI, Together, Groq…) | `litellm` | `JG_LLM_URL`, `JG_LLM_MODEL`, `JG_LLM_API_KEY` |
| [Ollama](https://ollama.com) — local | `ollama` | `JG_LLM_URL` (e.g. `http://host.docker.internal:11434/v1`), `JG_LLM_MODEL` |
| [AWS Bedrock](https://aws.amazon.com/bedrock/) | `bedrock` | `JG_LLM_MODEL` (model id **or** inference-profile ARN), `JG_AWS_REGION`, and either `JG_BEDROCK_USE_IAM_ROLE=true` or the key triple |

On EC2, ECS or EKS prefer `JG_BEDROCK_USE_IAM_ROLE=true`: a role has no key
material to leak.

### Choosing a model, and one trap worth knowing

Any instruction-following model works. What matters is whether it is a
**reasoning** model, because the two need opposite settings:

- **Reasoning models** (gpt-oss, o-series) spend completion tokens thinking
  before emitting content. Left at the gateway default, `gpt-oss-20b` burned
  its entire 4096-token budget reasoning and returned **empty** content with
  `finish_reason=length` — so every detection stage reported zero entities on
  a document full of them. Raising `JG_LLM_MAX_TOKENS` does not fix it:
  reasoning expands to fill the budget. Set `reasoning_effort: low`.
- **Non-reasoning models** (Gemma, Llama, Mistral, Claude) need
  `reasoning_effort: ""`. Measured on `gemma-4-E4B-it` against the same
  prompt: `low` took 11.5 s and replied with a reasoning preamble that is not
  parseable JSON; `""` took 5.5 s and returned a clean array.

This is set in `config.yml` under `llm_provider.reasoning_effort`.

A small local model is fine. The LLM layer is one vote among three, not the
detector — it reads for *meaning*, catching the entities no pattern describes
(a diagnosis, a salary, a name in an unusual script).

### What leaves the host

In `llm` mode the text being scanned is sent to whatever `JG_LLM_URL` or
Bedrock points at, in chunks of `JG_CHUNK_CHARS`. That is the trade: recall
for a network call. `local` and `regex` modes make no outbound call at all,
which is why `local` is the default.

---

## 4. Precision control's adjudicator — mode 1's decision model

Precision control re-examines every candidate that no independent LLM read
confirmed (regex-only, ner-only, regex+ner) and adjusts its confidence. Until
2.3.0 only a chat LLM could do that, so `local` mode skipped the stage
entirely: it detected and never second-guessed itself, and nothing could ever
reach `low`.

Four backends answer the same question now, chosen with `JG_PRECISION_BACKEND`.

| Backend | Model | Size | Runs | Network |
|---|---|---|---|---|
| `laya` | [`convaiinnovations/laya`](https://huggingface.co/convaiinnovations/laya) — ModernBERT-large, 421M, 512 tokens | ~840 MB | in-process, CPU | none |
| `nli` | [`MoritzLaurer/deberta-v3-base-zeroshot-v2.0`](https://huggingface.co/MoritzLaurer/deberta-v3-base-zeroshot-v2.0) — 184M, MIT | ~369 MB | in-process, CPU | none |
| `kev` | [`jaredpalmer/kev-4b`](https://openrouter.ai/jaredpalmer/kev-4b) — Qwen3.5-4B-Base + LoRA + pointer head, Apache-2.0 | ~9 GB VRAM | **its own server** | to `JG_PRECISION_KEV_URL` |
| `llm` | whatever `JG_LLM_*` points at | — | remote | to the provider |

`auto` (the default) picks: `llm` in mode 2; `kev` on a GPU host when a
**local** kev URL is set; otherwise **`nli`**. `auto` will never select a
backend that sends the scanned text off a host whose mode promises it stays
put — a remote kev URL has to be named explicitly, and `/health` then reports
`leaves_host: true`.

`auto` preferred `laya` until the two were measured against each other. On
the ten-case probe (`scripts/probe_precision.py`) `nli` scores 5/10 and
wrongly rejects one real value; `laya` scores 4/10 and wrongly rejects three.
`nli` also loads through `transformers`, which the image already carries,
while `laya` needs an extra install that has to pin transformers (see
`requirements.txt`). Better score and no extra dependency, so there is
nothing left for `auto` to prefer `laya` for — naming it explicitly still
selects it.

Neither is good enough to delete a finding on its own, which is why
`precision.allow_downgrade` is false and precision control is off by default
in mode 1. See [BENCHMARK.md](BENCHMARK.md).

### kev-4b is a server, not a library

kev does not load through `transformers`. It runs as its own process:

```bash
uv sync --extra serve
python -m kev.serve --run jaredpalmer/kev-4b    # POST /v1/systemone
```

`docker-compose.kev.yml` runs one next to the engine on a GPU host:

```bash
docker compose -f docker-compose.yml -f docker-compose.kev.yml up -d
```

It is opt-in because first start pulls Qwen3.5-4B-Base plus the adapter. Like
the engine, it is not published — only the compose network reaches it, which
is what keeps mode 1's promise intact.

### Measured: why a local backend cannot drop a finding

A "no" verdict downgrades a candidate to `low`, and `finalize` drops `low`. So
a backend allowed to downgrade is a backend allowed to **delete a detection**.
Measured zero-shot with [`scripts/probe_precision.py`](../scripts/probe_precision.py),
10 cases — five real values in business context, five placeholders a regex
cannot tell apart:

Scored against the shipped 89-entity list, so each backend is asked in the
entity ids it was trained on:

| Backend | Accuracy | Notes |
|---|--:|---|
| `kev` — kev v9 (`seclore-decision-model-1`), **jarvis-decision-large** | **90%** | The default. 70% in our own 133-entity vocabulary, 90% in the one it was trained on — same weights. |
| `llm` — Gemma 4 12B, self-hosted vLLM | 80% | For deployments already running an LLM layer. |
| `nli` — DeBERTa-v3-large MNLI (`seclore-nli-1`), **jarvis-nli** | 70% | In-process, no server; the automatic fallback. Two points better than base. |
| `laya` 0.3.22 | 60% | Warns its own temperatures are uncalibrated — and that probability is what this stage thresholds on. Its authors describe it as a base to specialise, not a zero-shot engine. |

Downgrades stay off by default, so a wrong rejection lowers a finding's
confidence rather than deleting it.

**A fine-tune changes the picture, which is the point of the column above.**
kev v9 is fine-tuned for exactly this decision and is the only *local*
backend that never rejected a real value, which is why `precision.backend`
defaults to it. It still confirmed two placeholders — it buys precision on
the reject side, not omniscience.

And even a clean reject rate does not make downgrading worth it here. On the
gold tier, with the NER ensemble on and kev adjudicating with downgrades
enabled:

| configuration | precision | recall | F1 |
|---|--:|--:|--:|
| baseline, no ensemble, no adjudication | 0.667 | 0.948 | **0.783** |
| + NER ensemble | 0.437 | **1.000** | 0.608 |
| + NER ensemble + kev v9, downgrades on | 0.628 | 0.732 | 0.676 |

kev recovers most of the precision the ensemble costs, and pays a quarter of
the recall for it — ending below the baseline it was meant to improve. That
is the measurement behind the default, not a hunch about model quality.

So the local backends **confirm only**. An upgrade raises confidence on a true
hit; a rejection is counted, logged and ignored. The stage can gain
information but never lose a finding, which is the same fail-toward-scanning
rule the gateway and the guardian gate follow — in a DLP tool the false
negative is the expensive error.

The chat LLM is exempt: downgrading is what mode 2's precision control has
always done, on a model that reads the whole chunk.

To let a local backend drop findings, earn it — fine-tune on your own labels,
re-run the probe against your own data, then set:

```bash
JG_PRECISION_ALLOW_DOWNGRADE=true
```

`/health` reports `precision.can_drop_findings` either way.

### Still not wired in

`typesafe/jev-1.13` and laya's `vegaml` engine answer the same schema and
would drop into `app/pipeline/precision/` as another backend. They are not
shipped as options because nothing here has measured them.

## 4b. The ensemble's vote

`run_ensemble` runs every adapter and concatenates the hits. Nothing in that
sentence counts agreement, so until the vote stage existed **one model firing
once was enough to report a finding**. On a three-name document the ensemble
returned a person's name as `employer_name` (one model, 0.925) and as
`employee_id` (one model, 0.945), and a PAN-shaped string as
`us_passport_number` (one model, 0.999).

An ensemble-only finding now has to satisfy one of three rules:

| rule | models agreeing | each at least | precision control |
|---|---|---|---|
| 1 | 1 | 0.90 | must agree |
| 2 | 2 | 0.80 | must agree |
| 3 | 3 | 0.80 | **not consulted** |

and in every case the entity's own measured F1 must exceed `f1_floor` (0.7).

Rule 3 outranks the adjudicator on purpose. Three independent models agreeing
is better evidence than one decision model's opinion — and the adjudicator is
not reliably right here. Asked directly about that same document, kev v9
scored the mislabelled passport at 0.93 and a GitLab token as a card service
code at 0.83, while correctly scoring name-as-employer at 0.0001. A scheme
that let it veto a unanimous ensemble would be trusting the weaker signal.

**Label routing.** Each slot is asked only in the names it was trained on:
`pattern_1..3` get the 31 pattern labels, `contextual_*` the 58 contextual
ones. That split is computed from the taxonomy's `layers` column and agrees
exactly with the Pattern/Contextual grouping on the model cards; a test
enforces the agreement.

This was previously left at `labels: taxonomy`, giving every model all 89
names. A model asked for a label it was never taught will still answer — it
is how `pattern-ner-1`, trained on the shaped entities, returned
`us_passport_number` at 0.999 on a PAN-shaped string. On the 133-entity
taxonomy the same split is lopsided (117/16) and measured worse than not
splitting, so `labels: taxonomy` remains correct there and a warning fires if
one side falls under a tenth of the labels.

**Scope.** Only findings whose sole evidence is the NER ensemble. A regex
match with a checksum behind it is not a model's guess and no NER F1
describes it, so those are never judged by these rules.

**The F1 floor** reads `config/ner_entity_f1.json`, generated by
`scripts/gen_entity_f1.py` from the per-entity scores published on the
`seclore-ai-labs` model cards. Those repos are private, so the published
table is checked in at `config/ner_entity_f1_source.tsv` rather than fetched;
update it from the cards when the models are retrained.

All 89 entities are measured and the lowest is **0.853** (`Device ID / IMEI`),
so at the default floor of 0.7 **the gate excludes nothing**. It is a guard
against an entity being added later without a measurement, not an active
filter — what removes a bad finding is the vote count and the adjudicator.
The generator refuses to write a partial table for the same reason: an entity
with no score is dropped entirely when `unmeasured_keeps` is false, so that
failure is made loud rather than silent.

Both are config, not architecture — `JG_ENSEMBLE_VOTE_F1_FLOOR`,
`JG_ENSEMBLE_VOTE_UNMEASURED_KEEPS`, or `JG_ENSEMBLE_VOTE=false` to leave the
ensemble as the pure recall instrument it was.

The stage needs an adjudicator for rules 1 and 2, so with
`detection.precision_control=false` it steps aside entirely and says so in the
trace, rather than quietly falling back to "rule 3 only" and dropping
everything fewer than three models agreed on.

## 5. The Seclore fine-tuned checkpoints

Eight NER slots and the decision model carry Seclore repo ids in
`config.yml`. **All ship `enabled: false`, because the repos are gated** — a
slot on by default that cannot pull its weights fails at startup for
everyone without access, with an error that explains nothing. Every value
accepts a path on disk as readily as a repo id, which is how these were
measured; see *Running from local checkpoints* below.

One slot per repo. `-base` and `-vl` used to borrow slots 2 and 3, which
left `contextual-ner-seclore-2` and `-3` with no way to be named at all.

| slot | repo | state |
|---|---|---|
| `pattern_1..3` | `seclore-ai-labs/pattern-ner-seclore-{1,2,3}` | GLiNER, load and run |
| `contextual_1..3` | `seclore-ai-labs/contextual-ner-seclore-{1,2,3}` | GLiNER, load and run |
| `contextual_base` | `seclore-ai-labs/contextual-ner-seclore-base` | GLiNER, loads and runs |
| `contextual_vl` | `seclore-ai-labs/contextual-ner-seclore-vl` | **cannot load** — GLiNER2 architecture, needs the separate `gliner2` library; no adapter yet |
| `kev_model` | `seclore-ai-labs/seclore-decision-model-1` (kev v9) | LoRA + pointer head on `Qwen/Qwen3.5-4B-Base` |
| `nli_repo` | `seclore-ai-labs/seclore-nli-1` | same weights as the public `MoritzLaurer/DeBERTa-v3-large-mnli-fever-anli-ling-wanli` |

Seven of the eight load. All seven have been brought up together on one
host and served detections.

The published recall and precision figures — gold-tier recall **1.000**
against 0.948, with micro precision falling to 0.437 — were measured with
**five** checkpoints enabled, before slots 2 and 3 existed. They are not
restated here for seven, because seven has not been measured. Treat the
ensemble as a recall instrument, paired with adjudication, not as a
drop-in upgrade.

### Running from local checkpoints

Every slot above (and `nli_repo`) takes a filesystem path. In Docker the
path has to exist *inside* the container, so mount the directory holding
them:

```bash
JG_LOCAL_MODELS=/srv/checkpoints        # read-only at /local-models
JG_PATTERN_NER_1_REPO=/local-models/gliner_pii/model
```

Two things that are easy to get wrong:

- **A checkpoint reached through a symlink.** If a checkpoint directory
  links to another disk, that disk must be mounted in the container *at
  the same absolute path* — a symlink does not care what you named the
  mount. GLiNER reports the dangling case as an invalid Hub repo id,
  naming the path you gave rather than the target it could not follow.
- **The base encoder.** Each checkpoint carries its own weights but still
  resolves a base encoder (`microsoft/deberta-v3-large`,
  `mdeberta-v3-base`). Offline, point `HF_HOME` at a cache that has them.

`kev` is the exception: it is not loaded in-process. The checkpoint goes
to the kev *server* and is only named here —

```bash
KEV_MODEL_REPO=/local-models/kev_seclore_v9   # what the server loads
JG_PRECISION_KEV_MODEL=kev_seclore_v9         # what the engine asks for
```

— and setting one without the other is the usual mistake. The server
echoes whatever name it is sent, so the second is what lands in the audit
trail: name the weights that actually answered.

---

## Memory and sizing

Rough resident memory per worker, CPU:

| Configuration | RAM |
|---|---|
| `regex` mode | ~250 MB |
| `llm` mode (mode 2 — no local models) | ~250 MB |
| `local` (mode 1 — spaCy + the NLI adjudicator) | ~1.6 GB |
| `local` + GLiNER | ~3.0 GB |
| `local` + all three ensemble models | ~4.9 GB |

`JG_WORKERS` multiplies this — each worker loads its own copy. Raise it only
once CPU is the bottleneck rather than memory.
