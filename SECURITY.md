# Security

## Reporting a vulnerability

Please report security issues privately, not as a public issue.

Use GitHub's [private vulnerability reporting](https://github.com/drona-jarvis-org/jarvis-guardian-server/security/advisories/new)
on this repository. If that is unavailable, open an issue saying only that you
have a security report and asking for a contact — no details.

What helps: the version or commit, the configuration (mode, whether the entity
store is enabled), and the smallest reproduction you have. If it involves
sensitive data, **do not include the real data** — a synthetic value of the
same shape is enough.

Expect an acknowledgement within a few days. This is a small project, so
please allow reasonable time for a fix before disclosing publicly.

## What counts

Things that are in scope, and that this project treats as security bugs:

- **A detection that silently fails.** An entity that matches its pattern and
  is then dropped is the worst failure mode here, because downstream it is
  indistinguishable from a clean document. One such bug — every Aadhaar
  written in the `4-4-4` form on the card itself — is fixed in 2.0.0.
- Authentication or authorisation bypass on any route, particularly anything
  that lets a scanning credential change a definition.
- Scanned content reaching a log, an error response, or a third party when
  the configuration says it should not.
- Injection of any kind, including a stored definition or pattern that
  executes in the entity editor.
- A regex that can be made to hang the service (catastrophic backtracking) via
  text an attacker controls.

Out of scope: findings against a deployment you do not run, missing hardening
headers on an endpoint that serves no content, and reports that amount to
"the tool missed an entity" — those are quality bugs, very welcome, but file
them as ordinary issues with a test case.

## Hardening checklist

| | |
|---|---|
| `JG_ADMIN_TOKEN` | Set it to something long and random. Unset, administrative routes are disabled; set weakly, they are guessable. |
| `JG_LLM_LOG_RAW` | Keep `false`. It writes full LLM prompts and responses — the scanned content — to disk. |
| `JG_PIPELINE_TRACE_VALUES` | Keep `false`. It writes the detected values themselves. |
| `JG_CORS_ORIGINS` | Leave empty. Nothing calls the engine from a browser; the entity editor is a page on the control plane. Never `*`. |
| Detection engine | Do not publish 8600. Under Compose it is reachable only inside the network, which is what you want: it holds the pipeline and the entity store. |
| Postgres | Do not publish 5432 to the host. It holds your definitions and their audit trail. |
| Mode | `local` or `regex` if scanned text must not leave the host. |
| Redis | Left non-persistent on purpose; the anonymisation pool maps real values to surrogates. Do not enable persistence without deciding that deliberately. |
| TLS | Terminate in front. Nothing here serves HTTPS itself. |

## Design decisions worth knowing

**Registration is admin-gated.** `POST /api/v1/apps/register` used to be
unauthenticated. Anyone who could reach the service could mint working
credentials for a scanner that reads other people's documents. It now requires
the admin token, which comes from the environment and therefore exists before
the service starts.

**Unset means disabled, not open.** With no `JG_ADMIN_TOKEN`, administrative
routes return 503 and say what to set. Neither default can be exploited, and
neither can be mistaken for a bug.

**Editing is a higher privilege than scanning.** Someone who can change a
regex can stop an entity being detected across the whole deployment, which is
worth more than reading one document and leaves no trace in scan results. That
is why the audit trail is not optional and why the two credentials are
separate.

**Patterns are compiled before they are stored.** A saved pattern that does
not compile would disable its entity, with a missed detection weeks later as
the only symptom.

---

## The control plane

This is the tier agents and operators talk to. It holds the credentials, the
incident history and the live anonymisation pools, so its posture matters
more than the engine's.

### Hardening checklist

| | |
|---|---|
| `JG_CP_ADMIN_PASSWORD` | Set it, or read the generated one from the logs and change it. There is no built-in default. |
| `JG_CP_SESSION_COOKIE_SECURE` | Keep `true`. `false` is for a local http trial only — over plain http the browser never returns the cookie anyway. |
| `JG_CP_TRUST_PROXY_HEADERS` | Only `true` behind a proxy you control. The login throttle counts per IP; with no proxy in front, a forgeable `X-Forwarded-For` gives an attacker a fresh address per guess. |
| `JG_CP_PUBLIC_BASE_URL` | Required behind a proxy or tunnel, so install commands and browser-login links are built from the address users actually reach. |
| `JG_CP_LOG_LEVEL` | Keep `info`. `debug` logs full request bodies — in this service, other people's secrets and personal data. |
| `JG_CP_REDIS_URL` | Required for more than one worker, and must stay non-persistent. |
| `JG_CP_WORKERS` | More than 1 without Redis is silently wrong: a reply de-anonymised by a worker that never saw the request reaches the user still pseudonymous. |
| TLS | Terminate in front. Gateway keys travel in the URL path. |

### Design decisions worth knowing

**There is no built-in admin password.** Not even `admin/admin` behind a
must-change flag: that still leaves a window in which anyone who can reach
the port owns the dashboard, including every deployment that never completes
the first login. The password is taken from the environment, or generated,
printed once and required to change.

**The audit trail cannot be forged.** `POST /api/v1/ingest` takes the
username from the authenticated key and ignores any username in the body. The
endpoint was previously open: anyone who could reach the server could write
whatever they liked into the record a security owner reviews. Every audit
read is authenticated too, and a test sweeps every route and fails on any
that is reachable unauthenticated and not on an explicit allowlist.

**An agent key cannot mint credentials.** Creating users and issuing API keys
needs an operator session. An agent key sends events and asks for verdicts.

**A degraded scanner says so.** `/health` reports `degraded` and names the
layer when something the configuration asked for is not running. This exists
because the opposite happened: with its model absent, the analyzer failed to
load and scans of documents full of identifiers returned
`has_sensitive_data: false`. Not an error — clean. That is the most dangerous
answer a DLP tool has.

**The dashboard loads no third-party code.** Tailwind, Alpine and Chart.js
are vendored with their SHA-256 recorded in
`control_plane/static/vendor/README.md`; fonts are the system stack. A console
that renders an organisation's incident history should not execute whatever a
CDN returns that day, tell that CDN the IP of every operator who opens it, or
go blank on an air-gapped network. The CSP allows no inline script.

**Known residual:** the CSP still needs `'unsafe-eval'`. Alpine evaluates its
`x-` expressions, and the Tailwind browser build compiles classes at runtime.
Removing it means a build step for the CSS and a rewrite of the templates'
reactivity. It is documented rather than quietly present.

### What fails open and what fails closed

| Situation | Behaviour | Why |
|---|---|---|
| Detection engine unreachable | **open** — the verdict says `backend_unreachable`, the agent is told, work continues | A DLP tool that halts every developer when one service restarts gets uninstalled that afternoon. The event is still recorded. |
| NER model missing | **open, loudly** — patterns and validators still run, `/health` says `degraded` | Partial detection beats none; silent partial detection is the thing to avoid. |
| Redis unreachable | **falls back** to per-process state, with a warning | Correct for one worker, silently wrong for several — so compose always sets it. |
| Database unreachable | **closed** — the service refuses to start | Without it there is no policy and no audit trail, so there is nothing to enforce or record. |
| `JG_ADMIN_TOKEN` unset | **closed** — administrative routes return 503 | Unset must never mean open. |
| Gateway upstream unreachable | **closed** — 502 to the client | The alternative is forwarding unmasked. |
| Unknown gateway provider | **closed** — 404 | The upstream registry is fixed; a caller cannot name a destination. |

The fail-open choices are deliberate and are the ones to revisit first if
your threat model is an insider rather than an accident.

### Public routes

Everything is authenticated except these, which are reachable before anyone
has a credential, by design:

| Routes | Why |
|---|---|
| `/health`, `/static/*`, `/openapi.json`, `/docs`, `/redoc` | liveness for orchestrators; vendored CSS and JS; API documentation |
| `/`, `/login`, `/activate`, `/pii-playground` | HTML pages that redirect to `/login` themselves when there is no session |
| `/api/v1/auth/login`, `/token`, `/logout`, `/me`, `/change-password`, `/device/start`, `/device/poll/{code}` | these *are* the way in. `login` and `token` share one throttle counter: 10 failures per username and IP in 15 minutes, then 429 with `Retry-After` |
| `/download`, `/download/manifest`, `/download/setup/{os}`, `/download/uninstall/{os}`, `/download/bin/{os}`, `/download/installer/{os}`, `/api/v1/install/manifest` | a machine has no credential until the agent is installed, so the installer and the manifest describing it must be fetchable first |
| `/api/v1/gateway/{provider}/{api_key}/{subpath}` | authenticates itself — the key is in the path, because that is the only thing a base-URL override can carry |

This list is not documentation that can drift: it is the literal allowlist in
`control_plane/tests/test_security.py`, and a test sweeps every registered
route and fails on any that is unauthenticated and not on it.
