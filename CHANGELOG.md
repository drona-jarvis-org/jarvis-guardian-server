# Changelog

All notable changes to this project are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
