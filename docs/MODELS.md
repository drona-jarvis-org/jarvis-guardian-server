# Models

Every model Jarvis Guardian can use, what it is for, and how to switch it.

Nothing here is required to run the scanner. In `regex` mode no model is
loaded at all. In the default `local` mode one model is loaded — spaCy's NER
engine behind Presidio — and the rest are opt-in.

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
| Needs | nothing | NVIDIA Container Toolkit; `JG_DEVICE=cuda` |
| Affects | everything | **the ensemble only** |

The shipped image carries **CPU-only torch**, and is 2.13 GB. The CUDA build
takes it to 9.13 GB for something the default configuration cannot use, so a
GPU host rebuilds:
`docker compose build --build-arg TORCH_INDEX_URL=https://pypi.org/simple api`.

Presidio's spaCy engine is CPU-only whatever is installed, so `regex` mode and
the Presidio half of `local` mode gain nothing from a GPU. Turn the ensemble
on before adding one, or it will sit idle.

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

## 4. System One decision models — experimental

"System One" models answer a typed question about a document and return
probabilities, rather than generating text. They are a promising fit for
"does this document contain an Aadhaar number?" because the answer is a
decision, not prose.

| Model | Where it runs |
|---|---|
| [`convaiinnovations/laya`](https://huggingface.co/convaiinnovations/laya) | locally, via the `laya` SDK (~843 MB English checkpoint) |
| `jaredpalmer/kev-4b`, `kev-9b` | OpenRouter Decisions API |
| `typesafe/jev-1.13` | OpenRouter Decisions API |

**Not wired into the pipeline yet**, and deliberately not presented as a mode.
The evaluation harness that compares them lives outside this repository; the
results so far are not strong enough to make one a default, and shipping a
mode whose quality we cannot stand behind would be worse than shipping none.

If you want to experiment, the integration point is a new adapter in
`app/models/` alongside `gliner_adapter.py`, registered in
`app/models/registry.py`. `laya` fits each question into a 192-token budget
and silently drops the rest of a long definition — the taxonomy's definitions
are far longer than that, which is the first problem to solve.

---

## Memory and sizing

Rough resident memory per worker, CPU:

| Configuration | RAM |
|---|---|
| `regex` mode | ~250 MB |
| `local`, spaCy only (default) | ~1.2 GB |
| `local` + GLiNER | ~2.6 GB |
| `local` + all three | ~4.5 GB |

`JG_WORKERS` multiplies this — each worker loads its own copy. Raise it only
once CPU is the bottleneck rather than memory.
