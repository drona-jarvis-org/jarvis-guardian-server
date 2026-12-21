# Jarvis Guard Server

Standalone FastAPI + LangChain + LangGraph service that owns all PII / PCI /
sensitivity detection, precision scoring, masking, and (de)anonymisation for
the Jarvis product family — **and, since the guardian agents moved here, every
LLM call the platform makes.** `jarvis_server` no longer has any of this logic
(no agents, no prompts, no provider clients, no `langgraph` dependency); it
calls this service instead and keeps auth, audit, enablement, and the gateway.

Two distinct capabilities live here:

| | what it looks for | endpoints | config |
|---|---|---|---|
| **PII / PCI pipeline** | personal data — names, emails, cards, national ids | `/sensitivity/scan`, `/entities/scan`, `/mask`, `/scan-mask`, `/anonymise`, `/deanonymise` | the stage flags below |
| **Guardian gate** | credential material — API keys, tokens, passwords | `/guardian/scan`, `/guardian/extract`, `/guardian/mask` | `guardian:` in config.yml |

They reinforce each other: the guardian detection graph's `ner_scan` node runs
the PII pipeline as a second signal (`guardian.ner_scan`, default true).

## Pipeline

```
text -> chunk -> per chunk, three layers IN PARALLEL:
                   regex layer   Presidio patterns + validators
                   ner layer     Presidio spaCy NER + GLiNER/token-classification ensemble
                   llm layer     one independent LLM read of the chunk
      -> merge (union the SET of layers each entity was found by)
      -> cluster (per type, across the whole document — shape evidence)
      -> vote (layer agreement -> high/medium, config.yml confidence_rules)
      -> precision control (LLM adjudicates candidates the llm layer did NOT
         already confirm, given the cluster evidence) -> upgrade/downgrade
      -> drop low
      -> [tag anonymise | contextual LLM anonymise]
```

Every entity-scan/PII-scan API (`/sensitivity/scan`, `/entities/scan`,
`/scan-mask`, `/mask`, `/anonymise`, `/deanonymise`) runs through this one
pipeline. The guardian credential gate (`/guardian/scan`, `/guardian/extract`,
`/guardian/mask`) is a **separate** pipeline (`app/agents/*`) that never touches
this one — it classifies credential material (API keys, tokens, passwords), not
personal data, and reinforces this one only via `guardian.ner_scan`.

### Why three layers instead of a stacked pipeline

Previously each detector ran in sequence, patching the previous stage's output
— an LLM pass, then a second independent LLM pass, then a regex pass, each
re-bucketing on its own single-detector confidence. Two failures came directly
from that shape: a reasoning model (`gpt-oss-20b`) silently returning empty
content mid-pipeline read as "found nothing" rather than "failed", and a
regex stage that only ever re-ranked candidates another stage proposed meant a
PAN (`BQPKR7841M`) that the LLM omitted was caught by **nothing** even though
`regex_bank.py` had held a correct pattern for it the whole time.

Layers now run independently and in parallel, and confidence comes from
**agreement between them**, not any one detector's self-reported score. That
is also what makes the design self-correcting rather than needing a hand-tuned
exception per bad pattern: an NER model mislabelling an IFSC code as `pan` (or
any other type it isn't) doesn't need an "ignore this shape" rule bolted onto
every layer that might produce it — it needs to fail to also get an
independent LLM read AND fail to look like the rest of its type's cluster, at
which point precision control votes it down on its own.

### The three layers

**regex layer** (`detection.regex_layer`, default **true**) — deterministic
patterns and, where one exists, a checksum or label validator. Lives entirely
inside `app/models/presidio_adapter.py` as ordinary Presidio recognizers, one
per `app/core/entity_taxonomy.py` entry that carries a `pattern`, plus
Presidio's own built-ins (email, IP, credit card with Luhn, US SSN, IBAN, ...).

`GenericPatternRecognizer` is the one class behind ~55 of these — parameterized
entirely from a taxonomy entry's `Pattern` (regex, optional checksum validator,
optional mandatory label-gate) — so adding a new deterministic entity type is a
data change, not a code change. Aadhaar is the one hand-written exception
(`AadhaarRecognizer`): its evidence rule is "12 digits **and** (valid Verhoeff
check digit **or** an explicit `aadhaar`/`uid` label within 42 chars)" — an
**OR** between a checksum and a label, which the generic AND-of-checks model
can't express. Checksum-alone was tried and rejected: synthetic/test Aadhaars
— common in onboarding documents and QA fixtures — fail Verhoeff, and a
masking tool must still redact a number the document itself calls an Aadhaar.

A `label_required` entry (bank account, CVV, OTP/PIN, policy number, salary
amount, ...) needs this custom `analyze()` rather than a stock
`PatternRecognizer(context=[...])`, because that parameter only ever *boosts*
a score — it doesn't gate whether a match is reported at all, and `\d{9,18}`
or `\d{3,4}` without a mandatory label matches almost any number of the right
length.

### The taxonomy is a CSV (`config/entity_taxonomy.csv`)

Every entity type the pipeline knows about — its exact definition, and where
one exists, its regex/validator/label evidence — is one row in
`config/entity_taxonomy.csv`. `app/core/entity_taxonomy.py` loads that file at
import time into the `TAXONOMY` table. This is the one place that changes to
add or redefine a type; everything else (the Presidio recognizers above,
`GLINER_PII_LABELS`, `PRESIDIO_ENTITIES`, the full entity definitions embedded
in both the `DETECTION_SYSTEM_PROMPT` and `PRECISION_CONTROL_SYSTEM_PROMPT`,
and `entity_types.normalize_type`'s alias table) is derived from it in
`app/core/prompts.py` / `app/pipeline/entity_types.py`.

> It used to be a hardcoded 60-entry Python list, and the CSV was a design
> artifact nothing read. Editing the CSV therefore changed **nothing** at
> runtime — a trimmed file still produced the full prompt and identical
> results. The CSV is now the actual source; the old list is gone.

**Columns**

| column | meaning |
|---|---|
| `slug` | canonical type used throughout the pipeline (required) |
| `entity_name` | display name (required) — also registered as an alias |
| `description` | full definition, fed **verbatim** to the LLM prompts (required) |
| `regex_patterns` | zero or more regexes, **one per line**, combined into one alternation |
| `context_keywords` | words that support a match (Presidio context boost) |
| `ner_labels` | other model-label spellings → aliases; **one per line** |
| `layers` | informational |
| `llm_validated` | informational |

Optional columns, honoured if you add them: `validator` (`luhn` / `verhoeff`),
`label_required` (`TRUE` drops a match without a nearby keyword), `score`.

**A newline is the only pattern separator.** This used to split on any
top-level whitespace, with bracket-depth tracking so a space inside `[...]`,
`(...)` or `{...}` stayed part of the regex. That was not enough: a regex can
carry a literal space at depth zero — the space-separated SSN
`\b\d{3} \d{2} \d{4}\b`, the VAT `AT U\d{8}` form, the
`-----BEGIN … PRIVATE KEY-----` blocks — and each was silently cut into
fragments that matched something neither half described. A newline cannot
appear inside a regex (it is written `\n`), so it is the one unambiguous
separator.

**Patterns are compiled with `regex`, not the stdlib `re`.** Two features are
load-bearing. *Variable-width lookbehind*: several patterns open by excluding a
labelled value — a 12-digit run after `A/c No`, `RRN`, `UTR`, `MID` or `Policy`
is that thing and not an Aadhaar — and `re` refuses to compile a lookbehind
whose alternatives differ in length, which would drop 9 of the shipped
patterns. *`finditer(timeout=)`*: each pattern gets at most
`_PATTERN_TIMEOUT_S` (2s) per chunk, so one badly-behaved regex cannot stall a
scan. A detector that hangs is indistinguishable, from every layer above, from
a detector that found nothing.

**A label-prefixed pattern should capture only the value.** Many patterns are
written as *label, gap, value* —
`(?i:\b(?:aba|routing|rtn)\b[\s\S]{0,25}?\b\d{9}\b)`. Matched as-is the span is
`Routing Number 021000021`, label included, which is wrong in three places at
once: anonymisation replaces the whole span and the words "Routing Number"
vanish from the document; the llm layer reports the bare value while the regex
layer reports label-plus-value, so `voting.py` counts one entity as two and
neither reaches the confidence that agreement should have earned; and the value
shown to the user is not the value that was found. So the value half is wrapped
in a group named `value`, and the recognizer reports that group's span when it
is present. The label still has to match — it is what makes the pattern
specific — it just stops being part of the answer.

**It fails loudly.** A missing file, a regex that doesn't compile, a duplicate
slug, or a row with no description stops startup with a message naming the
line. This is deliberate: a rule that silently never matches is
indistinguishable from "the content was clean", which is the worst possible
failure for a detector. One real case it catches — a CSV exported from a
spreadsheet *view* rather than the underlying data, where every cell was cut at
301 characters with a literal `…`, truncating descriptions and severing two
regexes mid-group.

The shipped table holds **51 entities, 46 of them with regex patterns** (128
patterns in total):

| group | entities |
|---|---|
| identity | Name, Date of Birth, Postal Address, Phone Number, Email Address, Gender or Marital Status |
| national / government IDs | SSN·SIN·NINO, Passport, Driving Licence, PAN, TIN/EIN/VAT, Aadhaar, Voter ID (EPIC), CKYC (KIN), GSTIN, TAN, CIN, UAN, ABHA, Provident Fund & Pension ID |
| banking | Bank Account, IFSC, IBAN, Bank Routing Code (ABA/sort code/BSB), SWIFT/BIC, UPI ID/VPA, Cheque or Demand Draft Number, Payment Transaction Reference (UTR/RRN/IMPS) |
| cards | Card Number (PAN), Card Expiry Date, Cardholder Name, CVV/CVC, Merchant / Terminal Identifier |
| health | Health Vitals Measurement, Medication and Dosage |
| other personal | Nominee / Beneficiary Details, Vehicle Registration, Chassis Number (VIN), GPS Coordinates, Security Identifier (ISIN) |
| credentials | AWS Access Key ID, AWS Secret Access Key, Azure Storage Credential, GCP Service Account Key, Private Key Block, JWT Token, Database Connection String |
| infrastructure | IPv4, IPv6, MAC Address, Source Code |

`config/entity_taxonomy_backup.csv` holds a wider 125-row set — copy rows
across to add types this table does not carry (health insurance IDs, policy
numbers, OTP/PIN, device identifiers, and others).

**Regenerating the table.** The CSV is generated from two authored inputs by
`scripts/build_entity_taxonomy.py`:

```bash
python3 scripts/build_entity_taxonomy.py entities.csv terms.csv
```

`entities.csv` carries `entity_name, description, llm_validated` — the
definitions. `terms.csv` carries `entity_name, term_type (PATTERN|KEYWORD),
term_value` — the evidence, one row per regex or keyword. The script keeps the
slug an entity already has (a slug is stored in `pii_mappings` and embedded in
anonymisation tags, so renaming one breaks de-anonymisation of everything
already mapped), keeps any entity the input list does not mention, refuses to
write an empty description, wraps label-prefixed patterns in the `value` group,
and validates every regex with the same engine the pipeline runs it with. Hand
edits to the CSV are fine too — it is the source of truth, not the script.

> **Trimming the CSV removes detections.** Anything not in the file cannot be
> detected at all, and values that would have matched it fall back to
> `reference_id`. Several tests in `tests/` cover entities from the full set
> and fail if those rows are absent.

Many entries — Name, Gender or Marital Status, Health Vitals Measurement,
Medication and Dosage, Critical Illness or Cause of Death, Corporate Financial
Result, Source Code, Nominee/Beneficiary Details, Background Check Reference,
GDPR/CCPA references — have **no** `pattern` at all, by design: they're read
by meaning, not shape, and a regex would either miss most real instances or
false-positive constantly. For these, the ner layer's zero-shot label and,
decisively, the llm layer's full-text read (armed with the entry's full
definition, embedded verbatim in its prompt) are the only detectors. Every
entity definition in both LLM-backed prompts states this explicitly: *"regex
candidates are a floor, not a ceiling"* — the llm layer is expected to report
these when it can read them in the content, with or without a pattern-layer
candidate to corroborate.

Both prompts also carry a **"beyond this list"** instruction: a clearly
sensitive value that doesn't fit any of the 60 definitions precisely should
still be reported, under the closest matching type or `reference_id` if truly
none fits, rather than silently skipped for want of a perfect label.

IFSC — deliberately excluded from every version of this pipeline before this
taxonomy on the reasoning that it identifies a public bank branch, not a
person — is now its own reportable entity (`ifsc_code`) per the taxonomy's own
definition: public data on its own, but sensitive when paired with an account
number and a name.

**ner layer** (`detection.ner_layer`, default **true**) — Presidio's spaCy NER
(the same `analyze()` call as the regex layer, split by
`recognition_metadata['recognizer_name'] == 'SpacyRecognizer'`) plus the
GLiNER / token-classification ensemble below, clustered into one vote per
real-world entity (`app/pipeline/entity_match.py` collapses "Priya" vs "Priya
Mehta" from different sub-models before this layer casts its single vote).

```yaml
ner_ensemble:
  models:
    - id: model_1
      name: gliner-pii
      type: gliner
      enabled: true
      hf_repo: urchade/gliner_multi_pii-v1
      threshold: 0.30
    - id: model_2   # Piiranha — disabled by default
      ...
    - id: model_3   # deberta-v3/ai4privacy — disabled by default
      ...
```

**llm layer** (`detection.llm_layer`, default **true**) — one independent LLM
read of the chunk via `llm_provider` (`app/pipeline/llm_layer.py`,
`DETECTION_SYSTEM_PROMPT`). Previously this was TWO near-identical calls (an
"intelligent precision check" direct-detect and a separate
"gpu_detection_mode" second opinion, each with its own provider config) for
what amounted to one signal — collapsed to one call, one provider.

#### The entity list is sent in batches (`detection.llm_batch_size`, default 10)

The whole taxonomy in one prompt is ~39,000 characters, and past a point that
request stops coming back at all. Measured against `openbmb/MiniCPM5-2B`, same
120-character input:

| prompt | calls | result |
|---|---|---|
| whole taxonomy (51 entities, 39,000 chars) | 1 | **no response inside 5 minutes** |
| 10 entities per batch (~12,000 chars) | 6 | 12–72s each, replies 1.4–7KB |

It is not request size — a 41KB body to the same endpoint answers in 3.4s with
a 4-token budget. It is that the model spends its whole completion budget
reasoning over a category list it cannot hold at once, and finishes on
`length` having emitted no answer.

So `llm_layer.detect()` splits the taxonomy into batches, sends each against
the **same chunk** (`detection.llm_batch_parallel` of them at a time), and
collates the findings. Set `llm_batch_size: 0` to go back to one call with
everything in it — a larger model has no reason to pay for several round trips.

**A batch is told it is one pass of several**, and to skip anything outside its
own categories. This is the difference between the feature working and not.
Given the ordinary "report it as `reference_id` if nothing fits" rule, a batch
holding ten categories still has to decide what to do about every other kind of
sensitive data it can see — and a reasoning model genuinely thinks it through.
One observed reply spent 13,000 characters deliberating over a PAN, an Aadhaar
and a phone number, none of them in that batch, before settling on
`reference_id` for all three: the whole budget spent on work another batch was
already doing, producing a confident wrong type. With the scope rule, the same
batch answers in 26s with 2,300 characters. Batched prompts are therefore not
offered `reference_id` at all.

Collation keeps **one entity per value**. Two batches can still name the same
span differently, so a specific type beats `reference_id`, and between two
specific types the first wins and the disagreement is logged — that is a real
signal about overlapping definitions, not noise.

`json_parse` strips `<think>…</think>` before parsing, which matters more than
it sounds: the array regex is greedy, taking from the first `[` to the last `]`
anywhere in the response, and reasoning prose is full of brackets. A reply
whose deliberation mentions `[a, b, c]` would otherwise parse to garbage even
though its actual answer was fine. A response that is *only* reasoning is
reported as such rather than as an empty result.

### Merge, cluster, vote

Cross-layer merge unions the **set** of layers each entity was found by — not
a score. `app/pipeline/voting.py` turns that set into a bucket via
`config.yml`'s `confidence_rules` (fully configurable — see below):

| layers found | bucket | why |
|---|---|---|
| regex + ner + llm | **high** | all three agree |
| llm + regex, or llm + ner | **high** | independent LLM read + one pattern layer |
| regex + ner (no llm) | **medium** | both are pattern/statistical matchers that fail in *correlated* ways — see the IFSC example above; two matchers agreeing on a span that is neither is not two independent signals |
| any single layer | **medium** | worth surfacing, not yet corroborated |

There is deliberately no "low" rule here — low is reached only by precision
control actively downgrading a medium candidate, never assigned up front.

`app/pipeline/clustering.py` then groups each type's candidate **values** by
shape (single-linkage over a character-class signature — `4827 9163 5502` and
`BQPKR7841M` are obviously different shapes; `4827 9163 5502` and
`1234 5678 9012` are obviously the same one). This is the evidence precision
control gets: which shape is dominant for a type in this document, and whether
a given candidate is an outlier from it.

### Precision control (`detection.precision_control`, default **true**)

A second, batched LLM call (`PRECISION_CONTROL_SYSTEM_PROMPT`) — but **only**
for candidates the llm layer did **not** already independently confirm
(regex-only, ner-only, or regex+ner). Asking the same model that already read
the chunk to read it again would just re-confirm its own first answer; this
targets exactly the candidates whose type assignment is still unverified.

Each candidate is sent with its current bucket and its cluster-evidence
summary, e.g. *"8 other values of this type look like 'AAAAdddddd'; this one
is shaped 'AAAAd0AdddddA' — an OUTLIER"*. A `confirmed: true` upgrades the
bucket one step, `false` downgrades it one step
(`app/pipeline/precision_engine.upgrade`/`downgrade`). A candidate the response
doesn't mention (e.g. dropped from a truncated array) is left unchanged rather
than guessed either way.

`finalize` then drops anything left at **low** — which, by construction, can
only be a candidate precision control actively downgraded, never one no layer
or stage ever reviewed.

### Confidence rules are configurable (`confidence_rules` in config.yml)

```yaml
confidence_rules:
  high:
    - [regex, ner, llm]
    - [llm, regex]
    - [llm, ner]
  medium:
    - [regex, ner]
    - [regex]
    - [ner]
    - [llm]
```

Each bucket is a list of layer-combinations (any of `regex`/`ner`/`llm`). A
missing or malformed section falls back to exactly the defaults above
(`app/pipeline/voting.load_rules`) rather than crashing startup or silently
treating every candidate as medium.

### `llm_provider` config
One provider, shared by both the llm layer and precision control — previously
two near-identical configs (`llm_provider`, `gpu_llm_provider`) drove two
near-identical LLM calls per chunk for what was really one signal.
```yaml
llm_provider:
  provider: litellm | ollama | bedrock
  model: "..."
  url: "..."            # litellm/ollama base url
  region: "us-east-1"    # bedrock only
  granted_by_role: false # bedrock only — true = use the host's IAM role, no keys
  timeout_s: 60
  max_tokens: 4096
  reasoning_effort: low  # see "Reasoning models and max_tokens" below
```
Secrets (`JGS_LLM_API_KEY`, `JGS_AWS_ACCESS_KEY_ID`, `JGS_AWS_SECRET_ACCESS_KEY`,
`JGS_AWS_SESSION_TOKEN`, `JGS_SECRET_KEY`, `JGS_SECRET_PASSWORD`) come from
`.env` — copy `.env.example` and fill in only what your chosen provider needs.

### Prompts and labels (`app/core/prompts.py`)
Every system prompt and label list handed to any model — the canonical
entity-type vocabulary (derived from the taxonomy above), `GLINER_PII_LABELS`
(model_1 — every taxonomy entity's display name, unioned with the pre-taxonomy
curated label set for phrasing variants GLiNER responds well to),
`MODEL_2_LABELS` / `MODEL_3_LABELS` (model_3 currently mirrors
`GLINER_PII_LABELS`; model_2 stays an empty placeholder until it's a
label-taking checkpoint), `PRESIDIO_ENTITIES` (the regex + ner layers),
`DETECTION_SYSTEM_PROMPT` (the llm layer — embeds every taxonomy entity's full
definition, not just its name), `PRECISION_CONTROL_SYSTEM_PROMPT` (precision
control, evidence-aware — given cluster shape evidence and the same full
definitions, not just the bare candidate and a name), and
`ANONYMIZE_SYSTEM_PROMPT` — lives in this one file. Nothing else in the
codebase should hardcode a prompt or label list.

### Entity context (`context` field on every API response)

Every `EntitySummary` in the API response now carries a `context` list,
index-aligned with `entity_value` — the ~10-15 words of surrounding text an
entity was found in, verbatim from the source. It is populated for:

- every entity the **llm layer** found directly (it already reads the whole
  chunk, so `DETECTION_SYSTEM_PROMPT` asks it for a `context` quote alongside
  each value), and
- every entity that went through **precision control**, confirmed or rejected
  alike (`PRECISION_CONTROL_SYSTEM_PROMPT` asks for the same, regardless of
  the verdict).

For anything else — a plain regex+ner agreement the llm layer never had to
look at — `context` is `null`, not a made-up value.

`app/pipeline/context_window.py`'s plain substring window (±60 chars around
the value in its origin chunk) is the deterministic fallback used whenever a
model omits `context`, hallucinates one that doesn't actually contain the
value, or the call fails outright — so the field is never silently missing
for an entity that qualifies for it just because one particular call had a
bad day. It is never used to invent context for an entity that doesn't
qualify (plain regex+ner-confirmed types precision control skipped
entirely).

### Anonymisation (`contextual_anonymisation`, default **true**)
- **true**: LLM invents a contextual, format-preserving replacement
  (`app/core/prompts.py: ANONYMIZE_SYSTEM_PROMPT`), same idea as the
  existing jarvis_server PII pipeline.
- **false**: tag-based — `<type>randomstring<type>` per entity, stable across
  calls for the same value (via the pool).
- **De-anonymisation** is identical in both modes: a caller-scoped in-memory
  pool (`app/services/pool_store.py`) maps anon → original; `/deanonymise`
  reverses it. The pool is keyed by a `pool_key` the caller controls (e.g.
  jarvis_server passes its own user/session id) — de-anonymising later
  requires the same key.

### Models behind a TLS-inspecting proxy

If your network runs a TLS-inspecting proxy, HuggingFace downloads fail certifi's
verification and the CPU ensemble silently ends up empty:

```
SSLCertVerificationError: self-signed certificate in certificate chain
ERROR jgs.pipeline: failed to load ensemble model model_1
INFO  jgs.pipeline: CPU ensemble ready: []
```

The service still starts, so this reads as a healthy boot with no local models.

```bash
bash scripts/setup_models.sh
```

That captures the CA your proxy actually presents, combines it with certifi into
`config/ca-bundle.pem`, and pre-caches every enabled `ner_ensemble` model.
Verification stays **on** — the proxy is not an attacker, it is simply absent
from certifi's trust store. `start.sh` picks the bundle up on later runs and
warns when `detection.ner_layer` is on with an uncached model, so the download
never gets attempted mid-startup.

`--insecure` disables verification for the download as a last resort. Model
weights are executable content, so fetching them over a connection you cannot
authenticate is a real risk — use it only on a network you trust, and re-run
without it once the proxy CA is reachable.

`config/ca-bundle.pem` is gitignored: it contains your organisation's internal CA.

### Reasoning models and `max_tokens`

`gpt-oss` and o-series models spend completion tokens on reasoning before
emitting content. At the gateway default, `gpt-oss-20b` consumed its entire
4096-token budget reasoning and returned **empty content** with
`finish_reason=length`, so every LLM detection stage reported zero entities on a
document full of them.

Raising the cap does not fix it — reasoning expands to fill whatever it is given:

| setting | result |
|---|---|
| default | `finish=length`, content empty, **0 entities** |
| `max_tokens: 16384` | `finish=length`, partial array, **0 entities** |
| `reasoning_effort: low` | `finish=stop`, valid array, **33 entities** |

So `llm_provider.reasoning_effort` should be `low` **for a reasoning model**.

**On a NON-reasoning model it must be `""`.** It is not merely ignored there —
it actively breaks output. Measured on `google/gemma-4-E4B-it-qat-w4a16-ct`
against an identical prompt:

| setting | latency | result |
|---|---|---|
| `reasoning_effort: low` | 11.5s | replies `"thought\nThinking Process:…"` — a reasoning-style preamble, **not parseable JSON**, so every stage saw 0 entities. It leaked verbatim into `/guardian/scan`'s `reason` field. |
| `reasoning_effort: ""` | 5.5s | clean JSON array, all entities found |

It doubles latency *and* destroys parsing. **Change this whenever you change
`model`** — it is the single most common cause of "the pipeline suddenly
detects nothing". Raise `max_tokens` only if responses are genuinely long
rather than reasoning-bound.

Two guards were added alongside it, because the original failure was invisible:

- A `finish_reason=length` response is now returned as **failed** (`ok=False`)
  rather than as an empty success. Reported as success it made every stage look
  like it had found nothing.
- `app/pipeline/json_parse.py` salvages complete objects from a truncated array
  and logs how many were recovered. A parse failure writes `UNPARSEABLE` or
  `SALVAGED n object(s)` to the pipeline trace, so it can never again be
  mistaken for a clean empty result.

### Per-request pipeline trace

`logs/jarvis_guard_server_pipeline.log` records what every stage did to every
request, keyed by a request id so one request greps end to end.

```
[400e1f] REQUEST  start endpoint=/api/v1/entities/scan body_bytes=110
[400e1f]   chunking           in=98 chars -> out=1 chunk(s) (chunk_chars=4000)
[400e1f]   chunk 1/1          len=98
[400e1f]     regex            in=0 -> out=4  (+4) 90ms
[400e1f]     ner              in=0 -> out=9  (+9) 210ms
[400e1f]   precision_control  3 of 12 candidate(s) lack an independent LLM read
[400e1f]     precision_control in=3 -> out=3  (+0) 1800ms
[400e1f]   merge              in=12 -> out=12 (cross-chunk dedupe)
[400e1f]   finalize           kept=9 dropped_low=3
[400e1f] REQUEST  end 4514ms status=200
```

A layer that did not run says so and why, which is the point — "found nothing"
has several causes and they were previously indistinguishable:

```
    regex             SKIPPED (detection.regex_layer=false)
    ner                SKIPPED (detection.ner_layer=false)
    llm                SKIPPED (detection.llm_layer=false)
    precision_control  SKIPPED (detection.precision_control=false)
    cpu_ensemble       SKIPPED (detection.ner_layer=true but no adapter loaded
                                (model download failed? see startup log))
```

A stage that raises is logged as `ERROR <type>: <msg>` and the exception still
propagates, so a failure leaves a record rather than a gap.

With `pipeline_trace_values: true` each stage also lists the entities it emitted
(bucket, type, value, **and — for the regex/ner layers — every recognizer that
produced it**, e.g. `[presidio:pattern:pan, presidio:SpacyRecognizer,
model_1]`), which is how you attribute a false positive, or a "why isn't X
showing up," to the exact recognizer that did or didn't fire. This is what
makes Presidio's own contribution attributable rather than folded silently
into an undifferentiated `regex`/`ner` line — its patterns show up as
`presidio:pattern:<slug>` (our own taxonomy-driven recognizers) or
`presidio:<BuiltInName>` (its own built-ins), and its NER half as
`presidio:SpacyRecognizer`, distinct from the GLiNER/token-classification
ensemble's `model_1`/`model_3`. Those values are the PII being detected — same
exposure as `llm_log_raw`, so the file is `0600` and never goes to stdout. Set
it to `false` to keep counts, timings, types and skip reasons without content.

| key | default |
|---|---|
| `logging.pipeline_trace` | `true` |
| `logging.pipeline_trace_values` | `true` |

### LLM / SLM trace log

Every LLM call (litellm / ollama / bedrock) and every SLM call (GLiNER,
token-classification, Presidio) is traced to `logs/jarvis_guard_server_llm.log`,
with the raw request and response bodies.

The trace sits in `app/pipeline/llm_providers/factory.chat()` rather than in each
provider, because that function is the single funnel every LLM call passes
through — including the guardian agents. One call produces one request/response
pair regardless of which provider serves it. SLM traces wrap each adapter in
`app/models/registry.run_ensemble()` plus `presidio_adapter.predict()`.

Each entry is labelled with a task: `scan`, `mask`, `extract` (guardian agents),
`pii_direct_detect`, `pii_rescore`, `gpu_detect`, `anonymise`.

```
2026-08-20 21:26:36 LLM request  task=scan provider=litellm model=gpt-oss-20b temp=0.1 system_len=5245 user_len=358
2026-08-20 21:26:36 LLM request body task=scan:
  -- system --
  ...
  -- user --
  ...
2026-08-20 21:26:37 LLM response task=scan ok=True 1676ms resp_len=7
2026-08-20 21:26:37 LLM response body task=scan:
ALLOWED
```

Config (`config/config.yml`):

| key | default | meaning |
|---|---|---|
| `logging.llm_log` | `true` | write the trace file at all |
| `logging.llm_log_raw` | `true` | include full prompt/response bodies |
| `logging.llm_log_max_chars` | `20000` | per-entry truncation |

**This file contains the sensitive data the pipeline exists to detect.** An
Aadhaar number, a card number, or an API key that passed through a scan appears
in it verbatim. Accordingly it is written to its own file (never stdout, which
tends to reach journald / docker logs / a log shipper), created `0600`, and
`llm_log.propagate` is set `False` so bodies cannot leak into the stdout stream.
Set `llm_log_raw: false` outside local debugging — timings, response lengths and
ok/error status are still recorded without the content.

One practical note: reading this file through a shell that has Guardian hooks
installed feeds its contents back through the scanner, which then logs those
lines again inside a new request body. Read it with the hooks off, or expect
echoes.

## Concurrency — the pipeline runs off the event loop

Every route is `async def`, but the pipeline underneath is synchronous: CPU-bound
spaCy/GLiNER/Presidio inference plus a **blocking** HTTP call to the LLM
(`llm.invoke(...)`, not the async variant). Calling that straight from a
coroutine pins the single uvicorn event loop for the whole request, so nothing
else is served meanwhile.

That was observed, not theorised:

- A `/health` probe **timed out after 5s** while one `/anonymise` was in flight —
  the loop could not answer a route that does no work at all.
- `jarvis_server`'s `/guardian/inspect` fires the credential scan and the PII
  scan **concurrently** precisely so it pays the slower chain rather than the
  sum. Both land here; both blocked the same loop, so they **serialised**,
  turning an expected ~max(36s, 144s) into their sum and blowing
  `JARVIS_GUARD_SERVER_TIMEOUT`. `jarvis_server` then logged the whole thing as
  `guard server unreachable: timed out` and fell back to a `backend_ok=False`
  verdict that reads exactly like "nothing found".

`app/api/offload.py` moves the work to a worker thread:

- `run_blocking(fn, …)` — frees the loop.
- `run_detection(fn, …)` — same, plus a cap on how many **model-touching**
  pipelines run at once (`JGS_DETECTION_CONCURRENCY`, default 2). The models are
  loaded once at startup, so there is no lazy-init race, but a Presidio/spaCy
  analyzer is not documented as safe for unlimited concurrent inference and each
  in-flight run costs its own peak memory.

The credential gate (`/guardian/*`) uses plain `run_blocking` on purpose: with
`guardian.ner_scan: false` it is an LLM call only and touches none of those
models, so it must not queue behind a detection run.

Measured after the change: `/health` answers in **1–2 ms** during a 41s
detection, and a concurrent `/guardian/scan` returns in 2.1s instead of queueing.

## Auth — app_key / app_secret

Every `/api/v1/*` call except registration requires `X-App-Key` +
`X-App-Secret` from a registered app. There's no shared/global secret — each
caller (jarvis_server, or anything else) gets its own pair:

```
POST /api/v1/apps/register   {"app_name": "jarvis_server", "expiry_days": 365}
  -> {"app_key": "jgsapp_...", "app_secret": "jgssec_...", "expires_at": ..., ...}
```

`/apps/register` itself is unauthenticated (nothing else exists yet to
authenticate a first call with) — restrict network access to it if that's a
concern for your deployment. The `app_secret` is returned exactly once; only
its SHA-256 hash is ever persisted, in **`db/app.json`** (path configurable
via `config.yml: apps.db_path`, gitignored — it's runtime state, not code).
Each entry tracks `usage_count` / `last_used_at`, and `expires_at` is
enforced on every call. See `app/services/app_registry.py`.

## APIs (all under `/api/v1`)

| Endpoint | Auth | Purpose |
|---|---|---|
| `POST /apps/register` | none | mint an app_key/app_secret pair |
| `POST /sensitivity/scan` | app_key/app_secret | has sensitive data? which types, how many |
| `POST /scan-mask` | app_key/app_secret | scan + mask in one call (one-shot, not reversible) |
| `POST /mask` | app_key/app_secret | caller supplies exact entities to mask, no detection |
| `POST /entities/scan` | app_key/app_secret | detect PII/PCI entities (types + counts) |
| `POST /anonymise` | app_key/app_secret | reversible anonymisation, returns `pool_key` |
| `POST /deanonymise` | app_key/app_secret | restore original values using a `pool_key` |
| `POST /guardian/scan` | app_key/app_secret | credential gate — `{blocked, reason, backend_ok}` |
| `POST /guardian/extract` | app_key/app_secret | exact credential literals to mask |
| `POST /guardian/mask` | app_key/app_secret | content with credential values replaced |
| `GET /health`, `GET /config` | none | ops/debug |

`/anonymise` also returns `mapping` (original → replacement) so a caller can
persist the pairs for its own de-anonymisation record and audit log.

Every scan-shaped response returns entities as:
```json
[{"entity_type": "email", "count": 2, "entity_value": ["a@x.com", "b@y.com"]}]
```

## Design notes / assumptions made where the spec left a judgment call
- "3 tiny models" ensemble: implemented as N config-driven, independently
  toggleable adapters (currently 3 populated, but the list can grow/shrink)
  rather than a hardcoded trio — per explicit instruction to make the model
  list and count configurable.
- Credit/debit card share one `payment_card` regex + Luhn check — the two
  are only distinguishable by which account issued them, not by format.
- The "at least one model reports > 85%" medium-bucket rule only makes sense
  if "high" requires the WHOLE ensemble (not just the models that fired) to
  agree above 60% — silent ensemble members are zero-padded into the score
  vector before bucketing. See `entity_match.EntityCluster.padded_scores`.
- Chunking is now done server-side (chunk_chars/batch_size in config) since
  callers send raw text, not pre-chunked batches like the old client-side
  jarvis_server PII flow.
- `/apps/register` has no auth of its own — anyone who can reach the port can
  mint a pair. Fine for a service reachable only from trusted internal
  callers; put it behind a network boundary (VPC/firewall/reverse-proxy
  allowlist) if that's not your deployment.
- Reversible anonymisation/de-anonymisation needs a caller-supplied identity
  to scope the pool; none of the 5 named APIs carry one, so `/anonymise`
  accepts an optional `pool_key` (auto-generated and returned if omitted) and
  `/deanonymise` requires it back.

## Running

```bash
cp .env.example .env   # fill in secrets for your llm_provider
./start.sh             # [port] optional; defaults to server.port in config.yml
```

`start.sh` creates the virtualenv and installs dependencies on first run, then
prints which detection stages are actually enabled before it binds — a scan that
finds nothing is far more often a disabled stage than a broken model.

**Always start from the project root** (`start.sh` does this for you with a `cd`).
`Secrets` in `app/core/config.py` reads `env_file=".env"` *relative to the working
directory*, so launching from anywhere else resolves `JGS_LLM_API_KEY` to an empty
string. The service still answers `/health` — so it looks up — while every
LLM-backed call fails `401 "No api key passed in"` and detection silently returns
nothing. That exact failure is how this script came to exist.

Manual equivalent, if you need one:

```bash
cd /path/to/jarvis_guard_server        # not optional, see above
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8600
```

`config/config.yml` sets `server.host` to `0.0.0.0` by default, which is
reachable from the network. This service has no TLS, holds your LLM credentials,
and its trace log can contain raw PII — set it to `127.0.0.1` unless a reverse
proxy terminates TLS in front of it. `start.sh` warns when it sees `0.0.0.0`.

## Tests

```bash
.venv/bin/pytest tests/ -q
```
Covers chunking, entity clustering (shape-clustering + evidence), the
confidence-vote rules (including a custom `confidence_rules` override), the
taxonomy-driven Presidio recognizers (PAN/Aadhaar/GSTIN/IFSC/bank-account/CVV/
AWS key/private-key-block — tested directly against `analyze()`, no spaCy
model needed, each built from `app/core/entity_taxonomy.py` rather than a
named per-type class), the regex bank (including Luhn validation, generated
from the taxonomy), the full graph pipeline end-to-end with all three layers
and precision control mocked — including that `context` lands on an entity
regardless of the precision-control verdict, and survives from the llm layer's
own read to the final output — and API-shape smoke tests for all 5 endpoints.
None of the above needs a model download or a live LLM.

Actually loading and running the real ensemble/Presidio/LLM stack was verified
directly in-process for this taxonomy rewrite (not via the automated suite):
with the default config, GLiNER (`model_1`), deberta-ai4privacy (`model_3`),
and the spaCy `en_core_web_lg` engine all loaded and produced results; 53
taxonomy-driven pattern recognizers registered at startup; and a live
`/api/v1/entities/scan` call against a synthetic multi-entity document
(name, DOB, address, PAN, Aadhaar, bank account, IFSC, card number + CVV +
expiry, salary, an AWS access key, email, phone) correctly typed and returned
15 distinct entity types, each carrying a verbatim `context` quote. The
pipeline trace log for that same request confirmed the "Presidio not showing
up" fix directly: `regex`/`ner` lines now name the exact recognizer behind
every hit (`presidio:pattern:pan`, `presidio:UsBankRecognizer`,
`presidio:SpacyRecognizer`, `model_1`, `model_3`, ...) instead of an
undifferentiated layer name.
