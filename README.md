<h1 align="center">Jarvis Guardian</h1>

<p align="center">
  <b>Open-source data loss prevention for AI coding agents.<br>
  It sits between your developers' copilots and the model, and it keeps the
  record for whoever has to answer for it.</b>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#install-the-agent">Install the agent</a> ·
  <a href="#no-agent-the-gateway">Gateway</a> ·
  <a href="#the-two-intelligence-modes">Modes</a> ·
  <a href="docs/ENTITIES.md">89 entities</a> ·
  <a href="docs/DEPLOYMENT.md">Deployment</a>
</p>

<p align="center">
  <img src="docs/assets/dashboard-overview.jpg" width="100%"
       alt="The Jarvis Guardian security dashboard: total events, blocked, masked and skipped counters above charts for events over time, detections by type, events by IDE and actions taken.">
</p>

---

## What it does

A developer pastes a customer record into Claude Code. An agent reads
`~/.aws/credentials` to "check the config". An MCP tool returns a row of
production data. A build script curls a shell installer from a host nobody
recognises.

Each of those is a data-loss event, and none of them appears in any log you
already have — the traffic goes straight from the laptop to a model provider.
Jarvis Guardian sits in that path.

**It inspects everything on the way out, not just what gets typed.**

| Surface | What is checked |
|---|---|
| Prompts | every message before it is sent |
| Tool calls | arguments the agent is about to use |
| Tool results | what `Read`, `Bash` and `WebFetch` hand back to the model |
| MCP data | rows a connector returns — Jira, Drive, a database |
| File reads | the file itself, before the agent sees it |
| Uploads and attachments | content attached to a request |
| **Repositories and folders** | a whole project, scanned on demand for secrets and sensitive data |

**It finds two different things, and treats them differently.**

*Secrets* — API keys, tokens, private keys, passwords, cloud credentials —
are a mistake, not an input. The developer is told, and the content is
blocked, masked, or sent anyway on their explicit choice. There is no
reversing a leaked key, so masking is one-way.

*Personal data* — names, Aadhaar, PAN, SSN, iqama, IBAN, cards, health
identifiers — is usually the thing the developer actually needs help with.
Blocking it is useless; they will paste it again. So Guardian offers to
**anonymise** instead, and the round trip is invisible:

```
developer types    Refund Ravindra Kulkarni, Aadhaar 3456 7890 9014
provider receives  Refund Anjali Deshpande, Aadhaar 6098 5729 3761
model replies      ... Anjali Deshpande's Aadhaar 6098 5729 3761 is valid ...
developer reads    ... Ravindra Kulkarni's Aadhaar 3456 7890 9014 is valid ...
```

The replacement comes from that entity's **surrogate bank** — a realistic
value generated to its own definition, so the substituted Aadhaar passes
Verhoeff and the text still reads as text. No model and no network is needed
to produce one, which is why the default mode can do this at all.
(`JG_ANONYMISATION_STRATEGY=tag` gives `<person_name>k3f9mq2x<person_name>`
instead if you want the output to look obviously redacted.)

The replacement is stable for the life of the pool, so the model can reason
about the value, join on it and refer back to it. It just never learns what
it is. Replies are restored on the way back, including streamed ones — a
pseudonym split across SSE events is reassembled before it is swapped back.
Details: **[docs/ANONYMISATION.md](docs/ANONYMISATION.md)**.

**It stops agents fetching from hosts you have not allowed.** Shell commands
that reach the network — `curl`, `wget`, `git`, and the package managers —
are checked against a whitelist you control from the dashboard. An unknown
host stops and asks. Package registries and code hosts are allowed out of the
box so day-one work is not blocked.

**It keeps the incident for the person who has to answer for it.** Every
decision — what was detected, on which machine, by which developer, in which
IDE, through which hook, and what they chose — lands in an audit trail with a
dashboard over it. Not a log file on the laptop that caused it.

<p align="center">
  <img src="docs/screenshots/02-dashboard-overview.png" width="100%"
       alt="The dashboard overview: total events, blocked, masked and skipped counts, with events over time, detections by type, events by IDE, and the actions users took.">
</p>

<p align="center">
  <img src="docs/screenshots/03-dashboard-incidents-and-blocks.png" width="100%"
       alt="The incidents table: time, machine and user, IDE, hook, the data type detected, the action taken, and the file involved.">
</p>

### Every screen

Captured against a live engine, not mocked — the dashboard shots carry 44
real events across Claude Code, Cursor and Codex CLI.

| screen | |
|---|---|
| **[Mask · anonymise · de-anonymise](docs/screenshots/05-pii-roundtrip-mask-anonymise-deanonymise.png)** | one document through the whole round trip, with the replacement table and a byte-exact restore |
| [Incidents and blocks](docs/screenshots/03-dashboard-incidents-and-blocks.png) | every event and its remediation, blocks included |
| [PII activity](docs/screenshots/07-dashboard-pii-activity.png) | anonymisation requests and pool activity — never the values |
| [URL guard](docs/screenshots/08-dashboard-url-guard.png) | download decisions and the whitelist |
| [Agents](docs/screenshots/09-dashboard-agents.png) · [Machines](docs/screenshots/10-dashboard-machines.png) | which IDE and which host each event came from |
| [Analytics](docs/screenshots/11-dashboard-analytics.png) · [Users](docs/screenshots/12-dashboard-users.png) | trends; accounts, roles, per-user enablement |
| [Entity store](docs/screenshots/04-entities.png) | every entity listed, filterable, and editable in place when an entity store is configured |
| [Agent download](docs/screenshots/06-download.png) · [Sign-in](docs/screenshots/01-login.png) | per-OS install |

And the agent itself, on the machine:

| | |
|---|---|
| **[Prompt review](docs/screenshots/13-agent-prompt-review.png)** | a KYC record stopped before it left the IDE — Stop, anonymise, or proceed |
| [URL guard](docs/screenshots/16-agent-url-guard.png) | a download from a host nobody whitelisted |
| [Masked shell command](docs/screenshots/17-agent-codex-masked-command.png) | the token replaced, the URL intact, the command still valid |

Anonymise, mask and block apply to all three ways content reaches a model —
[what happens, and where](docs/screenshots/22-what-happens-where.png):

| | |
|---|---|
| **[In chat](docs/screenshots/18-chat-anonymise-deanonymise.png)** | anonymise and de-anonymise — typed, sent, answered, restored |
| [In chat](docs/screenshots/19-chat-mask-and-block.png) | mask a secret, or block the prompt |
| [A file the IDE reads](docs/screenshots/20-file-block-and-mask.png) | judged on contents, not on its name — pseudonymised, masked, or refused |
| [A tool or MCP result](docs/screenshots/21-tool-mcp.png) | anonymised, masked, or withheld on the way back |

---

## Three ways to put it in the path

You do not have to pick one. They can run together.

### 1. The agent — on the developer's machine

Installs the client, wires Claude Code, Cursor and Codex through their hook
mechanisms, and signs in from the browser. This is the only option that can
see file reads, shell commands and tool results, and the only one that can
**ask the developer what to do** at the moment it matters.

### 2. The gateway — no agent at all

Point the client's base URL at Guardian and it is in the path. Nothing is
installed on the machine.

```bash
export ANTHROPIC_BASE_URL=https://guardian.example.com/api/v1/gateway/claude/$API_KEY
export OPENAI_BASE_URL=https://guardian.example.com/api/v1/gateway/openai/$API_KEY
```

Requests are masked and anonymised on the way out, replies de-anonymised on
the way back, and everything is recorded. The `openai` path speaks the
chat-completions dialect, so it also covers Azure OpenAI, LiteLLM, vLLM, TGI,
Ollama, Together and Groq — point the upstream at your own gateway and the
traffic never leaves your network.

The gateway cannot see what never crosses it: a file the agent reads locally
and never sends is invisible to it. That is the trade for installing nothing.

### 3. The API — in your own code

`POST /api/v1/entities/scan` and the rest of the engine's API, for a pipeline,
a CI check, or an application of your own.

---

## Quick start

```bash
git clone https://github.com/drona-jarvis-org/jarvis-guardian-server.git
cd jarvis-guardian-server
cp .env.example .env
```

Set the required values:

```bash
POSTGRES_PASSWORD=$(openssl rand -hex 16)
JG_ADMIN_TOKEN=$(openssl rand -hex 32)
```

```bash
docker compose up -d
```

| | |
|---|---|
| **Dashboard** | http://localhost:8610 |
| Entity definitions | http://localhost:8610/entities |
| Install page | http://localhost:8610/download |
| Scan / anonymise tester | http://localhost:8610/pii-playground |

One port. The detection engine, Postgres and Redis run inside the Compose
network and are not published: the control plane is the only way in, and the
only thing holding credentials for the engine.

The first admin password is printed once in the logs unless you set
`JG_CP_ADMIN_PASSWORD` — there is deliberately no default:

```bash
docker compose logs control-plane | grep -A3 'admin password'
```

The control plane registers itself with the detection engine on first start
and caches the credential, so there is no second setup step. Set
`JG_CP_ENGINE_APP_KEY`/`SECRET` yourself only if you would rather issue that
pair by hand.

The first start downloads a ~587 MB language model. `JG_MODE=regex` skips it
entirely and starts in about a second.

---

## Install the agent

From the dashboard's install page, or directly:

```bash
curl -fsSL https://guardian.example.com/download/setup/macos | bash
```

```bash
curl -fsSL https://guardian.example.com/download/setup/linux | bash
```

```powershell
irm https://guardian.example.com/download/setup/windows | iex
```

The installer wires every IDE it finds, then opens the browser to sign in —
no key to copy.

You can also upload a GUI package (`.pkg` on macOS, `.msi` on Windows) to the
server and it is served from the same page. Nothing here signs it for you: an
unsigned `.pkg` trips Gatekeeper, and the install page tells the user how to
approve it. The one-line install above exists precisely because piping to a
shell never raises that prompt.

| | macOS | Linux | Windows |
|---|:--:|:--:|:--:|
| Hooks for all three IDEs | ● | ● | ● |
| Detection and blocking | ● | ● | ● |
| Masking gateway + self-heal watcher | ● | ● | ● |
| Tray / menu-bar widget | ● | ● | ● |
| Autostart at login | launchd | `.desktop` | installer |
| **Native review dialog** | ● | — | — |
| **Choose a remediation when flagged** | all three IDEs | Claude Code only | Claude Code only |

**macOS is the best-supported platform, and the gap is worth stating.** The
review dialog is drawn with `osascript`. Off macOS there is no dialog and the
agent **fails closed** — it never reads "could not ask" as consent. Claude
Code falls back to a numbered menu in the chat; Cursor and Codex on Linux and
Windows are block-only for now.

The clients are self-contained bundles — nothing to install first. The macOS
build is universal (Intel and Apple silicon); Windows is 64-bit and cannot be
cross-compiled. Running from source instead needs **Python 3.10+**.

IDEs: **Claude Code**, **Cursor**, **Codex CLI**. The full table, and what
each hook sees, is in the
[agent repository](https://github.com/drona-jarvis-org/jarvis-guardian-agent).

---

## The two intelligence modes

Both modes start from the same deterministic floor — 58 of the 89 entity
definitions carry a pattern, and 3 of those are verified by a checksum rather
than a shape alone (Verhoeff for Aadhaar, Luhn for cards and for the US NPI).
The rest — names, addresses, free-text identifiers — are what the model
layers are for. The modes differ in what corroborates that floor.

### Mode 1 — hybrid, a.k.a. `local` *(default)*

`regex → validators → NER ensemble` *(+ an optional precision check)*

Pattern layer and local models vote on every candidate. **Nothing leaves the
machine and no credentials are needed.** A tool that inspects other people's
documents should not ship pointed at someone else's API.

A **decision model** can additionally re-examine each candidate no independent
model read confirmed:

```bash
JG_PRECISION_CONTROL=true
JG_PRECISION_BACKEND=kev      # default; or nli, laya, llm, auto
```

The stage is **off by default**; when you switch it on, the backend defaults
to `kev`. Measured with `scripts/probe_precision.py` against the shipped
89-entity list, so each backend is asked in the entity ids it was trained on:

| backend | accuracy |
|---|--:|
| `kev` v9 — **jarvis-decision-large** | **90%** |
| `llm` (Gemma 4 12B, self-hosted) | 80% |
| `nli` (trained) — **jarvis-nli** | 70% |
| [`laya`](https://huggingface.co/convaiinnovations/laya) | 60% |

Same weights, different question: kev scored 70% when asked in the broader
133-entity vocabulary and 90% when asked in the one it was trained on — the
89 shipped here. These
numbers belong to this entity list and do not transfer to another.

kev answers over HTTP, so if no kev server is reachable the pipeline falls
back — to `llm` when that layer is already enabled, otherwise to `nli` — and
logs which it took. Nothing degrades silently.

Downgrades stay **off** (`precision.allow_downgrade: false`), so a backend
that wrongly rejects a real value cannot delete it: the finding stands at a
lower confidence. In a DLP tool the false negative is the expensive error.

Even switched on, this stage may raise a candidate's confidence but **not
delete it**: `allow_downgrade` is false. Measured, letting it delete costs
more than it saves — adjudication lifted precision 0.437 → 0.628 but dropped
recall 1.000 → 0.732, ending below the plain baseline. See
[docs/BENCHMARK.md](docs/BENCHMARK.md#precision-control-backends) for all of
it, and [docs/MODELS.md](docs/MODELS.md#measured-why-a-local-backend-cannot-drop-a-finding)
for how to opt in to downgrades once you have fine-tuned one.

### Mode 2 — llm-only, a.k.a. `llm`

`regex → validators → LLM read + LLM precision check`

The LLM supplies both the semantic read of each chunk and the adjudication,
via **Bedrock** (model id or inference-profile ARN) or **LiteLLM / vLLM /
Ollama** (any OpenAI-compatible endpoint). **No NER models are downloaded at
all** — that is the trade: nothing to pull, a provider to pay. Higher recall
on things no pattern describes. The scanned text goes wherever you point it —
point it at a model you host and it stays inside your perimeter.
(`JG_NER_LAYER=true` runs the ensemble alongside it.)

```bash
JG_MODE=local   # mode 1, the default
JG_MODE=llm     # mode 2
JG_MODE=regex   # mode 1 stripped to patterns only: no model, no download,
                # ~1 s cold start, every hit traceable to a named pattern
```

|  | `regex` | `local` *(default)* | `llm` |
|---|:--:|:--:|:--:|
| Patterns + checksums | ● | ● | ● |
| Local NER ensemble | | ● | |
| Precision check | | ○ optional, local model | ● the LLM |
| Independent model read | | | ● |
| **Leaves the host** | never | never | scanned text → your LLM |
| Credentials | none | none | provider key or IAM role |
| Models downloaded | none | spaCy (+ adjudicator if enabled) | none |
| Cold start | ~1 s | ~30 s | ~2 s |

In every mode the patterns, validators and written definitions are **yours to
change** at runtime, with a tester that shows what a change matches before you
save it. Details and the confidence model: **[docs/MODES.md](docs/MODES.md)**.

---

## Coverage

| | |
|---|---|
| **89 entities** | 60 personal, 22 health, 7 payment-card — the set the shipped models were trained on |
| **India** | 75 entities: Aadhaar (Verhoeff), PAN, voter ID, UAN, UPI, ABHA, GSTIN, IFSC |
| **United States** | 72 entities: SSN, NPI (Luhn), driver's licence, passport, health-plan member ID |
| **Global** | names, addresses, dates of birth, cards (Luhn), contact details |
| **A broader 133** | adds secrets, technical, financial, legal and Saudi entities — `JG_TAXONOMY_DIR=config/entities` |
| **Regulations** | GDPR · DPDPA · CCPA/CPRA · PDPL · HIPAA · PCI-DSS · SOX · ITAR |

The full table is in **[docs/ENTITIES.md](docs/ENTITIES.md)**, generated from
the seed data so it cannot drift from what the scanner loads.

<p align="center">
  <img src="docs/assets/dashboard-pii.jpg" width="100%"
       alt="The PII tab: anonymise requests, unique entities, replies de-anonymised, and a table of requests showing the entity types found in each.">
</p>

---

## Architecture

Two services. They are separate because they have nothing in common.

```
   IDE hooks ─┐
   gateway  ──┼─→  control plane  ──→  detection engine  ──→  Postgres
   your code ─┘      :8610                 internal              Redis
                  policy, audit,      regex · validators ·
                  dashboard, URL      NER · decision model
                  guard, agent        · LLM (mode 2)
                  distribution
```

The **control plane** is what agents and operators talk to. It holds policy,
the audit trail, the dashboard, the URL whitelist, the masking gateway and
the agent installers. No model stack: ~200 MB, starts instantly.

The **detection engine** is where the models live: ~2 GB, slow to warm, scaled
on its own. It answers one question — what sensitive data is in this text —
and knows nothing about users, policy or incidents.

Redis holds the anonymisation pools and the gateway's mask literals, shared
across workers. It is configured with **no persistence**: those keys are live
secrets and personal data, and a DLP tool that writes them to disk has created
the exposure it was deployed to prevent.

<p align="center">
  <img src="docs/assets/dashboard-urlguard.jpg" width="100%"
       alt="The URL guard tab: whitelist size, allowed, prompted, proceeded and stopped counters, and the editable whitelist of hosts.">
</p>

---

## How detection works

```
text → chunk ─┬─ regex layer   patterns + checksum validators
              ├─ ner layer     spaCy + optional GLiNER / Piiranha / DeBERTa
              └─ llm layer     one independent read   (mode 2 only)
                   ↓
                merge      union the layers that found each value
                   ↓
               cluster     per type, across the document
                   ↓
                 vote      layer agreement → high / medium
                   ↓
          precision control  OPTIONAL in mode 1, always in mode 2:
                             adjudicates every candidate the llm layer
                             did not confirm
                   ↓
               drop low
```

Findings are corroborated, not asserted. A 16-digit run is a guess; a
16-digit run that passes Luhn and that two layers agree is a card number is a
finding.

In mode 1 that last adjudication is off unless you enable it, and even then it
can raise a candidate's confidence but never drop it, so the precision check
cannot turn a real finding into a miss —
[the measurements behind that rule](docs/MODELS.md#measured-why-a-local-backend-cannot-drop-a-finding).

The credential gate (`/api/v1/guardian/*`) is a **view over this same
pipeline**: it blocks on findings whose entity category is `secret` — the 14
shipped credential entities — so adding or editing one changes what the gate
blocks, with no second detector to keep in step.

---

## Scanning a project

Everything above is about data on its way **out**. This is the other half:
what is already sitting in the code.

```bash
jarvis-guardian --security-scan             # this folder
jarvis-guardian --security-scan ~/code/api  # another one
```

The report lands under **Security scans** in the dashboard, and the agent
prints its link.

![A scan report, folder by folder](docs/screenshots/25-scan-folder-tree.png)

**It reads documents, not only code.** An Office file is a zip, a PDF is a
binary container and a scanned invoice is a picture of words — none survive a
UTF-8 decode, so before this a folder of contracts scanned *clean*, which is
the worst possible answer. Apache Tika reads `.docx`, `.xlsx`, `.pptx`,
`.pdf`, OpenDocument, iWork, mail and images, with OCR for the ones that are
pictures.

Tika is Java, so it runs as its own container and the agent uploads the
bytes: **for these formats the document itself leaves the machine**, where a
source scan only ever sent text the agent had already decoded. Set
`JG_CP_TIKA_URL=` empty and documents are reported as skipped rather than
scanned.

**The report is a folder tree.** A flat table says what was found; a tree
says which part of the project has the problem. Every folder carries its
subtree's numbers, and each file records whether it was read directly,
extracted, OCR'd — or could not be read at all. That last one is not a
footnote: a folder reporting zero findings because four PDFs failed to
extract is not a clean folder.

**Secrets are a separate detector.** The 89 trained entities are PII, PCI
and PHI — none of them is a credential. A code scan that found a developer's
name but not the AWS key three lines above it would be worse than useless,
so `secret_bank.py` adds sixteen issuer-anchored patterns (AWS, GitHub,
GitLab, Slack, Stripe, Google, OpenAI, Anthropic, npm, Twilio, SendGrid,
private keys, JWTs, webhooks, credentials in URLs) plus one generic rule for
a high-entropy value assigned to a credential-named field.

That one is deliberately not a model. Credentials have exact shapes, issued
by the service that mints them, so a regex that knows the shape beats a model
that is guessing — and costs nothing. The generic rule needs both a
credential-shaped *name* and real entropy, and skips `changeme`,
`${VAULT_SECRET}` and `your-api-key-here`, because a scanner that fires on
every template is one people learn to ignore.

**Severity starts at the taxonomy's own `risk` column** — critical, high,
medium — and a label overrides it when one claims the finding.

**The report is not a copy of what it found.** It stores the file, the line,
the entity type, the severity and a masked preview. Never the file contents,
never the detected value. It exists to be shared, so a findings table full of
live keys would be one more place to steal them from.

A report is addressed three ways — account, email, and the device that
produced it — so the link the agent prints opens even on a machine that has
never signed in to the dashboard.

Speed comes mostly from what is never read: dependency trees, build output,
binaries and lockfiles are skipped before a file is opened. Byte-identical
files are scanned once and reported against every path that holds them. See
[SECURITY_SCAN.md](docs/SECURITY_SCAN.md).

---

## Saying what *you* call sensitive

The taxonomy ships `pii`, `pci` and `phi`. Your organisation has its own
words — "Customer identity", "Trading data" — and those are the words a
report should be written in.

**Labels** are that vocabulary. A label groups entity types under a name,
carries a colour and a severity, and grades every scan report. PII, PCI, PHI
and Secrets are labels too, seeded from the taxonomy on first boot so the
page means something before anyone configures anything; add your own at
**Labels → New label**.

![Sensitivity labels](docs/screenshots/27-labels.png)

A label's severity overrides the taxonomy's default, and a file counts as
**sensitive** when a label that counts claims something in it — that is the
number the folder tree reports at every level.

A finding no label claims is shown as **unlabelled**, not quietly filed under
PII. An unlabelled finding is a gap in the configuration; guessing would hide
it behind a plausible answer. See [LABELS.md](docs/LABELS.md).

---

## Scanning the same document twice

Large documents dominate scan cost — seven NER models over every chunk — and
the same contract, policy or export gets submitted again and again. Text of
1000 characters or more is fingerprinted with
[jarvis-dedup](https://pypi.org/project/jarvis-dedup/), and a repeat is
answered from the previous verdict instead of going through the ensemble
again.

What is kept is a fingerprint and the entity **types**. Never the document,
never the extracted text, never a detected value. That has an honest cost,
and it is visible rather than hidden: a cache hit **cannot** serve `mask` or
`anonymise`, because those rewrite exact spans and the spans are precisely
what is not kept. Only the reporting endpoints are short-circuited, the
response carries a `cached` block saying the values were withheld, and
`?no_cache=1` forces a real scan.

Only `identical` and `same-content` answer from cache. A near-duplicate is a
*different* document — the usual difference between two copies of a form is
the person named on it, so answering a near-miss would report the wrong
person's data as found and the right person's as absent. See
[DEDUP_CACHE.md](docs/DEDUP_CACHE.md).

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

## Security posture

- **Offline by default.** Mode 1 makes no outbound call of any kind.
- **No built-in admin password.** The first admin password is generated and
  printed once, or set in the environment. A security console whose
  credentials are in its own source is not one.
- **The audit trail cannot be forged.** `/ingest` takes the username from the
  authenticated key and ignores any in the body, so an event can only ever be
  attributed to the key that sent it.
- **Administrative routes are closed, not open.** Registration and every write
  to the entity store require `X-Admin-Token`; with no token configured they
  are *disabled* and say so.
- **Scanning and editing are separate privileges.** An app key authorises
  scanning. It does not authorise changing what a scan looks for — editing a
  regex can silently stop an entity being detected.
- **Minting credentials needs an operator session.** An agent key can send
  events and ask for verdicts. It cannot create users or issue keys.
- **A degraded scanner says so.** If a detection layer fails to load,
  `/health` reports `degraded` and names what is not running. Reporting
  "clean" because a model file is missing is the most dangerous answer a DLP
  tool has.
- **No plaintext retention.** The settings that write scanned content to disk
  default to off, and an unrecognised log level resolves to `info`, never
  `debug`.
- **No third-party JavaScript, no CDN, no fonts fetched.** Every asset is
  vendored with its SHA-256 recorded, and the CSP allows no inline script.
- **Non-root containers**, CORS closed unless configured, Postgres not
  published to the host.

Full detail, including what fails open and what fails closed:
[SECURITY.md](SECURITY.md).

---

## Documentation

| | |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | The two tiers, the data path, what each stores |
| [GATEWAY.md](docs/GATEWAY.md) | Running without an agent, and its limits |
| [ENTITIES.md](docs/ENTITIES.md) | All 89 entities, generated from the seed |
| [MODES.md](docs/MODES.md) | The modes and the confidence model |
| [BENCHMARK.md](docs/BENCHMARK.md) | Measured precision/recall/F1, per entity |
| [ANONYMISATION.md](docs/ANONYMISATION.md) | Surrogate banks, the three strategies, reversibility |
| [MODELS.md](docs/MODELS.md) | Every model, with Hugging Face links, sizes, CPU/GPU |
| [SECURITY_SCAN.md](docs/SECURITY_SCAN.md) | Scanning a project, reading documents, and who can read a report |
| [LABELS.md](docs/LABELS.md) | Sensitivity labels: what this organisation calls sensitive |
| [CPU.md](docs/CPU.md) | Running with no GPU at all: 3.9 ms and 312 MB on a laptop |
| [GPU.md](docs/GPU.md) | Running the NER ensemble on a GPU: 1203 ms -> 8.3 ms a chunk |
| [MODEL_HOSTS.md](docs/MODEL_HOSTS.md) | Running the NER and KEV hosts yourself: every flag, standalone |
| [DEDUP_CACHE.md](docs/DEDUP_CACHE.md) | Answering a repeat scan from its previous verdict |
| [COMPLIANCE.md](docs/COMPLIANCE.md) | Regulation mapping, and its limits |
| [DEPLOYMENT.md](docs/DEPLOYMENT.md) | Docker, GPU, air-gapped, scaling, troubleshooting |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How to add an entity or a jurisdiction |
| [SECURITY.md](SECURITY.md) | Posture, and reporting a vulnerability |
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
the bugs that matter here.

---

## Licence

MIT — see [LICENSE](LICENSE).

Built on [Presidio](https://github.com/microsoft/presidio),
[spaCy](https://spacy.io), [GLiNER](https://github.com/urchade/GLiNER),
[FastAPI](https://fastapi.tiangolo.com) and
[LangGraph](https://github.com/langchain-ai/langgraph).
