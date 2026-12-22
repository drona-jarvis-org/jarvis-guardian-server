# Validation walkthrough

Every step below was run end to end on 2026-12-22, from source, on macOS 15
(arm64) with Python 3.12 and PostgreSQL 14 — **not** through Compose. Where a
step behaved differently from how it had been documented, the documentation
was corrected and the difference is noted here rather than quietly tidied
away.

Compose remains the supported path. This walkthrough exists because running
the tiers directly is what surfaces the steps the entrypoint performs for
you, and because every claim on the release page should be reproducible by
someone who does not trust it yet.

**What was not covered.** Docker was not available on the validation machine,
so the images and `docker-compose.yml` were exercised only by CI's build job.
The processes below are the same ones the containers run, with the same
environment variables, but the container packaging itself is unverified here.

---

## 0. Prerequisites

```bash
python3.12 -m venv .venv-engine && .venv-engine/bin/pip install -r requirements.txt
python3.12 -m venv .venv-cp     && .venv-cp/bin/pip install -r control_plane/requirements.txt
```

PostgreSQL 14+ reachable, and two databases:

```bash
createdb guardian_engine
createdb guardian_cp
```

Redis is optional. With `JG_CP_REDIS_URL` empty the control plane falls back
to a per-process dictionary for the anonymisation pools — correct for a
single worker, wrong for several. A multi-worker deployment must set it.

---

## 1. The detection engine

```bash
export JG_ADMIN_TOKEN=$(openssl rand -hex 32)
export JG_DATABASE_URL=postgresql+psycopg2://guardian@localhost:5432/guardian_engine

.venv-engine/bin/python -m app.cli migrate
.venv-engine/bin/python -m app.cli seed
JG_MODE=regex .venv-engine/bin/uvicorn app.main:app --port 8600
```

`migrate` and `seed` are **not optional** when a DSN is set. The Compose
entrypoint runs them; running uvicorn yourself does not, and the engine does
not create its own schema.

**Observed:** `seed: 133 read, 133 inserted`. Startup in 8 s with no model
downloaded, logging `Presidio: 118 taxonomy-driven pattern recognizer(s)
registered`.

```bash
curl -s localhost:8600/health
```

```json
{"status": "ok", "mode": "regex", "entity_source": "postgres",
 "entities": 133, "presidio_ready": true, "ner_model_ready": false,
 "degraded": []}
```

`ner_model_ready: false` with `degraded: []` is correct in `regex` mode: no
NER layer was asked for, so none is missing.

> **Corrected during this run.** `entity_source` previously read `"postgres"`
> whenever a DSN was *configured*, regardless of whether the database had
> answered. Skipping `migrate` produced `status: ok` and
> `entity_source: postgres` while detection ran entirely off the shipped CSV
> — which also means every definition edited in the portal was silently not
> in use. It now reports `seed csv (database unreachable)` and adds the
> fallback to `degraded`.

### Register the control plane

```bash
curl -sX POST localhost:8600/api/v1/apps/register \
     -H 'Content-Type: application/json' \
     -H "X-Admin-Token: $JG_ADMIN_TOKEN" \
     -d '{"app_name":"control-plane"}'
```

Returns `app_key` and `app_secret`. **The secret is shown once.** A second
call for the same name returns `409 … already registered`; only the hash is
kept, in `db/app.json`, which is gitignored and never contains a plaintext
secret.

---

## 2. The control plane

```bash
export JG_CP_DATABASE_URL=postgresql://guardian@localhost:5432/guardian_cp
export JG_CP_ENGINE_URL=http://localhost:8600
export JG_CP_ENGINE_APP_KEY=…
export JG_CP_ENGINE_APP_SECRET=…
export JG_CP_SESSION_COOKIE_SECURE=false      # ONLY for a local http:// trial

.venv-cp/bin/uvicorn control_plane.main:app --port 8610
```

**Observed:** the schema is created automatically and the first admin
password is printed once, in a box, exactly as documented. Over plain
`http://` the cookie is `Secure` by default and never comes back, so the
dashboard cannot log in at all — hence the override above.

| | |
|---|---|
| Dashboard | http://localhost:8610 |
| Install page | http://localhost:8610/download |
| Detection API | http://localhost:8600 |

---

## 3. Every API, exercised

All **65 checks** against the control plane pass: 61 routes across auth,
guardian, PII, URL guard, users, API keys, fleet telemetry, install and
download, the dashboard pages, and the gateway.

Representative results, with real values:

| Call | Result |
|---|---|
| `POST /guardian/inspect` | `verdict: pii`, 5 entity types |
| `POST /guardian/mask` | AWS key gone from the output |
| `POST /pii/anonymize` → `deanonymize` | round trip restores the original exactly |
| `POST /urls/check` | npm allowed; pastebin, a raw IP and an unknown CDN blocked, `allowed: false` |
| `GET /urls/whitelist` | 18 seeded hosts |
| `POST /ingest` → `GET /analytics` | event stored and counted |
| `GET /download/setup/{macos,linux,windows}` | all three scripts served |

Engine routes were exercised directly too. Note the field names differ
between tiers — the engine's `/sensitivity/scan` and `/scan-mask` take
`text`, while every `/guardian/*` route takes `content`:

| Call | Result |
|---|---|
| `POST /api/v1/sensitivity/scan` | finds `aws_access_key_id` **and** `aws_secret_access_key` with no model loaded |
| `POST /api/v1/scan-mask` | both replaced with typed pseudonyms |
| `POST /api/v1/mask` | masks only *registered* literals — by design; it is the gateway's mask-store path |
| `POST /api/v1/guardian/extract` | `backend_ok: false` in `regex` mode: the credential chain is LLM-backed |

> **Corrected during this run.** A failed login returned **HTTP 200** with
> `{"ok": false}`. The cookie was correctly withheld, so it was not a bypass,
> but any client checking the status code — the ordinary thing to do, and
> what the validation harness itself did — read it as success and carried on
> unauthenticated. Failed `/auth/login` and `/auth/token` now return 401, and
> unauthenticated `/auth/me` and `/auth/change-password` do too. The response
> bodies are unchanged, so the dashboard, which reads `d.ok`, is unaffected.
> The throttle branch already returned 429 correctly.

---

## 4. The agent, connected to that server

```bash
pip install -e .                                   # from jarvis-guardian-agent
jarvis-guardian --configure \
  --server-url http://localhost:8610 \
  --username <user> --password <password>
jarvis-guardian --status
```

**Observed:**

```
Server   : http://localhost:8610
User     : a.deshpande  (viewer)
api_key  : jgk_6rbNhSXB…  (valid until 2027-03-22)
Status   : ✓ reachable — Guardian ENABLED for you
```

Driving the Claude Code hook directly, which is exactly what the IDE does:

```bash
echo '{"prompt":"deploy with AKIAIOSFODNN7EXAMPLE and aws_secret_access_key = …",
       "session_id":"t","cwd":"/tmp"}' \
  | jarvis-guardian --claude_hook UserPromptSubmit
```

The hook returned the prompt with **both** AWS halves replaced by typed
pseudonyms, plus a system note telling the model the content was anonymised.

A note on the secret-key pattern: it requires key-like context
(`aws…secret…key` or `secret_access_key`) within a few characters of the
value. A prompt saying only "secret <40 chars>" does **not** match, and that
is deliberate — without the context requirement every 40-character base64
string in a codebase would be flagged.

The installer one-liner (`curl …/download/setup/macos | bash`) serves
correctly but then fetches `/download/bin/macos`, which 404s until a build
has been uploaded through the install page. Installing from source, as
above, is the path for a server with no artefacts uploaded yet.

---

## 5. The gateway, with nothing installed

Point a client's base URL at the server and send a request containing PII
that has never been seen before:

```
developer sends   Refund Priya Shetty, Aadhaar 7788 1234 5678,
                  card 6011 0009 9013 9424, p.shetty@contoso.example
provider receives Refund Priya Shetty, Aadhaar <aadhaar_number>je6krjln<aadhaar_number>,
                  card <payment_card>tahqrblf<payment_card>, <email>6xgix2s8<email>
developer reads   Refund Priya Shetty, Aadhaar 7788 1234 5678,
                  card 6011 0009 9013 9424, p.shetty@contoso.example
```

The reply was streamed back three characters at a time, so every pseudonym
was split across several SSE events and had to be reassembled.

The name is not anonymised here because that needs the NER layer and this run
was in `regex` mode.

> **Two defects found and fixed during this run.**
>
> **The gateway protected nothing without an agent.** It substituted only
> values already in the user's pool, and the pool is filled by an agent
> calling `/pii/anonymize`. With nothing installed the pool was empty and the
> request went upstream untouched — the exact scenario the gateway exists
> for. It now scans the outgoing request through the engine first
> (`JG_CP_GATEWAY_SCAN_REQUESTS`, default on).
>
> **De-anonymisation broke on small stream deltas.** A pseudonym is
> `<type>random<type>`, so its closing tag is also a prefix of itself. The
> hold-back buffer was split *before* restoring, so a buffer ending on a
> complete pseudonym held the closing tag back and emitted `<type>random`
> alone; the halves never met again and the user read raw pseudonym text
> instead of their own data. It passed at 7-character deltas and failed at
> one to three — which is what providers actually stream. Both the Anthropic
> and OpenAI readers restore before splitting now, and the regression test
> sweeps delta sizes 1, 2, 3, 5, 7, 11, 40, 50 and 500.

---

## 6. Test suites

| Suite | Result |
|---|---|
| Engine (`pytest tests/`) | 112 passed, 14 skipped |
| Control plane (`pytest control_plane/tests/`) | 80 passed |
| `ruff check app control_plane tests` | clean |
| API walkthrough (65 checks) | 65 passed |

---

## Summary of what this run changed

| Defect | Where |
|---|---|
| `/health` reported `entity_source: postgres` when the store was unreachable and the CSV was in use | `app/db/session.py`, `app/main.py` |
| Failed authentication returned HTTP 200 | `control_plane/api/v1/endpoints/auth.py` |
| Gateway protected nothing on a machine with no agent | `control_plane/controllers/gateway_controller.py` |
| De-anonymisation destroyed pseudonyms at realistic stream delta sizes | `control_plane/services/gateway/deanonymize.py` |
| `migrate`/`seed` and the from-source control plane were undocumented | `docs/DEPLOYMENT.md` |
