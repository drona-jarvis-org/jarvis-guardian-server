# Deployment

Everything needed to run Jarvis Guardian, from a laptop to a hardened
air-gapped install.

> **What is verified, and what is not.**
>
> *Verified by running it:* both tiers brought up together against a live
> Postgres 14, the engine seeded with all 89 entities, the control plane
> registered with it, and then — through the real HTTP endpoints — detection,
> the anonymise → de-anonymise round trip, the URL guard's allow and block
> decisions, the masking gateway end to end on a token-split SSE stream, and
> the dashboard rendering a seeded fortnight of fleet activity. The
> screenshots in `docs/assets` are from that run. Tests: 109 engine, 66
> control plane, in every mode and with and without a database.
>
> *Not verified by running it:* the **Compose path specifically**. CI builds
> all three images and validates both Compose files on every push, so they
> are known to build and parse, but the services have not been brought up as
> containers together. The processes they run are the same ones exercised
> above. Please open an issue if the container path breaks.

---

## 1. Quick start

```bash
git clone https://github.com/drona-jarvis-org/jarvis-guardian-server.git
cd jarvis-guardian-server
cp .env.example .env
```

Set the two required values in `.env`:

```bash
POSTGRES_PASSWORD=$(openssl rand -hex 16)
JG_ADMIN_TOKEN=$(openssl rand -hex 32)
```

Then:

```bash
docker compose up -d
```

| Service | URL | What it is |
|---|---|---|
| Entities | http://localhost:8610/entities | browse and edit entity definitions |
| Health | http://localhost:8610/health | version, engine reachability |

Under Compose the detection engine is **not published**. The control plane
reaches it at `http://api:8600` inside the network; nothing else needs to,
and publishing a service that holds the detection pipeline and the entity
store is surface for no benefit. To poke at it directly while debugging,
uncomment its `ports:` line in `docker-compose.yml`.

The **first** start downloads the spaCy model (~587 MB) before the API serves
traffic, so the container is unhealthy for a few minutes. That is expected;
the healthcheck allows 300 s. Subsequent starts reuse the `models` volume.

Then mint a key for your first caller:

```bash
curl -X POST http://localhost:8600/api/v1/apps/register \
  -H "X-Admin-Token: $JG_ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"app_name":"my-service","expiry_days":365}'
```

The `app_secret` is shown **once** — only its hash is stored.

---

## 2. What the stack contains

Image sizes, measured in CI: **api 2.13 GB**, portal 73.7 MB. Model weights
are not baked in — they land in the `models` volume on first start, so the
download happens once per host rather than once per image pull.

| Service | Image | Why it is there |
|---|---|---|
| `control-plane` | built from `./control_plane/Dockerfile` | The dashboard, the audit trail, the gateway and the only published port. No model stack. |
| `api` | built from `./Dockerfile` | The detection pipeline and the HTTP API. |
| `tika` | `apache/tika:*-full` | Reads Office files, PDFs, images and mail for project scans, with OCR. |
| `postgres` | `postgres:16-alpine` | Entity definitions and their audit trail. |
| `redis` | `redis:7-alpine` | Anonymisation pools — the mapping from a real value to its surrogate, so the same input anonymises consistently for the TTL. |

Four deliberate choices:

- **Postgres is not published to the host.** The API reaches it over the
  compose network. Exposing 5432 would put the definitions and their audit
  trail on the network for no benefit. Uncomment the `ports:` line only to
  attach a client.
- **Redis does not persist.** `--save "" --appendonly no`. The pool maps real
  values to surrogates; that mapping is precisely the thing not to write to
  disk. A restart starts a fresh pool.
- **Tika is not published either, and it is the `-full` tag.** Tika parses
  anything it is sent, which makes an exposed Tika a remote file-parsing
  service for the whole internet. The slim tag has no Tesseract, so every
  scanned PDF and screenshot would come back empty with no error to explain
  it. It is memory-capped (`JG_TIKA_MEM`, 2g) because it forks a JVM per
  document.

  To switch document extraction off entirely, set `JG_CP_TIKA_URL=` empty.
  Office files, PDFs and images are then reported as **skipped** rather than
  scanned — never as clean, which is the distinction that matters.

  | variable | default | |
  |---|---|---|
  | `JG_CP_TIKA_URL` | `http://tika:9998` | empty switches extraction off |
  | `JG_CP_TIKA_OCR` | `auto` | `auto` \| `always` \| `off` |
  | `JG_CP_TIKA_OCR_LANGUAGES` | `eng` | `eng+fra` for more than one |
  | `JG_TIKA_TAG` | `3.4.0.0-full` | must be a `-full` tag for OCR |

### Running without the stack

The pipeline runs with no database and no Redis:

```bash
pip install -r requirements.txt
python -m spacy download en_core_web_lg
JG_MODE=local uvicorn app.main:app --port 8600
```

Definitions then come from `config/entities/*.csv` and cannot be edited at
runtime. The portal's entity table still LISTS them, filters them and opens
each one in full -- it is reading the same seed the running taxonomy was
loaded from -- and the drawer says so instead of offering a Save that has
nowhere to land. That is the right setup for a developer trying the scanner,
and for embedding it in something else.

`JG_TAXONOMY_DIR` chooses which directory of CSVs is loaded, and the portal,
`app.cli seed` and the portal's "restore the shipped definition" button all
follow it, so there is one definition set and not two.

`JG_MODE=regex` skips the model download entirely and starts in about a
second. It detects every pattern-backed entity and no names or addresses.

#### If you DO set `JG_DATABASE_URL`, migrate and seed first

The Compose entrypoint runs these for you. Running uvicorn directly does not,
and the engine does not create its own schema:

```bash
export JG_DATABASE_URL=postgresql+psycopg2://guardian:…@localhost:5432/guardian
python -m app.cli migrate     # creates the tables
python -m app.cli seed        # loads the 133 definitions; existing rows are left alone
```

Skip them and the engine starts anyway, logs `entity store unreachable —
falling back to the seed CSV`, and serves detection from the shipped CSV. It
is `/health` that tells you which happened:

```json
{"status": "degraded",
 "entity_source": "seed csv (database unreachable)",
 "degraded": ["entity definitions: … edits made in the portal are NOT in use"]}
```

`entity_source: "postgres"` means the definitions really did come from the
database. Anything beginning `seed csv (` means runtime edits are not in
effect, however healthy the rest of the response looks.

### The control plane from source

Compose is the supported path; this is what it does underneath, and it is
what the walkthrough in `docs/VALIDATION.md` was run against.

```bash
pip install -r control_plane/requirements.txt

# Register the control plane with the engine once and keep the pair.
curl -sX POST http://localhost:8600/api/v1/apps/register \
     -H 'Content-Type: application/json' \
     -H "X-Admin-Token: $JG_ADMIN_TOKEN" \
     -d '{"app_name":"control-plane"}'

export JG_CP_DATABASE_URL=postgresql://guardian:…@localhost:5432/guardian_cp
export JG_CP_ENGINE_URL=http://localhost:8600
export JG_CP_ENGINE_APP_KEY=…          # from the call above
export JG_CP_ENGINE_APP_SECRET=…       # shown once, never stored in plaintext
export JG_CP_SESSION_COOKIE_SECURE=false   # ONLY for a local http:// trial

uvicorn control_plane.main:app --port 8610
```

The control plane creates its own schema and seeds the first admin on boot,
printing that password once. Registration is one-shot per `app_name`: a
second call returns `409 app_name '…' is already registered`, because the
secret is shown once and never recoverable. Delete `db/app.json` or register
a different name.

---

## 3. GPU

**The default image ships CPU-only torch and cannot use a GPU.** That is
deliberate: the CUDA build bundles the NVIDIA runtime libraries and takes the
finished image from **2.13 GB to 9.13 GB** — both measured in CI — for
something nothing in the default configuration can use. Rebuild with
the CUDA wheels first:

```bash
docker compose build --build-arg TORCH_INDEX_URL=https://pypi.org/simple api
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d
```

Needs the NVIDIA Container Toolkit on the host.

**Only the optional NER ensemble uses the GPU.** Presidio's spaCy engine is
CPU-only by design, so `regex` mode and the default `local` configuration gain
nothing from this. Enable at least one ensemble model first
(`JG_GLINER_ENABLED=true`) or the GPU sits idle with nothing scheduled on it.
See [MODELS.md](MODELS.md).

---

## 4. Air-gapped installs

Set `JG_OFFLINE=true`. The entrypoint then refuses to download anything and
fails loudly if a model it needs is missing, rather than hanging on a network
that will not answer.

Pre-seed the model volume from a machine that does have access. The layout
matters: the container puts `/models/spacy` on `PYTHONPATH` and reads
Hugging Face weights from `HF_HOME`, so each piece has exactly one place it
is looked for.

```bash
# on a connected machine
pip download -d ./wheels -r requirements.txt

# spaCy: --target, NOT a plain `spacy download`. A plain download installs
# into THAT machine's site-packages, which is not what gets copied across --
# the model looks seeded and the container still tries to fetch it.
# --no-deps keeps it to the model itself: everything it depends on is
# already in the image, and a second copy on PYTHONPATH shadows it.
python -m spacy download en_core_web_lg --target ./models/spacy --no-deps

python - <<'PY'
from huggingface_hub import snapshot_download
snapshot_download("urchade/gliner_multi_pii-v1", local_dir="./models/gliner")
PY

# move ./wheels and ./models across, then
docker run --rm -v jarvis-guardian_models:/models -v "$PWD/models:/src" \
  alpine cp -r /src/. /models/
```

Checkpoints you already hold on disk do not belong on this volume at all --
mount the directory instead, with `JG_LOCAL_MODELS`. See *Running from
local checkpoints* in [MODELS.md](MODELS.md).

Simplest of all: run `JG_MODE=regex`. It loads no model at all, starts in
about a second, and needs no preparation — at the cost of the 16 entities that
have no pattern.

---

## 5. Production notes

### Secrets

`.env` holds a database password and an admin token. It is in `.gitignore`;
keep it that way. In Kubernetes or ECS, inject the same variables from the
platform's secret store rather than mounting a file.

Rotate `JG_ADMIN_TOKEN` by changing it and restarting — nothing persists a
copy. Existing app keys are unaffected; they are separate credentials.

### Logging

Two variables write the **content being scanned** verbatim to disk:

```bash
JG_LLM_LOG_RAW=false          # full LLM prompt/response bodies
JG_PIPELINE_TRACE_VALUES=false # the entity values themselves
```

Both default to off and should stay off outside local debugging. A data
protection tool that keeps a plaintext copy of everything it inspects has
created the exposure it was deployed to prevent.

### Scaling

`JG_WORKERS` runs more uvicorn workers. **Each loads its own copy of the
models**, so four workers is four times the memory — see the sizing table in
[MODELS.md](MODELS.md). Raise it only once CPU is the bottleneck.

Horizontally, run several `api` containers against one Postgres. The entity
store is shared, so a definition edited in the portal reaches every replica;
each replica reloads its taxonomy when it is the one that served the edit, so
**roll the other replicas** after a change, or wait for their next restart.

> Known gap: there is no cross-replica invalidation. A definition edited on
> replica A is live there immediately and on replica B only after a restart.
> Fine for one replica, which is the common case; if you run several and edit
> definitions often, restart them after a change.

### Reverse proxy

Terminate TLS in front and pass `X-Forwarded-*` — the entrypoint already runs
uvicorn with `--proxy-headers`. Keep `/api/v1/apps/register` and the entity
write routes reachable only from your admin network if you can; they are
token-gated, but defence in depth is cheap here.

### CORS

Closed unless `JG_CORS_ORIGINS` names an origin. Compose sets it to the
portal's origin. Do not set it to `*`: a scanner holding other people's
documents must not answer any page that happens to be open in an operator's
browser.

---

## 6. Operations

```bash
python -m app.cli check     # what this configuration will actually do
python -m app.cli migrate   # apply pending migrations
python -m app.cli seed      # load seed CSVs; existing rows untouched
python -m app.cli reseed    # overwrite built-ins; custom entities kept
python -m app.cli export -o entities.csv
```

`check` is the one to run first when a scan returns less than expected. It
exits non-zero on the two misconfigurations that otherwise look like a clean
document: a mode needing an LLM with no provider set, and a database that is
reachable but empty.

```
mode                 local
  regex layer        True
  ner layer          True
  llm layer          False
  precision control  False
entity store         postgres, 133 enabled entities

configuration is coherent
```

### Backups

Back up the `postgres` volume. It holds your edited definitions and the audit
trail — the only state that is not reproducible from the repository. The
`models` volume is a cache and can be rebuilt by deleting it.

```bash
docker compose exec -T postgres pg_dump -U guardian guardian | gzip > backup.sql.gz
```

### Upgrading

```bash
git pull && docker compose build && docker compose up -d
```

Migrations run at start and are recorded, so applying twice is a no-op.
`seed` leaves existing rows **exactly as they are**, including built-ins you
have edited — an upgrade never silently reverts your tuning. Use `reseed` to
deliberately take new upstream definitions, which still never touches a custom
entity.

---

## 7. Troubleshooting

| Symptom | Cause |
|---|---|
| `503 administrative endpoints are disabled` | `JG_ADMIN_TOKEN` is not set. |
| Portal shows "Enter the admin token" | Expected before a token is entered. |
| Entity editor shows no definitions | The control plane has no working engine credential yet. `GET /health` on 8610 reports `engine_usable` and the engine's own error; the supervisor retries every few seconds, so this usually clears itself while the engine finishes starting. |
| API unhealthy for minutes on first start | The spaCy download. Watch with `docker compose logs -f api`. |
| Scan returns nothing | Run `app.cli check`. Usually `llm` mode with no provider, or an empty entity store. |
| `UnicodeEncodeError` while seeding | Postgres created as `SQL_ASCII`. Entity definitions contain Arabic and Devanagari. Recreate with `--encoding=UTF8`. |
| An entity is never detected | Its pattern may not compile. The API refuses an uncompilable pattern on save, but one hand-edited into a CSV fails at load with the file and line. |
