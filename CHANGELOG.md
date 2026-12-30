# Changelog

All notable changes to this project are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **docs/CPU.md** — running with no GPU at all, measured rather than
  estimated: the default configuration is 1.2 GB and 15.3 ms for a dense
  390-character record on an Apple M3 laptop, and `JG_NER_LAYER=false` takes
  that to 312 MB and 3.9 ms while keeping every entity that has a rule. Sets
  the three configurations side by side with what each finds, including the
  144x-time-for-3x-recall trade the GLiNER ensemble asks for on a CPU.

- Anonymisation now matches a surrogate to what it replaces: region, gender,
  date tense and written form. An entity type names its own country, and the
  document votes from its entity mix, so a name no vocabulary recognises
  still gets a replacement from the right place. See
  docs/ANONYMISATION.md#matching-the-replacement-to-what-it-replaces.
- **docs/MODEL_HOSTS.md** — the configuration for both model hosts, so either
  can be run on its own: every `ner_server` and `kev.serve` flag, what
  `NAME=PATH` means and why it is two things, which `KEV_*` overrides exist
  and why none of them is set, warm-up and readiness, binding to the docker
  bridge rather than `0.0.0.0`, and the four engine variables that point at
  them.
- The PII playground now says when a scan verdict came from the duplicate
  cache rather than the ensemble — a cached verdict reports entity types and
  withholds values, so without this the panel read as a scan that found
  nothing and the timing read as a very fast model.

- **The NER ensemble can run on a GPU without a 9 GB image.** `ner_server`
  holds the checkpoints in a process that owns the card and answers the engine
  over HTTP; `JG_NER_SERVER_URL` points the adapters at it, and without that
  variable nothing changes. Measured on an L40S, per 1.1 kB chunk: the
  contextual model goes 1203 ms -> 8.3 ms, a seven-model folder scan goes
  17.3 s -> 3.1 s, and the engine's resident memory goes 13.3 GB -> 1.19 GB.
  fp16 against fp32 over seven checkpoints and 15 texts lost nothing (351 hits
  -> 352). Standard library only, so it runs in whatever CUDA environment the
  host already has. See docs/GPU.md.
- Unit templates in `deploy/systemd/` for the NER host and the KEV
  precision-control host, so neither depends on a `nohup` surviving.

- **Project scanning.** `jarvis-guardian --security-scan [FOLDER]` walks a
  project, sends it to the server and publishes a report under **Security
  scans**. Reports carry the user, email, device id, hostname, OS,
  repository, branch and folder path, and are filterable by severity and
  kind. Exits non-zero when a credential is found, so CI can gate on it.
  Server-side repository and org scanning is in the tree but ships off,
  behind `JG_CP_REPO_SCAN_ENABLED`.
- **Documents are read, not skipped.** Office files, PDFs, images and mail
  go through Apache Tika in its own container, with OCR for the ones that
  are pictures. Before this a folder of contracts scanned *clean*, because
  none of it survived a UTF-8 decode. Tika is Java and cannot be embedded in
  a pip-installed agent, so the agent uploads the bytes — for these formats
  the document itself leaves the machine, which a source scan never did.
  `JG_CP_TIKA_URL=` empty switches extraction off and documents are then
  reported as skipped rather than scanned.
- **Reports are a folder tree.** Each folder carries its own files and
  everything beneath it: sensitive files out of total, severity counts and
  the labels present, down to the file and its findings. The scan now
  records every file it looked at, not only the ones that held something, so
  "nothing in this folder" can be told apart from "nothing in this folder
  could be read".
- **Sensitivity labels.** What this organisation calls sensitive. PII, PCI,
  PHI and Secrets are seeded as labels from the taxonomy's `category`
  column; admins can add their own at `/labels` and map entity types onto
  them. A label's severity overrides the taxonomy's, and a file counts as
  sensitive when a label that counts claims something in it. A finding no
  label claims is shown as **unlabelled** rather than guessed at.
- **One design system for the portal.** The scan pages carried their own
  dark theme while the dashboard had a light one, so moving between them
  felt like moving between two products.
- **A secrets detector.** The 89 trained entities are PII, PCI and PHI —
  none is a credential, which is why the engine reports `degraded` for the
  `secret` category. `scanning/secret_bank.py` adds sixteen
  issuer-anchored patterns plus one generic high-entropy rule that requires
  a credential-shaped name and skips placeholders. Severity comes from the
  taxonomy's own `risk` column rather than a new scale.
- **Duplicate-scan cache.** Text of 1000 characters or more is
  fingerprinted with [jarvis-dedup](https://pypi.org/project/jarvis-dedup/)
  ≥ 0.4.0 and a repeat is answered from the previous verdict. Fingerprints
  and entity *types* only — so a hit cannot serve `mask` or `anonymise`,
  which need the spans, and `?no_cache=1` forces a real scan. Off with one
  log line if the library is absent or too old.
- **The ensemble's vote.** A detection found only by the NER layer is kept
  on one of three rules — one model above 90% with the adjudicator
  agreeing, two above 80% with the adjudicator agreeing, or three above 80%
  regardless — gated on the entity's published F1. See `docs/MODELS.md`.
- **`users.email`**, settable at `POST /api/v1/users/me/email`, so a scan
  report can be addressed to a person rather than only to a session.

### Fixed

- **The duplicate-scan cache forgot its corpus on every restart, and left the
  store write-locked.** `Deduper.add_text` upserts the fingerprint without
  committing -- in jarvis-dedup 0.4.0 only `add_folder`, `add_files` and
  `close()` call `store.save()` -- and a server never calls `close()`, so
  every row sat in the backend connection's open transaction. Nothing showed
  it in-process, because that same connection reads its own uncommitted rows,
  so a scan and its repeat behaved correctly end to end. What it cost was
  everything either side of the process: a deployed engine held 6 rows in the
  verdicts table against 0 in the fingerprint store, so no document scanned
  before the last restart was ever recognised again, and the open transaction
  held SQLite's write lock for the life of the process, which is why a second
  reader-writer of the same store got "database is locked". `remember()` now
  saves under the same lock as the index, and a jarvis-dedup without `save`
  turns the cache off rather than running it blind. The side store asks for a
  250 ms busy timeout instead of sqlite3's 5 s default, which is far too long
  to hold the event loop for an optimisation.

- **The NER ensemble reported pieces of a value as values of their own.**
  Scanning one line on the playground, `sarah.carter@example.com` came back
  as six further entities as well: `sarah`, `carter`, `example` and `com` as
  postal addresses, `sarah.car` and `example.com` as URLs. The digit runs
  inside a phone number and a card number came back as PIN blocks -- `0132`,
  `4111`, `1111`. Each piece became its own anonymisation target, and
  mapping `com` to a street address rewrites the word wherever it appears,
  so the de-anonymised document no longer matched the original. A span that
  lies wholly inside another span of the same chunk is now dropped. The rule
  is on OFFSETS, not substrings -- `com` elsewhere in the document is a
  different span and is judged on its own -- and the regex layer's matches
  are given to the guard as context, since the email, phone and card it was
  cutting from are all entities that layer matches whole. Containments the
  pipeline relies on are listed and kept: an email's domain, a URL's host,
  the city, state and postcode inside a postal address. Two sub-models
  spanning one entity differently ("Priya Sharma" against "Priya") are
  untouched -- that is clustering's business, and dropping the shorter span
  would turn a two-model agreement into a one-model guess.
- **`card_pin_block` matched any four-to-eight digit run.** Besides the
  anchored form that requires an "OTP"/"PIN" word, the entity carried a bare
  `\b\d{4,8}\b`, which matches very nearly every number in any document:
  the last group of a phone number, four digits out of a card, a ZIP, a PIN
  code, a year. It is the most common confusion in docs/BENCHMARK.md --
  against `phone_number` four times over, against `in_pin_code` three to
  five. `matches()` does not apply `label_required`, having only the value
  and not the text around it, so that gate could not help the two callers
  that ask whether a value proves its own type. The bare alternative is
  gone; the anchored one, which still reports the digits and not the label,
  is what carries the entity -- as it already does for the equally shapeless
  `card_verification_code`.

- All twenty purpose-built surrogate generators were unreachable. They were
  keyed `pan`, `aadhaar_number`, `payment_card` while the shipped taxonomy
  calls the same entities `in_pan`, `in_aadhaar` and `payment_card_number` —
  zero of the twenty matched, so every structured identifier fell through to
  the detection regex and was generated from whatever that pattern tolerates.
  A card surrogate could come out as `4925xXXxXXXXx2280`, because the card
  rule also matches partially masked cards, and Aadhaar values carried no
  valid Verhoeff digit. The checksum code was all present and none of it ran.
- Two test modules import the control plane and so need its Postgres driver,
  which the engine's requirements do not carry. In the engine CI jobs they
  failed at collection, which aborts the run before any test executes.
- **A signed-in agent could never start a scan.** `username` was popped from
  `**meta` inside an `or`, so the pop was short-circuited exactly when the
  caller *was* identified and `create_scan` received the argument twice.
  Every scan from a signed-in agent died on the first call.
- **Extracted documents were read and then thrown away.** Entity detection
  only ran on `PROSE_SUFFIXES`, and `.docx` is not one — so Tika extracted a
  contract, handed it over, and the gate dropped it. The report showed the
  document as extracted with zero findings.
- **A file the engine never examined was reported as clean.** The engine
  client reports a refused call as an `{"ok": false, "error": ...}`
  envelope rather than by raising, and a refused call carries no
  `entities` key -- so reading entities off it gave `[]`, which is the same
  answer as "there is nothing in this file". When the engine answered 401
  on service credentials it had just re-issued, a folder of PAN and Aadhaar
  numbers reported "No secrets or sensitive data found"; the same scan a
  minute later found eleven. A refusal is now unavailability, not a
  verdict: the file is reported as not scanned, in the report and in the
  agent's summary, and the secrets found by local regex still stand. The
  agent's file count no longer drops the files it could not read.
- **A deploy that changed only CSS or JS was invisible.** Static assets went
  out with no `Cache-Control` at all, so a browser kept the previous
  release's stylesheets and scripts and ran them against the new release's
  markup. They are now sent `no-cache` and their URLs carry a version
  derived from the assets themselves.
- **The dashboard header broke its own labels.** Eight buttons in one
  unwrapped row; past the available width the browser wrapped the text
  inside them, so "Get the app" rendered on three lines. The four
  destinations are one nav group now, identical on every page.
- **The scan pages' JavaScript was blocked by our own CSP.** They shipped
  their code in inline `<script>` blocks against a `script-src 'self'
  'unsafe-eval'` policy, so the browser refused to run any of it and the
  pages rendered as empty shells. The code moved to `static/js/`, and two
  tests now guard it.
- **The table header sat on the first row.** `.card.flush` sets
  `overflow: hidden`, which makes the card itself the scrollport for a
  sticky child.

- **Label routing.** Every NER slot shipped `labels: taxonomy`, so all eight
  adapters were asked for all 89 entity names — including the pattern-only
  checkpoint, which was consequently emitting contextual entities it was
  never trained on. Slots now default to their own group, 31 pattern and 58
  contextual, matching the published grouping exactly.
- **The agent's `--configure` prompt** suggested port 7534, which nothing
  has ever listened on. It now names 8610, the port the control plane
  actually publishes.
- **Repeated review dialogs on MCP reads.** One logical read is a chain of
  calls — list, search, open, page — and every one fired a prompt. Calls
  with no substantive content, and content already reviewed this session,
  are now skipped. Directory listings are still reviewed.

## [2.5.0] — 2026-12-24

Measurement. Every precision backend and the Seclore NER checkpoints were
run through the real pipeline on a GPU host rather than described, and the
pipeline was tuned on what came back.

### Changed

- **The shipped taxonomy is now the 89-entity trained list.** It is the
  vocabulary the Seclore GLiNER and decision checkpoints were trained on:
  60 personal, 22 health and 7 payment-card entities for India and the USA.
  Asking a fine-tune in the ids it was taught is worth 20 points of accuracy
  on its own — kev scores 70% against the broader list and 90% against this
  one, with the same weights. `JG_TAXONOMY_DIR=config/entities` selects the
  broader 133-entity set, which adds secrets, technical, financial, legal
  and Saudi entities.

  **The credential gate depends on that choice.** It blocks on entities whose
  category is `secret`, and the 89-entity list has no such category, so under
  the default it is enabled and holds nothing back. `/health` now reports
  that as `degraded` instead of letting it pass unnoticed. Set
  `JG_TAXONOMY_DIR=config/entities` to get credential blocking.

- `JG_TAXONOMY_DIR` is now honoured everywhere the entity set is read — the
  loader, the portal, `app.cli seed`, the reset button and
  `scripts/gen_entity_docs.py`. Two of those read a fixed directory before,
  so the published entity list could describe a set the scanner never loaded.

- `reload_taxonomy()` now rebuilds everything derived from the taxonomy: the
  compiled regex bank and the model-label alias table, both of which were
  built once at import. Editing a pattern in the portal published a new
  definition over the old compiled regex, and adding a pattern entity took
  the whole regex layer down — Presidio indexes its recognizers by slug, so
  the new slug raised `KeyError` while the analyzer was being built and every
  entity then scored zero.

- Presidio is asked only for the built-in labels the loaded taxonomy can type.
  Italian, Polish and Finnish national identifiers have no equivalent among
  Indian and US entities; running those recognizers produced findings typed
  `reference_id`. The alias table also resolves across vocabularies now, so
  `PERSON`, `LOCATION` and `US_PASSPORT` land on `person_name`,
  `postal_address` and `us_passport_number` rather than falling through.

### Fixed

- **A UPI ID no longer claims every email address.** Its pattern was
  `name@host` with no exclusion, so `priya@example.com` matched as a UPI
  handle as well as an email. A VPA addresses a bank handle, never a
  dotted domain.

- **A payment card is no longer read as an Aadhaar VID or an IMEI.** Both
  matched a bare 15–16 digit run, which is the shape of a card number. Both
  carry context keywords and now require one.

- **A filename is no longer detected as a domain or a URL.** `src/net/client.py`
  matched the `domain_name` pattern (whose TLD alternation ended in a bare
  `[a-z]{2}`, and `py` is two letters) and Presidio's own UrlRecognizer, which
  accepts a scheme-less `name.tld`. In an IDE client that is close to the worst
  possible false positive: almost every coding prompt names a file, so almost
  every prompt was held for review over `README.md`. A host with a scheme, a
  `www.`, a path or a port is still detected.
- **A credential match reports the secret, not the label with it.**
  `Authorization: Bearer <token>` reported the whole header, so masking a shell
  command replaced the header name too and handed the IDE a command that could
  no longer run. Eleven label-prefixed patterns across the credential family
  now name their value half explicitly.
- **The entity portal lists definitions without an entity store.** Reads are
  served from the same seed the running taxonomy was loaded from, so a
  deployment with no `JG_DATABASE_URL` sees every entity, filters it and
  opens it in full. Writes still refuse, and the drawer says why rather than
  offering a Save with nowhere to land.
- **`JG_TAXONOMY_DIR` is honoured by `app.cli` too.** `seed`, `reseed` and
  the portal's "restore the shipped definition" button read the directory the
  engine actually loaded, not a hardcoded `config/entities/`.
- **The portal's category, jurisdiction, regulation, risk and enabled-only
  filters reach the engine.** The control plane forwarded only the search box,
  so every other filter re-fetched the same unfiltered list.
- **Anonymisation resolves a value's type by evidence.** The mapping is keyed
  by value, because de-anonymisation is a string replacement and one original
  maps to one replacement; when more than one layer claims the same literal
  under different types, the type whose regex matches the value now wins, so
  the surrogate always matches the entity it replaces.
- **Surrogate generation strips a context-anchored pattern's leading gap** as
  well as its keyword group, so `(?i:keyword)[\s\S]{0,60}?VALUE` yields a
  value of the shape `VALUE` describes.
- **The `llm` precision backend takes the documented candidate contract** —
  value and type — rather than also requiring `bucket` and `evidence`.

### Changed

- **`precision.backend` now defaults to `kev`** (kev v9,
  `seclore-decision-model-1`). On a ten-case probe it is the only *local*
  backend that never rejected a real value — `nli` rejects one, `laya` three.
  kev answers over HTTP, so when no kev server is reachable the pipeline falls
  back to `llm` if that layer is enabled and to `nli` otherwise, logging which
  it took.
- `allow_downgrade` stays `false`, now with the measurement behind it:
  adjudication lifts precision 0.437 → 0.628 but drops recall 1.000 → 0.732,
  ending below the plain baseline.

### Added

- **The Seclore checkpoints are named in `config.yml`** — six NER slots, the
  kev model and the NLI model. All ship `enabled: false`, because the repos
  are gated and a slot that cannot pull its weights fails at startup for
  everyone without access.
- `labels:` accepts `pattern` and `contextual` beside `taxonomy`, routing each
  model to the half of the taxonomy it was trained on. **Opt-in, because it
  measured worse**: splitting on "has a regex" gives 117 labels against 16 and
  raised false positives 75%. The split worth having is semantic, not
  structural.
- `docs/bench/` — the per-entity tables behind every number.
- `docs/screenshots/` — every control-plane screen, captured at 2× against a
  live engine, the dashboards carrying 44 real events across Claude Code,
  Cursor and Codex CLI.

### Measured

| | |
|---|---|
| Precision backends, on the trained entity list | `kev` v9 **90%** · `llm` 80% · trained `nli` 70% · `laya` 60% |
| Gold tier, baseline | P 0.667 · R 0.948 · F1 0.783 |
| Gold tier, + NER ensemble | P 0.437 · **R 1.000** · F1 0.608, all 51 entities covered |
| API surface | 25 passed, 0 failed |
| PII round trip | 14 types found, 13 replaced, 11 restored, byte-exact |

## [2.4.0] — 2026-12-23

One pipeline. The credential gate was a second detector with its own regexes,
its own prompt and its own graphs; anonymisation could only produce tags or
call an LLM that mode 1 does not have. Both now run on the pipeline everything
else runs on, and anonymisation gets realistic replacements that need no model.

### Added

- **Surrogate banks.** Each entity carries a bank of realistic fake values it
  is anonymised to (`surrogate_bank`, new column, migration `002`), editable
  in the entity editor and audited like any other definition change. A new
  `bank` strategy draws from it: no model, no network, so **mode 1 can
  anonymise readably for the first time**.
- `app/pipeline/surrogates.py` generates values to each entity's own
  definition — named generators apply the declared checksum (a generated card
  passes Luhn, an Aadhaar passes Verhoeff, an IBAN passes mod-97), family
  generators cover names/addresses/emails from curated vocabularies in the
  reserved `.example` namespaces, and the long tail is built from the value
  shape read out of the entity's own pattern.
- `python -m app.cli banks` fills every empty bank. Idempotent; `--force`,
  `--count`, `--entity`, `--seed`. Its report separates values the entity's
  own rule confirmed from values it could not judge, rather than rounding the
  two together.
- `anonymisation_strategy` (`JG_ANONYMISATION_STRATEGY`): `bank` (default),
  `tag`, `llm`. An unknown value is refused at startup, like an unknown mode.
- `guardian.categories` — which entity categories the credential gate blocks
  on, default `["secret"]`.
- `category` and `risk` on `TaxonomyEntry`; `docs/ANONYMISATION.md`.
- **`scripts/benchmark_entities.py`** — per-entity precision/recall/F1 over a
  hand-written gold corpus and over all 133 entities, scored against hard
  negatives, with published results in **`docs/BENCHMARK.md`**. It refuses to
  score if the models did not load rather than reporting a page of zeros.
- **`scripts/api_smoke.py`** — walks every engine route against a registered
  app with the real models loaded, checking what the responses mean rather
  than their shape. 25 checks, all passing.
- Tests for the three LLM providers, which had none. They mock the SDK and
  assert on what the provider asked it to do, so Bedrock, LiteLLM and Ollama
  are all covered without an account.
- 59 tests in all (`test_surrogate_banks.py`, rewritten `test_guardian.py`,
  `test_llm_providers.py`, label-mapping regressions).

### Fixed

- **Every person's name was reported as `reference_id`.** Presidio's spaCy
  recognizer emits `PERSON`, the pipeline explicitly asks for `PERSON`, and
  the alias table had no entry for it, so names normalised onto the catch-all
  for labels we did not anticipate. The span was still found, masked and
  anonymised — which is why it went unnoticed — but under a type the taxonomy
  does not define, matching no definition, no compliance mapping and no
  surrogate bank. `UK_NHS` and `AU_MEDICARE` now map onto
  `health_insurance_member_id` as well.
- **Four checksummed entities could never produce a detection.**
  `bank_routing_code` and `national_provider_identifier_npi` handed the whole
  match — label included — to the checksum, and `luhn` was hardcoded as the
  *card* validator requiring 13–19 digits, so the 10-digit `saudi_national_id`
  and `saudi_iqama_number` always failed. Both silent. The card-specific
  handling is now `luhn_card`; all four score F1 1.000.
- **`pip install laya`, as `requirements.txt` instructed, broke the engine.**
  laya needs transformers >= 4.48, pip resolves to transformers 5.x, and that
  requires torch >= 2.6 against a pinned 2.4.1 — so transformers disables
  PyTorch and the NER ensemble, the `nli` backend and laya itself all stop
  loading, each with its own unrelated-looking warning. Documented install is
  now `pip install laya "transformers>=4.48,<5"`, and startup reports the
  condition once in terms of its cause.

### Changed

- **The precision check is now OFF by default in mode 1.** It shipped on in
  2.3.0. The local adjudicators were measured rejecting real PII, which is
  why they are confirm-only; a stage that cannot be trusted to delete a
  finding, and that costs a model download and latency per candidate, should
  be switched on deliberately. `JG_PRECISION_CONTROL=true` enables it,
  `JG_PRECISION_BACKEND` picks the adjudicator. Mode 2 is unchanged.
- **The credential gate is a view over the detection pipeline.** It selects
  findings by entity category instead of running rules of its own, so the 14
  shipped `secret` entities — passwords, API keys, AWS/Azure/GCP keys, JWTs,
  private keys, connection strings — now define what it blocks, and editing
  one changes the gate.
- `/guardian/mask` uses the configured anonymisation strategy, so a
  bank-backed install gets realistic replacements there too. It never offers
  the `llm` strategy: the gate runs on content already judged to hold
  credentials, and sending that to a provider to mask it would mail the
  secret off the host.
- `/guardian/extract` reports the spans the pipeline matched instead of
  parsing literals back out of an LLM's prose. Its `reason` argument is
  accepted and ignored.
- `contextual_anonymisation: true` now selects `bank` rather than `llm`.
- `/health` reports `anonymisation_strategy` and `guardian_categories`.

### Fixed

- **The credential gate did not work in the default mode.** Its entity pass
  (`guardian.ner_scan`) defaulted to `false`, and mode 1 has no LLM verdict,
  so `/guardian/scan` returned `backend_unreachable` rather than a verdict.
- **It blocked on any entity at all** when that pass was enabled — a document
  containing nothing but a person's name tripped the *credential* gate.
- **Anonymisation's default could not succeed in mode 1.**
  `contextual_anonymisation` defaulted to `true`, so every chunk spent an LLM
  call that had no provider to reach and silently fell back to tags.
- `precheck_hit` was computed by the gate's detection graph and never read by
  its decision node, contradicting the module's own docstring. Gone with the
  graph.

### Removed

- `app/agents/` (detection, masking and extraction graphs, chains, state),
  `app/core/guardian_prompts.py`, `app/pipeline/masking_regex.py` — the
  duplicate detector the gate used to be. The capability is unchanged; it is
  served by the shared pipeline. Settings `guardian.ner_scan` and
  `guardian.llm_provider` went with it.

### Security

- A bank surrogate is built to be indistinguishable from the real thing, so
  **an anonymised document still scans as containing that entity type**. That
  is what keeps the text usable and lets masking be verified by re-scanning,
  but it means a clean re-scan is not evidence that anonymisation ran — check
  the mapping `/anonymise` returns. Documented in `docs/ANONYMISATION.md`.
- Bank selection refuses any surrogate that is already used, equals another
  original value, or already occurs in the text; each would make
  de-anonymisation ambiguous and corrupt the document. Exhausting a bank
  generates fresh values rather than reusing one.
- Generated emails and URLs use the RFC 2606 reserved namespaces, so a
  surrogate address cannot reach a real mailbox.

## [2.3.0] — 2026-12-23

Mode 1 gets the precision check it never had. The stage existed, but only a
chat LLM could adjudicate — so `local` mode skipped it entirely, detected,
and never second-guessed itself. Nothing in mode 1 could ever reach `low`.

### Added

- **A pluggable precision-control adjudicator** (`app/pipeline/precision/`).
  Four backends answer one question behind one call, selected with
  `JG_PRECISION_BACKEND`:

  | | Model | Runs | Network |
  |---|---|---|---|
  | `laya` | `convaiinnovations/laya`, 421M | in-process, CPU | none |
  | `nli` | `MoritzLaurer/deberta-v3-base-zeroshot-v2.0`, 184M, MIT | in-process, CPU | none |
  | `kev` | `jaredpalmer/kev-4b`, Apache-2.0 | its own server | to `JG_PRECISION_KEV_URL` |
  | `llm` | the configured provider | remote | to the provider |

  laya and kev turn out to share one request schema — a `state` plus typed
  `questions`, answered with calibrated probabilities — so one question
  builder serves both. `nli` asks the same thing as a two-way forced choice
  so an opinion-free candidate lands mid-band and is left alone.

  `auto` picks `llm` in mode 2, `kev` on a GPU host with a **local** kev URL,
  and otherwise `laya`, falling back to `nli` when laya is not installed.
  **`auto` will never select a backend that sends the scanned text off a host
  whose mode promises it stays put** — a remote kev URL has to be named
  explicitly, and `/health` then reports `leaves_host: true`.

- `docker-compose.kev.yml`: an opt-in kev-4b sidecar for a GPU host, not
  published, reachable only inside the compose network.
- `scripts/probe_precision.py`: measure a backend on ten built-in cases, or
  your own, before trusting it.
- `/health` now reports `precision` (backend, usability, `leaves_host`,
  `can_drop_findings`) and `device`, and degrades when precision control is
  configured on but its adjudicator cannot run.

### Changed

- **Mode 1 (`local`) runs precision control by default.** It adds one model
  to a first start (~369 MB for `nli`, the fallback that needs no extra
  dependency).
- **Mode 2 (`llm`) no longer loads the NER ensemble.** The modes are now
  cleanly opposed: mode 1 downloads models and makes no network call, mode 2
  downloads nothing and pays a provider. `JG_NER_LAYER=true` restores it.
- `hybrid` and `llm-only` are accepted as aliases for `local` and `llm`. The
  config keys are unchanged, so no existing `.env` or compose file breaks.
- Three `JG_MODE` values are still valid; `regex` is unchanged and still runs
  no precision check.

### Fixed

- **`JG_DEVICE` was read by nothing.** `docker-compose.gpu.yml` set it, the
  token-classification adapter passed a hardcoded `device=-1`, and GLiNER was
  never moved off the CPU — so a host that had rebuilt with the CUDA wheels
  and mounted its GPUs ran every model on its CPU while `docs/MODELS.md` said
  otherwise. `app/core/device.py` resolves it once (default `auto`) and both
  adapters honour it. Asking for a GPU that is not there now says so instead
  of silently running on the CPU.
- `docs/MODELS.md` claimed laya fits questions into a 192-token budget. The
  English checkpoint is 512 tokens and the multilingual one 1024.

### Security

- **A local adjudicator cannot delete a finding.** A "no" verdict downgrades a
  candidate to `low`, and `finalize` drops `low` — so a backend allowed to
  downgrade is a backend allowed to delete a detection. Measured zero-shot
  with the new probe, ten cases:

  * `nli` scored 6/10 and **rejected a real payment card** in a chargeback
    note at p=0.238; it also confirmed a documented example address at
    p=0.873.
  * `laya` 0.3.22 scored 1/4 — it rejected a real PAN and a real email, and
    confirmed a placeholder PAN at **p=1.000**. The package warns its own
    temperatures are uncalibrated, and that probability is what this stage
    thresholds on.

  Shipping either as a downgrading adjudicator would have made the precision
  check manufacture false negatives in a DLP tool. The local backends are
  therefore **confirm-only**: an upgrade raises confidence, a rejection is
  counted, traced and ignored. `precision.allow_downgrade` opts in once a
  backend has earned it on your own data. The chat LLM is exempt — downgrading
  is what mode 2's precision control has always done.

### Tests

- 31 new engine tests: backend selection per mode and device; the local-URL
  rule, including the case where a remote kev URL is configured and `auto`
  still refuses it; `/health`'s `leaves_host`; the confirm-only guarantee
  end-to-end through the real pipeline, with the companion test proving the
  same rejection *does* drop when downgrades are allowed; the undecided band;
  abstain and `route: review` handling; malformed answers; long-chunk
  splitting so a candidate is never outside the text it is asked about; and
  every backend degrading to "no adjudication" instead of raising.
- The pipeline tests now patch `precision.adjudicate` rather than
  `llm_layer.precision_control`, which is where the seam actually is.

## [2.2.0] — 2026-12-22

One port. The entity portal is a page on the control plane now, and the
detection engine is no longer published at all.

### Changed

- **The entity portal moved into the control plane** at
  `http://localhost:8610/entities`. It was a separate nginx container on
  port 8601 serving 56 KB of static files, and it called the detection
  engine **directly from the browser**. Two things followed from that, and
  both are now gone:

  * The engine had to be published so a browser could reach it. It is not
    published any more — the control plane reaches it inside the Compose
    network, and nothing else needs to. `JG_CORS_ORIGINS` closes by default
    as a result.
  * Editing a definition required pasting the engine's **admin token** — the
    credential that mints app keys — into a web page, where it sat in
    `sessionStorage` and travelled over plain HTTP in the stock setup. The
    page now authenticates with the ordinary dashboard session. Reading a
    definition needs a session; changing one needs the **admin role**; the
    engine credentials never leave the server.

- **Compose publishes exactly one port.** Four services instead of five, and
  `api`, `postgres` and `redis` are all internal. One port, one login, no
  credentials in a browser.

### Fixed

- **The engine's app registry is now on a volume.** It lives in a file
  (`db/app.json`), not Postgres, so recreating that container silently
  invalidated every credential it had ever issued — including the control
  plane's. The control plane would then hold a cached pair the engine no
  longer knew, 401 forever, and (since 2.1.2 refuses what it cannot scan)
  leave the gateway bricked with no way out.
- **Engine credentials are acquired by a supervisor, not a single attempt at
  boot.** Compose waits only for the engine to have *started*, not to be
  listening, so the one-shot registration added in 2.1.2 reliably hit
  "connection refused" and never retried. It now retries until it succeeds
  and re-registers if the engine ever stops accepting the pair. A credential
  you configured yourself is never overwritten.
- The engine image creates `/app/db` owned by the service user, so the new
  volume does not mount root-owned and make registration fail with
  `PermissionError`.

### Tests

- The entity page redirects to login without a session; its proxy routes
  401 without one; writes require the admin role; the shipped JS and HTML
  contain no `X-Admin-Token`, `X-App-Secret` or `jg_admin`; the write proxy
  speaks PATCH (a route-existence check does not catch a wrong method — it
  surfaces as a 405 from the engine after the operator types their edit);
  an operator-supplied credential is never replaced; a rejected one is.

### Verified under Compose

Fresh `down -v` and `up` on a clean host: four containers, only 8610 open,
8600 and 8601 both closed. Credentials acquired by the supervisor in ~5s.
Signed in, listed 133 definitions, read one, ran the pattern tester, ran the
scan console, and **edited a definition through the browser session alone** —
persisted, with an audit revision. A viewer account reads definitions but
gets 403 on both edit and pattern test, and the definition was unchanged
after. Gateway round trip still correct: provider saw only pseudonyms, caller
read back real values.

## [2.1.2] — 2026-12-22

Found by running the stack as containers under `docker compose` for the first
time — the one path 2.1.1 had not exercised. CI built both images and
validated the YAML, but nothing had ever run `docker compose up` and put a
request through it. Doing so surfaced a security defect that neither the test
suite nor the from-source walkthrough could see, because both had working
engine credentials and a stock install does not.

### Fixed

- **The gateway forwarded unprotected data when it could not scan, and
  answered `200 OK`.** On a stock `docker compose up`,
  `JG_CP_ENGINE_APP_KEY`/`SECRET` were empty, so the control plane could not
  authenticate to the detection engine and every scan returned 401. The
  2.1.1 request-scan was written to catch exceptions, but `anonymize_chunks`
  does not raise on engine failure — it logs at INFO, hands the chunk back
  unchanged and reports `backend_ok=False`, with a docstring telling callers
  to check that flag. Nothing checked it. The result: a caller pointed their
  base URL at the gateway, sent an Aadhaar number, a card number and an email,
  got `200 OK`, and the provider received all three in clear. Verified
  against a recording upstream before and after the fix.

  The gateway now checks `backend_ok` and, by default, **refuses** a request
  it could not scan with HTTP 502 rather than forwarding it.
  `JG_CP_GATEWAY_FAIL_OPEN=true` restores the old forward-anyway behaviour
  for operators who would rather keep answering than keep the data in; every
  such request logs a `WARNING` and `/health` reports `gateway_fail_open`.

- **A stock install had no engine credentials at all.** Nothing in Compose
  ever performed the engine's `POST /api/v1/apps/register`, so the control
  plane came up unable to scan anything. The control plane now registers
  itself once at startup using `JG_CP_ENGINE_ADMIN_TOKEN` (wired to
  `JG_ADMIN_TOKEN` in `docker-compose.yml`) and caches the minted pair at
  `/data/engine_app.json`, mode `0600`, so restarts reuse it. The admin token
  is used for that one registration and never for data-plane calls. Explicit
  `JG_CP_ENGINE_APP_KEY`/`SECRET` still take precedence.

- **The control plane's `/health` claimed `engine_configured: true` while
  every engine call was failing.** It only checked that a URL string was set.
  It now reports what the last real call actually did — `engine_usable` and
  `engine_detail` — and goes `status: degraded` when the engine is unusable,
  the same truthfulness fix 2.1.1 applied to the engine's `entity_source`.

### Added

- `JG_CP_GATEWAY_FAIL_OPEN` (default `false`) and
  `JG_CP_ENGINE_ADMIN_TOKEN` settings; `control_plane/services/engine_bootstrap.py`.
- `docs/GATEWAY.md`: "When the scan cannot run" and "Engine credentials are
  provisioned automatically".

### Tests

- Six control-plane regressions: a refused scan is not reported as success;
  an empty body is not a scan failure; the gateway raises `ScanUnavailable`
  when it cannot scan; fail-open forwards only when explicitly chosen; a
  healthy scan still forwards; `/health` degrades when the engine is unusable.

### Verified under Compose

Five containers up; engine `entity_source: postgres` with 133 entities
seeded by the entrypoint; dashboard and entity portal serving; wrong password
401 and correct password 200 with a session cookie; PAN, Aadhaar, payment
card, email and both AWS key types detected and masked in `regex` mode with
no model loaded; and the full gateway round trip against a recording upstream
— provider saw only pseudonyms, caller read back real values; engine stopped
→ HTTP 502 with nothing forwarded; engine restored → traffic flows again.

## [2.1.1] — 2026-12-22

Found by running the whole stack from source and walking every API, rather
than by reading it. The walkthrough is in `docs/VALIDATION.md`.

### Fixed

- **The gateway protected nothing on a machine with no agent installed.** It
  substituted only values already in the user's PII pool, and the pool is
  filled by an agent calling `/pii/anonymize`. With nothing installed the
  pool was empty, so a request carrying an Aadhaar number and an email went
  upstream exactly as typed — the precise scenario the gateway exists for and
  the one the release page advertises. The gateway now scans the outgoing
  request through the engine before substituting. `JG_CP_GATEWAY_SCAN_REQUESTS`
  (default `true`) turns it off where the extra engine call costs more than
  the coverage is worth.
- **De-anonymisation destroyed pseudonyms at realistic stream sizes.** A
  pseudonym is `<type>random<type>`, so its closing tag is also a prefix of
  itself. The hold-back buffer was split before the restore, so a buffer
  ending on a complete pseudonym held the closing tag back and emitted
  `<type>random` on its own; the two halves were never adjacent again, the
  replace never matched, and the user read raw pseudonym text instead of
  their own data. It passed at 7-character deltas and failed at one to
  three — which is what providers actually stream. Both the Anthropic and
  OpenAI readers restore before splitting now.
- **`/health` reported `entity_source: "postgres"` when the database was
  unreachable** and detection had fallen back to the shipped CSV. It derived
  the value from whether a DSN was *configured*, which is not evidence
  anything answered. The practical cost is not cosmetic: every definition
  edited in the portal was silently not in use, and the one endpoint an
  operator would check said `status: ok`. It now reports
  `seed csv (database unreachable)` and lists the fallback under `degraded`.
- **A failed login returned HTTP 200** with `{"ok": false}`. The session
  cookie was correctly withheld, so it was never a bypass, but a client
  checking the status code — the ordinary thing to do — read it as success
  and carried on unauthenticated. Failed `/auth/login` and `/auth/token` now
  return 401, and unauthenticated `/auth/me` and `/auth/change-password` do
  too. Response bodies are unchanged, so the dashboard is unaffected; the
  throttle branch already returned 429 correctly.

### Added

- `docs/VALIDATION.md` — every step of bringing both tiers up from source,
  connecting the agent, and exercising all 65 API checks, with the results
  observed and the places the documentation had been wrong.
- The missing `python -m app.cli migrate` / `seed` step, and the control
  plane from source, in `docs/DEPLOYMENT.md`. The Compose entrypoint runs the
  migrations; running uvicorn directly does not, and the engine does not
  create its own schema — so the documented from-source path produced a
  server that silently served definitions from the CSV.

### Tests

- Delta-size sweep for both SSE readers (1, 2, 3, 5, 7, 11, 40, 50, 500).
  The old code passed at 7 and above, so a single comfortable size was
  exactly what let this through.
- `entity_source` truthfulness, including a DSN nothing can answer.
- Failed login and unauthenticated `/auth/me` assert 401 and no cookie.

### Changed

- The engine's OpenAPI document reported `version: 0.1.0`. It now reports
  `2.1.1`, in step with the control plane, so a client generated from the
  spec is not told it pinned 0.1.0 of a 2.x service.

## [2.1.0] — 2026-12-22

Adds the tier the agents actually talk to. 2.0.0 published the detection
engine, which answers "what sensitive data is in this text". The agent needs
fifteen endpoints and the engine offered three — policy, audit, the
dashboard, the URL guard and the masking gateway all lived in a private
repository. They are here now, as a second service.

### Added

- **Control plane** (`control_plane/`, port 8610) — the service agents and
  operators talk to: policy and per-user enablement, the audit trail and the
  dashboard over it, the URL whitelist and its decisions, the PII
  anonymisation pools, the masking gateway, and agent distribution. A
  separate image with no model stack: ~200 MB against the engine's ~2.1 GB,
  and it starts immediately. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- **Masking gateway for OpenAI-compatible traffic.** It was Anthropic-only,
  which made "point your LLM traffic at the server" true for one client.
  Masking and PII substitution were never provider-specific — they walk every
  string in the JSON body — so only the streamed reply needed a second
  reader. The `openai` path covers the chat-completions dialect and with it
  Azure OpenAI, LiteLLM, vLLM, TGI, Ollama, Together and Groq. See
  [docs/GATEWAY.md](docs/GATEWAY.md).
- **Postgres and Redis for the control plane.** The ported tier ran on
  SQLite and per-process dictionaries. Those dictionaries cannot survive more
  than one worker: a reply de-anonymised by a worker that never saw the
  request reaches the user still pseudonymous. Redis is configured with no
  persistence — those keys hold live secrets and personal data.
- Dashboard screenshots in `docs/assets`, taken from the running stack.

### Fixed

- **`regex` mode was not model-free, and failed silently.** Presidio serves
  both the regex and the NER layer from one `analyze()` call, and its engine
  was always built on the statistical spaCy model — so with that model absent
  the analyzer did not load at all, and a scan of a document full of Aadhaar
  numbers, payment cards and AWS keys returned `has_sensitive_data: false`.
  Not an error, not a warning: clean. That contradicted the documented promise
  that `regex` mode needs no download and runs air-gapped, and it is the most
  dangerous answer a DLP tool has. Pattern recognizers now run on spaCy's
  blank pipeline, which ships inside the library; the NER model is loaded only
  when that layer is on, and if it fails the engine still comes up so patterns
  and checksum validators keep working.
- **`/health` reported `ok` while a detection layer was missing.** It now
  reports `degraded` and names what is not running and what that costs.
- **The audit endpoints were completely unauthenticated.** `GET /incidents`,
  `/agents`, `/machines`, `/analytics`, `/pii/events` and `/urls/events`
  returned real data to anyone who could reach the port, and `POST /ingest`
  accepted anything — so the record a security owner reviews could be read
  and forged at will. All are authenticated, `/ingest` takes the username
  from the authenticated key and ignores the body, and a test sweeps every
  route and fails on any unauthenticated one not on an explicit allowlist.
- **The dashboard shipped a built-in `admin`/`admin`.** Removed entirely:
  the first password comes from the environment, or is generated, printed
  once and required to change.
- **The dashboard loaded code from two CDNs and fonts from a third**, so a
  console rendering an organisation's incident history executed whatever
  those hosts returned, told them the IP of every operator who opened it, and
  went blank on an air-gapped network. All three libraries are vendored with
  their SHA-256 recorded; fonts are the system stack; the CSP names no
  third-party origin and allows no inline script.
- Two Postgres-dialect bugs found by running it: `ON CONFLICT DO UPDATE`
  needs table-qualified columns, which SQLite did not, so **every audit event
  was failing with a 500**; and the asyncpg adapter had no `executemany`, so
  **every anonymise call failed to save its mappings**.
- The login endpoints had no throttle. 10 failures per username and IP in 15
  minutes, shared between `/login` and `/token`.
- Three detection calls ran synchronously on the event loop, stalling every
  other request on that worker for up to the 120 s engine timeout.
- Charts on any tab other than the open one rendered as thumbnails: Chart.js
  measures the canvas's parent at construction, and a hidden tab is
  `display:none`.

### Known residual

- The Content-Security-Policy still needs `'unsafe-eval'`: Alpine evaluates
  its `x-` expressions and the Tailwind browser build compiles at runtime.
  Removing it means a CSS build step and rewriting the templates' reactivity.
- The gateway carries its credential in the URL path, because a base-URL
  override is the only configuration Claude Code offers and it cannot carry a
  header. Terminate TLS in front and treat such a key accordingly.
- The Compose path is built and validated in CI but has not been brought up
  as containers; the processes it runs are the ones exercised end to end from
  source. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

---

## [2.0.0] — 2026-12-21

First open-source release. The detection pipeline was extracted from a
private repository, audited, and prepared for public use.

### Fixed

- **Aadhaar numbers written in the standard `4-4-4` form were silently
  dropped.** Separator normalisation was applied to the `luhn` validator only,
  so an Aadhaar as printed on the card — `3456 7890 9014` — matched its
  pattern and was then rejected by the Verhoeff check, because that string is
  not `.isdigit()`. India's primary national identifier, in its commonest
  written form, never reported. A dropped candidate is indistinguishable
  downstream from a clean document. Every validator now receives a normalised
  value.
- **`bank_account` reported the label as part of the value** —
  `"account 50100294837162"` instead of the account number — and its bare
  9-18 digit branch was ungated, so every order number in a document was an
  account number.
- **`cvv` never matched `"CVV is 447"`**, the commonest written form. The
  pattern allowed only optional whitespace and one punctuation mark between
  the label and the value.
- **`otp_or_pin` had no bare-value branch**, so a value another layer had
  already classified could not be confirmed.
- **The entity taxonomy had been trimmed to 5 entities** while a 125-entity
  table sat unused in a `_backup` file beside it.
- Multi-word `context_keywords` silently did not work: the cell splits on
  whitespace as well as commas, so `account number` became two keywords and
  `number` alone matched "Order number".
- Tests inherited whatever layer configuration was ambient. A disabled layer
  makes `run_detection` skip the call, so the mock patched over it never ran
  and the test asserted against a pipeline missing the layer under test.
- `app/db/session.py` captured `JG_DATABASE_URL` at import, freezing whatever
  the environment held when the module first happened to be imported.

### Security

- **`POST /api/v1/apps/register` was unauthenticated.** Anyone who could reach
  the service could mint working credentials for a scanner that reads other
  people's documents. It now requires `X-Admin-Token`. With no token
  configured, administrative routes are *disabled* rather than open, and the
  503 says what to set.
- **`llm_log_raw` and `pipeline_trace_values` both defaulted to `true`**,
  writing the scanned content — the PII itself — verbatim to disk. Both now
  default to off.
- Scanning and editing are separate privileges. An app key authorises
  scanning; changing a definition requires the admin token.
- Every change to a definition is recorded in `entity_revisions` with its
  previous value.
- A patched regex is compiled before it is stored.
- CORS added, closed unless `JG_CORS_ORIGINS` names an origin.
- Container runs as a non-root user; Postgres is not published to the host.
- An internal LLM gateway address, a live internal IP, and test fixtures built
  on a corporate email domain were removed. History starts fresh so none of it
  is recoverable from the log.

### Added

- **133 entity definitions** classified by category, jurisdiction, regulation
  and risk — up from the 5 that were active.
- **Saudi Arabia**: national ID, iqama, IBAN, mobile, commercial
  registration, VAT, unified national number and passport. The national ID and
  the iqama share a shape and are distinguished only by the leading digit;
  both carry Luhn.
- **Three validators**: `mod97` (ISO 13616 — without it, `SA` plus 22
  characters matches any reference number of that shape), `aba`, and
  `luhn_npi` — an NPI is Luhn-checked over a prefixed `80840`, so checking the
  bare ten digits rejects every real NPI.
- **Detection modes** — `local` (default, fully offline), `llm`, `regex` —
  replacing four loose boolean switches. The inherited configuration had
  `regex_layer` and `ner_layer` false and `llm_layer` true, pointed at a
  hardcoded gateway.
- **Postgres entity store** with migrations, seeding and an audit trail. The
  pipeline still runs with no database, reading the seed CSVs.
- **Management portal** — browse, filter, read and edit every definition, with
  a live pattern tester and change history. Plain HTML, CSS and JavaScript; no
  framework, no build step, no npm dependency tree.
- **Entity management API**: list with exact filters, read, patch, revision
  history, reset to shipped, and test-pattern.
- `python -m app.cli check` — reports what the current configuration will
  actually do and exits non-zero on the two misconfigurations that otherwise
  look like a clean document.
- Docker Compose stack (API, Postgres, Redis, portal), a GPU override, and
  full documentation.
- Every setting is driven by an environment variable; `config.yml` supports
  `${VAR}` and `${VAR:-default}` throughout.

### Changed

- Default mode is `local`: no outbound network call, no credentials required.
- `/health` reports the mode, the entity source and the entity count.
- The optional NER ensemble (GLiNER, Piiranha, DeBERTa) is switchable by
  environment variable and remains off by default, so a first start is one
  download rather than four.

### Known gaps

- CI builds both images and validates the Compose files, but the **running
  stack has not been exercised end to end** — services up together, Postgres
  seeded, a scan through the API.
- No cross-replica cache invalidation: a definition edited on one replica is
  live there immediately and on others only after a restart.
- The System One decision models (Laya, Kev, Jev) are documented but not wired
  into the pipeline.

[2.0.0]: https://github.com/drona-jarvis-org/jarvis-guardian-server/releases/tag/v2.0.0
