#!/usr/bin/env bash
# Start Jarvis Guard Server — PII/PCI/sensitivity detection, masking,
# (de)anonymisation, and the guardian credential gate. Every LLM call in the
# Jarvis platform originates from this service; jarvis_server proxies to it.
#
# Usage: ./start.sh [port]
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# MUST run from the project root, not merely with the venv on PATH:
#   - Secrets reads env_file=".env" RELATIVE TO CWD (app/core/config.py). Started
#     from anywhere else, JGS_LLM_API_KEY silently resolves empty and every LLM
#     call fails 401 "No api key passed in" while the service still answers
#     /health — which reads as "server is up" while nothing actually works.
#   - config/config.yml and db/app.json are resolved from the package root.
cd "$SCRIPT_DIR"

# ── Secrets ─────────────────────────────────────────────────────────────────
# pydantic-settings loads .env by itself; sourcing it as well makes the values
# visible to this script (for the warning below) and lets an already-exported
# shell variable win, which is what you want in a container or CI.
if [ -f ".env" ]; then
  set -a; . ./.env; set +a
fi

if [ ! -f ".env" ]; then
  echo "⚠  No .env — copy .env.example and fill in what your configured"
  echo "   llm_provider needs (see config/config.yml -> llm_provider.provider)."
elif [ -z "${JGS_LLM_API_KEY:-}" ] && [ -z "${JGS_AWS_ACCESS_KEY_ID:-}" ]; then
  echo "⚠  Neither JGS_LLM_API_KEY nor JGS_AWS_ACCESS_KEY_ID is set."
  echo "   The llm_layer and precision_control stages will fail; detection"
  echo "   falls back to whatever regex/ner layers are enabled. Set one in"
  echo "   $SCRIPT_DIR/.env"
fi

# ── Virtualenv ──────────────────────────────────────────────────────────────
if [ ! -d ".venv" ]; then
  echo "Creating virtual environment (python3.12 recommended — torch/gliner pins)..."
  (python3.12 -m venv .venv 2>/dev/null || python3 -m venv .venv)
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
  echo "✓ Dependencies installed"
  echo "  Note: the regex/ner layers also need the en_core_web_lg spaCy"
  echo "  model (~587MB) — run: bash scripts/setup_presidio.sh"
fi

PY=.venv/bin/python

# ── TLS trust for model downloads ───────────────────────────────────────────
# On a network with a TLS-inspecting proxy, huggingface.co fails certifi's
# verification ("self-signed certificate in certificate chain") and the CPU
# ensemble silently loads as [] — the service starts fine and simply has no
# local models. scripts/setup_models.sh writes config/ca-bundle.pem (certifi
# plus the proxy's own CA); if it exists, trust it. Verification stays ON.
if [ -f "config/ca-bundle.pem" ]; then
  export REQUESTS_CA_BUNDLE="$SCRIPT_DIR/config/ca-bundle.pem"
  export SSL_CERT_FILE="$SCRIPT_DIR/config/ca-bundle.pem"
  export CURL_CA_BUNDLE="$SCRIPT_DIR/config/ca-bundle.pem"
fi

# ── Effective config ────────────────────────────────────────────────────────
# Printed so it is obvious which detection stages will actually run — a scan
# returning nothing is usually a disabled stage, not a broken model.
HOST="$("$PY" -c "from app.core.config import settings; print(settings.host)" 2>/dev/null || echo 127.0.0.1)"
CFG_PORT="$("$PY" -c "from app.core.config import settings; print(settings.port)" 2>/dev/null || echo 8600)"
PORT="${1:-$CFG_PORT}"

echo ""
echo "  Jarvis Guard Server"
echo "  ─────────────────────────────────────────────"
echo "  URL      : http://${HOST}:${PORT}"
echo "  Health   : http://${HOST}:${PORT}/health      (unauthenticated)"
echo "  Config   : http://${HOST}:${PORT}/config      (unauthenticated)"
echo "  PII      : POST /api/v1/{sensitivity/scan,entities/scan,scan-mask,mask,anonymise,deanonymise}"
echo "  Guardian : POST /api/v1/guardian/{scan,extract,mask}"
echo "  Register : POST /api/v1/apps/register   → app_key/app_secret for callers"
echo ""
"$PY" - <<'PYEOF' || true
from app.core.config import settings as s
stages = [
    ("regex_layer",       s.regex_layer_enabled,       "Presidio regex/validators (PAN, Aadhaar, cards, ...)"),
    ("ner_layer",         s.ner_layer_enabled,         "Presidio spaCy NER + GLiNER/token-classification ensemble"),
    ("llm_layer",         s.llm_layer_enabled,         "independent LLM read of each chunk"),
    ("precision_control", s.precision_control_enabled, "LLM adjudication of unconfirmed candidates"),
]
print("  Detection layers")
for name, on, what in stages:
    print(f"    {'ON ' if on else 'off'}  {name:28} {what}")
if not any(on for _, on, _ in stages):
    print("    ⚠  every detection stage is off — scans will find nothing")
print(f"  Guardian gate      : {'ON' if s.guardian_enabled else 'off'}"
      f"  (ner_scan: {'on' if s.guardian_ner_scan else 'off'})")
from app.pipeline import voting
print(f"  Confidence rules   : {len(voting._rules.get('high', []))} HIGH combo(s), "
      f"{len(voting._rules.get('medium', []))} MEDIUM combo(s) — see config.yml confidence_rules")
print(f"  Contextual anon    : {'ON' if s.contextual_anonymisation else 'off (tag replacement)'}")
print(f"  LLM provider       : {s.llm_provider.provider} / {s.llm_provider.model or '(no model set)'}")
if s.llm_log_enabled:
    warn = "  ⚠ raw prompts+responses on disk (0600)" if s.llm_log_raw else ""
    print(f"  LLM trace log      : logs/jarvis_guard_server_llm.log{warn}")
PYEOF
echo ""

# ── Model cache check ───────────────────────────────────────────────────────
# ner_layer ON with an uncached model means a download attempt during startup,
# which is exactly what fails behind a TLS-inspecting proxy. Say so up front
# rather than leaving an ERROR buried mid-log and an empty ensemble.
"$PY" - <<'CACHECHK' || true
import os
from pathlib import Path
from app.core.config import settings as s
if s.ner_layer_enabled:
    hub = Path(os.environ.get("HF_HOME", Path.home() / ".cache/huggingface")) / "hub"
    missing = [m.hf_repo for m in s.ensemble_models if m.enabled and m.hf_repo
               and not (hub / ("models--" + m.hf_repo.replace("/", "--"))).exists()]
    if missing:
        print("  ⚠  detection.ner_layer is ON but these models are not cached:")
        for r in missing:
            print(f"       {r}")
        print("     They get downloaded at startup, which fails behind a")
        print("     TLS-inspecting proxy. Prefetch them first:")
        print("       bash scripts/setup_models.sh")
        print("")
CACHECHK

# ── Free the port ───────────────────────────────────────────────────────────
# Restarting is the common case while iterating on config.yml (most flags are
# read at startup), and uvicorn's own failure for a busy port is an opaque
# "[Errno 48] address already in use" AFTER it has already logged a successful
# application startup — which reads as if the new process came up fine.
#
# Only ever kills a process that is demonstrably this service. Anything else
# listening on the port is a surprise worth stopping for, not something to
# terminate silently. Set JGS_NO_KILL=1 to skip this entirely.
if [ -z "${JGS_NO_KILL:-}" ]; then
  PIDS="$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null || true)"
  if [ -n "$PIDS" ]; then
    FOREIGN=""
    for pid in $PIDS; do
      CMD="$(ps -o command= -p "$pid" 2>/dev/null || true)"
      case "$CMD" in
        *uvicorn*app.main:app*) : ;;                  # ours
        *) FOREIGN="$FOREIGN $pid" ;;
      esac
    done
    if [ -n "$FOREIGN" ]; then
      echo "✗ Port $PORT is held by a process that is not this service:"
      for pid in $FOREIGN; do
        echo "    pid $pid: $(ps -o command= -p "$pid" 2>/dev/null | cut -c1-100)"
      done
      echo "  Refusing to kill it. Stop it yourself, or start on another port:"
      echo "    ./start.sh <port>"
      exit 1
    fi
    echo "  Port $PORT already served by this service (pid$(echo "$PIDS" | tr '\n' ' ')) — restarting it"
    kill $PIDS 2>/dev/null || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1 || break
      sleep 1
    done
    if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
      echo "  Did not exit on SIGTERM after 10s — sending SIGKILL"
      kill -9 $PIDS 2>/dev/null || true
      sleep 2
    fi
  fi
fi

if [ "$HOST" = "0.0.0.0" ]; then
  echo "  ⚠  Binding 0.0.0.0 — reachable from the network. This service has no"
  echo "     TLS, holds your LLM credentials, and its trace log can contain raw"
  echo "     PII. Set server.host to 127.0.0.1 in config/config.yml unless a"
  echo "     reverse proxy terminates TLS in front of it."
  echo ""
fi

exec "$PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT"
