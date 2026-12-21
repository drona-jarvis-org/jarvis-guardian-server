<h1 align="center">Jarvis Guardian</h1>

<p align="center">
  <b>Open-source data loss prevention that finds sensitive data in text —<br>
  and tells you which regulation cares about it.</b>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/ENTITIES.md">133 entities</a> ·
  <a href="docs/MODES.md">Modes</a> ·
  <a href="docs/COMPLIANCE.md">Compliance</a> ·
  <a href="docs/MODELS.md">Models</a> ·
  <a href="docs/DEPLOYMENT.md">Deployment</a>
</p>

<p align="center">
  <img src="docs/assets/portal-entities.png" width="100%"
       alt="The Jarvis Guardian management portal listing entity definitions, each row showing its category, jurisdiction, the regulations it maps to, a risk level, and whether it is detected by regex, a checksum validator, or a model.">
</p>

---

## What it does

Point it at text and it reports the sensitive data in it — personal data,
health data, payment card data, secrets — classified by **what it is**, **who
it identifies**, **which regulation governs it**, and **how confident the
system is**.

Three things make it different from a bag of regexes:

**It runs offline by default.** The default mode makes no outbound network
call of any kind. The text being scanned never leaves the machine, and no
credentials are needed to start. A tool that inspects other people's
documents should not ship pointed at someone else's API.

**Findings are corroborated, not asserted.** Up to three independent layers —
deterministic patterns with checksums, local NER models, and optionally an
LLM reading for meaning — vote on every candidate. Agreement across layers is
what produces a high-confidence result. A 16-digit run is a guess; a 16-digit
run that passes Luhn and that two layers agree is a card number is a finding.

**Definitions are yours to change.** Every pattern and every written
definition is editable at runtime in the portal, with a live tester that
shows what a change matches *before* you save it, and an audit trail
recording who changed what and what it said before.

### Coverage

| | |
|---|---|
| **133 entities** | personal, health, payment-card, financial, legal, secrets, technical |
| **India** | Aadhaar (Verhoeff), PAN, voter ID, UAN, CKYC, UPI, ABHA, GSTIN, IFSC |
| **Saudi Arabia** | National ID, iqama, IBAN (mod-97), mobile, CR, VAT, unified number, passport |
| **United States** | SSN, NPI, DEA, ABA routing, SEC, ITAR |
| **Global** | names, addresses, cards (Luhn), IBAN, cloud keys, private keys, JWTs |
| **Regulations** | GDPR · DPDPA · CCPA/CPRA · PDPL · HIPAA · PCI-DSS · SOX · ITAR |

The full table is in **[docs/ENTITIES.md](docs/ENTITIES.md)**, generated from
the seed data so it cannot drift from what the scanner loads.

---

## Quick start

```bash
git clone https://github.com/drona-jarvis-org/jarvis-guardian-server.git
cd jarvis-guardian-server
cp .env.example .env
```

Set the two required values:

```bash
POSTGRES_PASSWORD=$(openssl rand -hex 16)
JG_ADMIN_TOKEN=$(openssl rand -hex 32)
```

```bash
docker compose up -d
```

- API — http://localhost:8600 (OpenAPI at `/docs`)
- Portal — http://localhost:8601

The first start downloads a ~587 MB language model before serving. After
that it is instant.

> CI builds both images on every push, but the running stack has not been
> exercised end to end — see the note at the top of
> [DEPLOYMENT.md](docs/DEPLOYMENT.md). To run it without Docker:
> `pip install -r requirements.txt && python -m spacy download en_core_web_lg`
> then `uvicorn app.main:app --port 8600`.

### Scan something

```bash
curl -X POST http://localhost:8600/api/v1/entities/scan \
  -H "X-App-Key: $KEY" -H "X-App-Secret: $SECRET" \
  -H 'Content-Type: application/json' \
  -d '{"text":"Aadhaar 3456 7890 9014, card 4111 1111 1111 1111"}'
```

Get `$KEY`/`$SECRET` from `/api/v1/apps/register` using your admin token — see
[DEPLOYMENT.md](docs/DEPLOYMENT.md).

---

## Modes

| | `regex` | `local` *(default)* | `llm` |
|---|:--:|:--:|:--:|
| Patterns + checksums | ● | ● | ● |
| Local NER models | | ● | ● |
| LLM read + adjudication | | | ● |
| **Leaves the host** | never | never | scanned text → your LLM |
| Credentials | none | none | provider key or IAM role |
| Cold start | ~1 s | ~30 s | ~30 s |

```bash
JG_MODE=local   # default — offline
JG_MODE=regex   # deterministic only; every hit traces to a named pattern
JG_MODE=llm     # highest recall; needs Bedrock, LiteLLM, vLLM or Ollama
```

In `llm` mode you supply the model: a Bedrock model id or inference-profile
ARN, or a LiteLLM/Ollama URL and model. Point it at something you run
yourself and the text stays inside your perimeter.

Details and the confidence model: **[docs/MODES.md](docs/MODES.md)**.

---

## Editing what it looks for

<p align="center">
  <img src="docs/assets/portal-editor.png" width="100%"
       alt="The entity editor open on Aadhaar Number, showing its definition, regex pattern, Verhoeff validator, jurisdiction and regulation tags, and a pattern tester reporting a match with checksum ok.">
</p>

Every definition, pattern, validator, keyword set and compliance tag is
editable in the portal or over the API. The tester runs a candidate pattern
against sample text **without saving it**, and reports exactly what the regex
layer would extract, including whether the checksum passed — so a change is
checked before it becomes the thing deciding whether real documents leak.

Every change is recorded in `entity_revisions` with its previous value. The
regexes here decide what a scan reports, so *who widened this pattern, and
what did it say before* is the first question asked after a miss.

A pattern that does not compile is refused at save time rather than silently
disabling that entity across the deployment.

---

## How detection works

```
text → chunk ─┬─ regex layer   patterns + checksum validators
              ├─ ner layer     spaCy + optional GLiNER / Piiranha / DeBERTa
              └─ llm layer     one independent read   (llm mode only)
                   ↓
                merge      union the layers that found each value
                   ↓
               cluster     per type, across the document
                   ↓
                 vote      layer agreement → high / medium
                   ↓
          precision control  LLM adjudicates the unconfirmed  (llm mode only)
                   ↓
               drop low
```

A separate credential gate (`/api/v1/guardian/*`) classifies API keys,
tokens and passwords; it does not share this pipeline.

---

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/entities/scan` | entities found in text |
| `POST /api/v1/sensitivity/scan` | sensitivity assessment |
| `POST /api/v1/mask`, `/scan-mask` | mask found values |
| `POST /api/v1/anonymise`, `/deanonymise` | reversible anonymisation |
| `POST /api/v1/guardian/scan` | credential and secret gate |
| `GET  /api/v1/entities` | definitions, filterable by regulation, jurisdiction, category, risk |
| `PATCH /api/v1/entities/{slug}` | edit a definition *(admin)* |
| `POST /api/v1/entities/test-pattern` | try a pattern without saving *(admin)* |
| `GET  /health` | mode, active layers, entity count |

Interactive docs at `/docs`.

---

## Security posture

- **Offline by default.** `local` mode makes no outbound call.
- **Administrative routes are closed, not open.** Registration and every write
  to the entity store require `X-Admin-Token`; with no token configured they
  are *disabled* and say so.
- **Scanning and editing are separate privileges.** An app key authorises
  scanning. It does not authorise changing what a scan looks for — editing a
  regex can silently stop an entity being detected, and that shows up nowhere
  except the audit trail.
- **No plaintext retention.** The two settings that write scanned content to
  disk default to off.
- **No third-party JavaScript.** The portal is plain HTML, CSS and JS — no
  framework, no build step, no dependency tree to audit.
- **Non-root container**, CORS closed unless configured, Postgres not
  published to the host.

Reporting a vulnerability: [SECURITY.md](SECURITY.md).

---

## Documentation

| | |
|---|---|
| [ENTITIES.md](docs/ENTITIES.md) | All 133 entities, generated from the seed |
| [MODES.md](docs/MODES.md) | The three modes and the confidence model |
| [MODELS.md](docs/MODELS.md) | Every model, with Hugging Face links, sizes, CPU/GPU |
| [COMPLIANCE.md](docs/COMPLIANCE.md) | Regulation mapping, and its limits |
| [DEPLOYMENT.md](docs/DEPLOYMENT.md) | Docker, GPU, air-gapped, scaling, troubleshooting |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How to add an entity or a jurisdiction |
| [SECURITY.md](SECURITY.md) | Reporting vulnerabilities |
| [CHANGELOG.md](CHANGELOG.md) | What changed |

**The agent** — the client that puts this in front of Claude Code, Cursor and
Codex — lives in
[jarvis-guardian-agent](https://github.com/drona-jarvis-org/jarvis-guardian-agent).

---

## Contributing

The highest-value contribution is **an identifier for a country that is not
covered yet**. Adding one is a row in a CSV: a definition, a pattern, and a
checksum if the identifier has one. See
[CONTRIBUTING.md](CONTRIBUTING.md).

Also welcome: a false positive or a miss, reported as a test case. Those are
the bugs that matter here, and several of the ones fixed in this release were
found exactly that way.

---

## Licence

MIT — see [LICENSE](LICENSE).

Built on [Presidio](https://github.com/microsoft/presidio),
[spaCy](https://spacy.io), [GLiNER](https://github.com/urchade/GLiNER),
[FastAPI](https://fastapi.tiangolo.com) and
[LangGraph](https://github.com/langchain-ai/langgraph).
