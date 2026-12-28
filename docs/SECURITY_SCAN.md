# Security scans

A point-in-time audit of a codebase: every file read, every credential and
every piece of sensitive data flagged, with a shareable report.

The agent reads the files on the developer's machine and streams them to
the server, which scans them and keeps the report.

## The agent command

```bash
jarvis-guardian --security-scan            # the current directory
jarvis-guardian --security-scan ~/code/api # a specific folder
jarvis-guardian --security-scan --quiet    # just the report URL
```

It prints a link and exits **non-zero if a credential was found**, so CI can
gate on it. PII alone exits zero — a repo with a person's name in a fixture
is not a build failure.

The report is filed under the things you need to find it again later: the
username, the email, the device id, the hostname, the OS, the repository and
branch, and the absolute folder path on that machine.

## Server-side repository scanning — off

The server can also clone a repository, or every repository under an org,
and scan it itself. That half ships **disabled**: it is the one path here
that reaches a third-party host with a credential an operator supplies, and
it is not ready to be offered to everyone who can sign in.

The code is intact — `control_plane/services/repo_scan_service.py`, the
`POST /api/v1/security-scan/repo` route and the dashboard panel. One flag
governs all three:

```
JG_CP_REPO_SCAN_ENABLED=true
```

While it is false the panel is cut from the page before it is served, and
the route answers 404.

## What is detected

**Secrets** — `scanning/secret_bank.py`. Sixteen issuer-anchored patterns
(AWS, GitHub, GitLab, Slack, Stripe, Google, OpenAI, Anthropic, npm, Twilio,
SendGrid, private keys, JWTs, webhooks, credentials in URLs) plus one generic
rule for a high-entropy value assigned to a credential-named field.

This is deliberately not a model. Credentials have exact shapes issued by the
service that mints them, so a regex that knows the shape beats a model that
is guessing, at a fraction of the cost.

The generic rule is conservative on purpose: it needs both a name that says
credential and a value with entropy above 3.5 bits/char, and it skips
placeholders (`changeme`, `${VAULT}`, `your-key-here`). A scanner that fires
on every template is one people learn to ignore.

**Sensitive data** — the full 89-entity pipeline: regex, validators, the NER
ensemble, and precision control. Only on files that plausibly carry prose;
running seven models over a lockfile is how a scan comes to take an hour.

**Severity** comes from the taxonomy's own `risk` column — critical, high,
medium. Not a second scale invented here.

## What is stored, and what is not

Stored: file path, line number, entity type, severity, occurrence count, and
a **masked preview** (`AKIA****…**EF`).

Not stored: the file's contents, and the detected value. The report is built
to be shared, so it must not be a second copy of the secrets it reports. A
findings table holding live keys would be one more place to steal them from.

## Who can read a report

A scan is addressed three ways, because which one is known depends on how it
started:

- **user id** — a dashboard session or an API key identified the person
- **email** — so a link can be sent and claimed later
- **device id** — an agent run on a machine that has not logged in

Any one matching is enough; admins see everything. The device id is what
makes the link the agent prints work before anyone has signed in — which is
the common case the first time someone runs a scan. The report *page* is
deliberately not session-gated for that reason; its API call is what enforces
access.

The device id is random and written once to the agent's config. Not a MAC
address or disk serial: those are the same identifiers a hundred other tools
already fingerprint, and they follow a disk image onto another machine.

## Speed

- Skip rules apply **before** a file is opened — dependencies, build output,
  binaries, lockfiles. The single biggest speedup available, for one `fnmatch`.
- Secrets run on every text file; entity detection only on prose-ish suffixes.
- Files are scanned in a thread pool. Threads, not processes: inference and
  I/O both release the GIL, and one shared copy of the models is the
  difference between fitting in memory and not.
- The agent uploads batches concurrently (4 at a time), bounded by both file
  count and bytes — forty 500 KB files is a request the server will refuse.
- Repositories within a job are cloned four at a time. Deliberately small:
  clones are network and disk bound, and twenty at once just makes all twenty
  slow.

## API

```
POST /api/v1/security-scan              open a scan      -> scan_id, report_url
POST /api/v1/security-scan/{id}/batch   send files       -> findings, files
POST /api/v1/security-scan/{id}/finish  close it         -> summary, report_url
POST /api/v1/security-scan/repo         scan a repo/org  -> job_id, job_url
                                        (404 unless JG_CP_REPO_SCAN_ENABLED)
GET  /api/v1/security-scan/job/{id}     job progress
GET  /api/v1/security-scan/list         scans for the caller
GET  /api/v1/security-scan/{id}         one report (JSON)
```

Pages: `/security-scans`, `/security-scan/{id}` (and `/security-scan/job/{id}`
with repository scanning on).
