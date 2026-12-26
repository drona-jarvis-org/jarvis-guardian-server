#!/usr/bin/env bash
# Container entrypoint: fetch models if absent, migrate, seed, then serve.
set -euo pipefail

log() { printf '[entrypoint] %s\n' "$*" >&2; }

MODE="${JG_MODE:-local}"

# ── models ───────────────────────────────────────────────────────────────────
# Only the layers actually enabled need their weights. In `regex` mode nothing
# is downloaded at all, which is what makes that mode start in a second and
# run in an air-gapped network with no preparation.
need_spacy=false
case "$MODE" in
  local|llm) [ "${JG_NER_LAYER:-true}" = "false" ] || need_spacy=true ;;
  regex)     need_spacy=false ;;
esac
[ "${JG_NER_LAYER:-}" = "true" ] && need_spacy=true

# The model goes in the MODELS VOLUME, not the venv. The image runs as uid
# 10001, which owns /app and /models and nothing else, so `spacy download`
# into site-packages is refused outright -- a fresh deployment with the NER
# layer on could never fetch its model, and failed seven times over with a
# permission error that named pip rather than the real problem. Putting it on
# the volume is also what makes the download happen once per volume instead
# of once per image upgrade, which is what this has always claimed to do.
SPACY_DIR="${JG_SPACY_DIR:-/models/spacy}"
export PYTHONPATH="$SPACY_DIR${PYTHONPATH:+:$PYTHONPATH}"

if [ "$need_spacy" = true ]; then
  SPACY_MODEL="${JG_SPACY_MODEL:-en_core_web_lg}"
  if ! python -c "import spacy,sys; spacy.util.get_package_path('$SPACY_MODEL')" >/dev/null 2>&1; then
    if [ "${JG_OFFLINE:-false}" = "true" ]; then
      log "ERROR: $SPACY_MODEL is not installed and JG_OFFLINE=true forbids fetching it."
      log "Pre-seed the model volume, or start once with JG_OFFLINE=false. See docs/DEPLOYMENT.md."
      exit 1
    fi
    log "downloading spaCy $SPACY_MODEL (~587MB, once per model volume) -> $SPACY_DIR"
    mkdir -p "$SPACY_DIR"
    # Trailing arguments are handed to pip. --target puts the package on the
    # volume; PYTHONPATH above is what makes it importable afterwards.
    #
    # --no-deps is load-bearing. --target does not consider what is already
    # installed, so without it pip copies spacy and its whole dependency
    # tree onto the volume beside the model -- about a gigabyte of second
    # copies that then SHADOW the venv's own versions on PYTHONPATH. The
    # model wheel is the only thing missing; the engine already has the rest.
    python -m spacy download "$SPACY_MODEL" --target "$SPACY_DIR" --no-deps --no-cache-dir
    python -c "import spacy,sys; spacy.util.get_package_path('$SPACY_MODEL')" >/dev/null 2>&1 || {
      log "ERROR: $SPACY_MODEL still not importable from $SPACY_DIR after download."
      exit 1
    }
  else
    log "spaCy $SPACY_MODEL present"
  fi
fi

# ── database ─────────────────────────────────────────────────────────────────
if [ -n "${JG_DATABASE_URL:-}" ]; then
  log "waiting for the database"
  python - <<'PY'
import os, sys, time
from sqlalchemy import create_engine, text
url = os.environ["JG_DATABASE_URL"]
deadline = time.time() + int(os.environ.get("JG_DB_WAIT_S", "60"))
last = None
while time.time() < deadline:
    try:
        create_engine(url).connect().execute(text("SELECT 1"))
        print("[entrypoint] database reachable", file=sys.stderr); sys.exit(0)
    except Exception as e:
        last = e; time.sleep(2)
print(f"[entrypoint] ERROR: database unreachable after waiting: {last}", file=sys.stderr)
sys.exit(1)
PY
  log "applying migrations"
  python -m app.cli migrate
  log "seeding entity definitions (existing rows are left alone)"
  python -m app.cli seed
else
  log "JG_DATABASE_URL unset - definitions come from the seed CSV, runtime edits will not persist"
fi

log "starting api in '$MODE' mode on :${JG_PORT:-8600}"
exec uvicorn app.main:app --host "${JG_HOST:-0.0.0.0}" --port "${JG_PORT:-8600}" \
     --workers "${JG_WORKERS:-1}" --proxy-headers
