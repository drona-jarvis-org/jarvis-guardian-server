# Changelog

All notable changes to this project are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
