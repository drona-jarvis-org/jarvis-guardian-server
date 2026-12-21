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
  executes in the portal.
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
| `JG_CORS_ORIGINS` | Name the portal's origin. Never `*`. |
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
