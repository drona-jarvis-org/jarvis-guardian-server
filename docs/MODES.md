# Detection modes

There are **two intelligence modes**, and a stripped-down variant of the
first:

| | What corroborates the patterns | Leaves the host |
|---|---|:--:|
| **Mode 1 — `local`** (alias `hybrid`) *(default)* | local NER models, then a local decision model adjudicating | never |
| **Mode 2 — `llm`** (alias `llm-only`) | an SLM or LLM via Bedrock, LiteLLM, vLLM or Ollama — no NER models at all | scanned text → your model |
| *variant — `regex`* | nothing: patterns and checksums alone | never |

Both modes stand on the same deterministic floor: of the 133 entity
definitions, 117 carry a pattern and 8 of those are checksum-verified rather
than matched on shape alone. The rest — names, addresses, free-text
identifiers — are what the model layers exist for, which is why `regex` mode
finds fewer of them and says so. What differs between the modes is what votes
alongside that floor. `regex` is mode 1 with the models removed — fully
auditable, ~1 s cold start, no download at all.

A mode is a named preset over four detection layers. It exists so an operator
picks one word rather than reasoning about which combination of layers is
coherent.

```bash
JG_MODE=local     # default
JG_MODE=llm
JG_MODE=regex
```

| | `regex` | `local` *(default)* | `llm` |
|---|:--:|:--:|:--:|
| Regex + checksum validators | ● | ● | ● |
| Local NER models | | ● | |
| Independent LLM read | | | ● |
| Precision control | | ● local decision model | ● the LLM |
| **Leaves the host** | never | never | scanned text → your LLM |
| Credentials needed | none | none | provider key or IAM role |
| Models downloaded | none | spaCy + adjudicator | none |
| Cold start | ~1 s | ~30 s (after model download) | ~2 s |
| Finds names, diagnoses, free text | no | partly | yes |

---

## `local` — the default

Regex, checksum validators and local NER models. **No outbound network call
of any kind**: the text being scanned never leaves the machine.

This is the default deliberately. A data protection tool should not ship a
configuration that sends the documents it inspects to a third party before
anyone has chosen that. It is also the only mode that needs no credentials,
so `docker compose up` gives a working scanner immediately.

Catches every entity with a pattern, plus names, addresses, organisations and
dates through the NER layer.

An optional **precision check** can then re-examine every candidate the NER
and pattern layers found without independent corroboration, using a local
decision model — laya or a zero-shot NLI model on CPU, kev-4b on a GPU host.
Before 2.3.0 this stage needed a chat LLM, so mode 1 could not run it at all.

It is **off by default**, because measured zero-shot these models reject real
PII — the NLI model rejected a genuine payment card in a chargeback note. Turn
it on deliberately:

```bash
JG_PRECISION_CONTROL=true
JG_PRECISION_BACKEND=nli        # or laya, kev, llm
```

Even on, a local adjudicator may raise a candidate's confidence but not drop
it. The numbers, and how to opt in to downgrades once you have fine-tuned one
on your own labels, are in
[MODELS.md](MODELS.md#measured-why-a-local-backend-cannot-drop-a-finding).

What mode 1 is weaker at is meaning — a diagnosis written in prose, a salary
that is just a number in a sentence.

## `regex` — deterministic only

Patterns and checksums. No model, nothing downloaded, starts in about a
second, and runs in an air-gapped network with no preparation.

Every hit traces to a named pattern and its validator, so a result is fully
explainable: *this matched `saudi_iban`, and the mod-97 check passed*. That
property is worth more than recall in an audit context, and it is the right
mode for a high-throughput pre-filter.

It will not find anything without a pattern. 16 of the 133 shipped entities
have none, because a regex for a person's name either misses most real names
or matches constantly.

## `llm` — highest recall

Replaces mode 1's local models with a provider:

1. An **independent LLM read** of each chunk, given the entity definitions
   verbatim. This finds what has no shape — a medical diagnosis, a cause of
   death, a salary in context.
2. **Precision control**: a second LLM call that adjudicates candidates the
   LLM layer did not already confirm, given the clustering evidence, and
   upgrades or downgrades them. Unlike the local backends it *is* trusted to
   downgrade, which is what it has always done.

The **NER ensemble is off** in this mode, so nothing is downloaded: the LLM
supplies the semantic read the local models were there for. `JG_NER_LAYER=true`
runs both.

The cost is latency and the fact that **the scanned text is sent to whatever
you configured**. Point it at a model you run yourself — Ollama, vLLM, a
LiteLLM gateway in your own network — and that stays inside your perimeter.

Needs a provider. `python -m app.cli check` fails loudly if the mode is on and
nothing is configured, rather than returning zero detections.

---

## How confidence is decided

Layers vote. Agreement across independent layers is the signal:

```
chunk ─┬─ regex layer   patterns + validators
       ├─ ner layer     spaCy + the optional ensemble      } in parallel
       └─ llm layer     one independent read
            ↓
         merge      union the set of layers that found each entity
            ↓
        cluster     per type, across the whole document — shape evidence
            ↓
          vote      layer agreement → high / medium  (confidence_rules)
            ↓
   precision control    a decision model or the LLM adjudicates what the
                        llm layer did NOT confirm (mode 1: may raise
                        confidence, may not drop)
            ↓
        drop low
```

Three layers agreeing is `high`. One layer alone is `medium` at best and goes
to precision control where that is enabled. The rules are in `config.yml`
under `confidence_rules` and the reasoning is in `app/pipeline/voting.py`.

In `local` mode there is no LLM vote, so the ceiling is what regex and NER can
agree on, plus whatever the precision check confirms where it is switched on —
which is exactly why a checksum matters. `payment_card` found by regex *and* passing Luhn is far
stronger evidence than a 16-digit run.

---

## Overriding one layer

A mode is a default, not a cage. Any single layer can be forced:

```bash
JG_MODE=local JG_PRECISION_CONTROL=true   # mode 1 WITH the precision check
JG_MODE=local JG_PRECISION_BACKEND=llm    # local detection, LLM adjudication
JG_MODE=llm   JG_NER_LAYER=true           # mode 2 plus the local NER ensemble
```

Precedence is **environment → `config.yml` → mode preset**.

`/health` reports what is actually running, which is the thing to check when a
scan returns less than expected:

```json
{ "mode": "local", "regex_layer": true, "ner_layer": true,
  "llm_layer": false, "precision_control": true, "device": "cpu",
  "precision": { "backend": "nli", "usable": true, "leaves_host": false,
                 "can_drop_findings": false },
  "entities": 133 }
```

---

## Which to choose

- **Starting out, or handling other people's data** — `local`. No credentials,
  nothing leaves the host, and it works out of the box.
- **An audit or a regulated pipeline that must explain every hit** — `regex`,
  with validators doing the work.
- **Highest recall, and you run your own model** — `llm` pointed at Ollama or
  a gateway inside your network.
- **Highest recall, and a hosted model is acceptable** — `llm` with Bedrock or
  a provider gateway. Read "What leaves the host" in [MODELS.md](MODELS.md)
  first, and decide that deliberately.
