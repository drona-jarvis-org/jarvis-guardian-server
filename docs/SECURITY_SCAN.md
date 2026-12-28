# Security scans

A point-in-time audit of a codebase: every file read, every credential and
every piece of sensitive data flagged, with a shareable report.

The agent reads the files on the developer's machine and sends them to the
server, which scans them and keeps the report.

Source files, Office documents, PDFs, images and mail are all read. A folder
of contracts is as much in scope as a folder of Python.

![A scan report, folder by folder](screenshots/25-scan-folder-tree.png)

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

## Reading documents

An Office file is a zip. A PDF is a binary container. A scanned invoice is a
picture of words. None of them survive a UTF-8 decode, so before extraction
existed a folder of contracts scanned **clean** — which is the worst possible
answer, because it is reassuring and wrong.

**Apache Tika** reads them, in its own container.

| | |
|---|---|
| Office | `.docx .doc .xlsx .xls .pptx .ppt .odt .ods .odp .rtf .pages .numbers .key` |
| Documents | `.pdf` |
| Images | `.png .jpg .jpeg .tif .tiff .bmp .gif .webp` |
| Mail | `.eml .msg` |

### Where it runs, and what that costs you

Tika is Java. It cannot be embedded in a pip-installed agent — there is no
pure-Python Tika, and shipping a JRE inside a CLI is not a reasonable thing
to ask of anyone. So extraction runs **on the server**, and the agent uploads
the document's bytes.

State that plainly, because it is a real change in posture: **for these
formats the document itself leaves the machine.** A source scan only ever
sent text the agent had already decoded. If that trade is wrong for you, set
`JG_CP_TIKA_URL=` empty — documents are then reported as *skipped*, never as
scanned.

Tika has **no published port**. It will parse anything anyone sends it, which
makes an exposed Tika a remote file-parsing service for the whole internet;
it is reachable only from inside the compose network.

### OCR

Images always go through OCR — a picture has no text layer to find.

PDFs are asked for their embedded text **first**, and only re-read with OCR
when that comes back empty. Tika's own guidance is that any strategy other
than `no_ocr` is dramatically slower, and most PDFs in a repository are born
digital. A scanned contract still gets read; a 300-page generated report does
not pay for OCR it does not need.

| `JG_CP_TIKA_OCR` | behaviour |
|---|---|
| `auto` *(default)* | images always; PDFs only when the text layer is empty |
| `always` | OCR every PDF as well. Slow, highest recall |
| `off` | embedded text only; images skipped |

The `-full` Tika image is required, not a preference: the slim image has no
Tesseract, so every scanned PDF and every screenshot comes back empty with no
error to explain it.

### Limits

Documents are capped at 25 MB each and travel in their own batches — a source
file is kilobytes, a scanned PDF is megabytes, and mixing them means either
tiny text batches or document batches the server rejects. Base64 adds a third
again on the wire, which the server's separate document budget accounts for.

## Reading the report

A flat findings table answers *what was found*. It does not answer the
question people actually open a report with: **which parts of this tree do I
have a problem in.**

Every folder carries its own files and everything beneath it — a root showing
zero while its children show forty is the kind of number that teaches people
to distrust a dashboard. Open a folder, open a file, see what is in it.

Each file also records how its text was obtained, so the report can tell
three different things apart:

- **scanned and clean** — read, nothing found
- **extracted** — Tika read it out of a document (🔍 marks OCR)
- **unreadable** — it could not be read at all

That last one matters more than it looks. A folder reporting zero findings
because four PDFs failed to extract is not a clean folder, and a scan cannot
clear a file it never saw. The report says so, in the tree and in a banner,
and the agent repeats it under its own summary.

**Unreadable covers a file detection never examined, too**, not only one
Tika could not open. If the engine is cold, slow or unreachable the secret
patterns still run -- those are local regex -- but nothing has looked for
sensitive data, and that file is reported as not scanned rather than as
clean. The first scan after a restart is the usual way to meet this.

Findings are graded by [sensitivity labels](LABELS.md); a finding no label
claims is shown as **unlabelled** rather than guessed at.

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
ensemble, and precision control. On files that plausibly carry prose, and on
anything Tika extracted; running seven models over a lockfile is how a scan
comes to take an hour.

**Severity** starts from the taxonomy's own `risk` column — critical, high,
medium — and a [label](LABELS.md) overrides it when one claims the finding.
The taxonomy ships a default; a label is a decision somebody here made.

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
- Secrets run on every text file; entity detection only on prose-ish
  suffixes — **or on anything Tika extracted**, where the suffix says nothing
  about the content. (`.docx` is not a prose suffix. It took an end-to-end
  run to notice that documents were being extracted and then dropped by that
  gate.)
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
GET  /api/v1/security-scan/{id}/tree    the same report, by folder
```

Pages: `/security-scans`, `/security-scan/{id}` (and `/security-scan/job/{id}`
with repository scanning on).
