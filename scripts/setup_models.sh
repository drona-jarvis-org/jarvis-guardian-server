#!/usr/bin/env bash
# =============================================================================
# Jarvis Guard Server — CA bundle + model prefetch
# =============================================================================
# Fixes model downloads behind a TLS-inspecting corporate proxy, and pre-caches
# every enabled cpu_ensemble model so the server never needs the network at
# startup.
#
# The problem this solves:
#   SSLCertVerificationError: self-signed certificate in certificate chain
#     ... while requesting HEAD https://huggingface.co/.../config.json
#   ERROR jgs.pipeline: failed to load ensemble model model_1
#   INFO  jgs.pipeline: CPU ensemble ready: []
# The service then starts "successfully" with no CPU ensemble at all, and scans
# quietly rely on whatever other stages are enabled.
#
# Usage:
#   bash scripts/setup_models.sh              # verified: build a CA bundle, then fetch
#   bash scripts/setup_models.sh --insecure   # last resort: fetch with TLS verification OFF
#
# Prefer the default. It keeps verification ON by trusting your proxy's own CA,
# which is the correct fix — the proxy is not an attacker, it just is not in
# certifi's trust store. --insecure means accepting model weights over a
# connection you cannot authenticate; see the warning it prints.
# =============================================================================
set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.."

INSECURE=0
[ "${1:-}" = "--insecure" ] && INSECURE=1

PY=.venv/bin/python
[ -x "$PY" ] || { echo "error: .venv not found — run ./start.sh once first"; exit 1; }

BUNDLE="config/ca-bundle.pem"
HOSTS="huggingface.co cdn-lfs.huggingface.co cdn-lfs-us-1.hf.co"

# ── 1. Build a CA bundle: certifi + whatever CA the proxy presents ───────────
if [ "$INSECURE" -eq 0 ]; then
  echo "== building CA bundle (certifi + your proxy's chain) =="
  CERTIFI="$("$PY" -c 'import certifi;print(certifi.where())')"
  TMP="$(mktemp)"
  cp "$CERTIFI" "$TMP"
  for host in $HOSTS; do
    CHAIN="$(openssl s_client -showcerts -connect "$host:443" -servername "$host" </dev/null 2>/dev/null \
             | awk '/-----BEGIN CERTIFICATE-----/,/-----END CERTIFICATE-----/' || true)"
    n=$(printf '%s' "$CHAIN" | grep -c 'BEGIN CERTIFICATE' || true)
    if [ "${n:-0}" -gt 0 ]; then
      printf '%s\n' "$CHAIN" >> "$TMP"
      echo "   + $host  ($n certs)"
    else
      echo "   - $host  (no chain captured; skipping)"
    fi
  done
  mkdir -p config
  mv "$TMP" "$BUNDLE"
  chmod 644 "$BUNDLE"
  echo "   wrote $BUNDLE ($(grep -c 'BEGIN CERTIFICATE' "$BUNDLE") certs)"
  export REQUESTS_CA_BUNDLE="$PWD/$BUNDLE" SSL_CERT_FILE="$PWD/$BUNDLE" CURL_CA_BUNDLE="$PWD/$BUNDLE"
else
  echo "⚠  --insecure: TLS verification DISABLED for this download."
  echo "   Model weights are executable content; you are fetching them over a"
  echo "   connection whose peer cannot be authenticated. Do this only on a"
  echo "   network you trust, and prefer re-running without --insecure once the"
  echo "   proxy CA is available."
fi

# ── 2. Prefetch every enabled ensemble model ────────────────────────────────
echo "== prefetching enabled cpu_ensemble models =="
JGS_INSECURE="$INSECURE" "$PY" - <<'PYEOF'
import os, sys

if os.environ.get("JGS_INSECURE") == "1":
    # Blanket-disable verification for this process only. huggingface_hub has no
    # documented switch for it, so patch requests at the session level, which is
    # what it uses underneath.
    import requests, urllib3
    urllib3.disable_warnings()
    _orig = requests.Session.request
    def _unverified(self, *a, **kw):
        kw["verify"] = False
        return _orig(self, *a, **kw)
    requests.Session.request = _unverified

from huggingface_hub import snapshot_download

from app.core.config import settings

repos = [m.hf_repo for m in settings.ensemble_models if m.enabled and m.hf_repo]
if not repos:
    print("   no enabled cpu_ensemble models in config/config.yml — nothing to fetch")
    sys.exit(0)

failed = []
for repo in repos:
    try:
        path = snapshot_download(repo)
        print(f"   ✓ {repo}\n       {path}")
    except Exception as exc:
        failed.append(repo)
        print(f"   ✗ {repo}\n       {type(exc).__name__}: {str(exc)[:200]}")

if failed:
    print("\n   Still failing: " + ", ".join(failed))
    print("   If these are SSL errors, retry with: bash scripts/setup_models.sh --insecure")
    sys.exit(1)
PYEOF

echo ""
echo "✓ Done. Models are cached under ~/.cache/huggingface/hub, so the server"
echo "  loads them without network access from now on."
if [ "$INSECURE" -eq 0 ]; then
  echo "  start.sh picks up $BUNDLE automatically on future runs."
fi
