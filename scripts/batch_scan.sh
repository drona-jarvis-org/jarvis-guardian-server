#!/usr/bin/env bash
# Batch-scan every file in a folder through /api/v1/entities/scan, N at a time.
#
# - Progress (which file is running / done) goes to LOG_FILE (and stdout).
# - Results are JSON Lines (one JSON object per file, per line) appended to
#   OUTPUT_JSONL AS EACH BATCH FINISHES — not assembled and written once at
#   the end — so `tail -f "$OUTPUT_JSONL"` shows results as they land.
# - Files are processed BATCH_SIZE at a time, in parallel within a batch.
# - Everything you'd want to tweak is in the CONFIG block below.
#
# Usage:
#   ./scripts/batch_scan.sh
#   INPUT_DIR=/path/to/other/folder BATCH_SIZE=10 ./scripts/batch_scan.sh
#
# Turning OUTPUT_JSONL into one JSON array afterwards, if you want that shape:
#   python3 -c "import json,sys; print(json.dumps([json.loads(l) for l in open(sys.argv[1]) if l.strip()], indent=2))" "$OUTPUT_JSONL" > combined.json

set -uo pipefail   # no -e: one failed file must not kill the whole batch run

# jarvis_guard_server's own root (this script lives in <root>/scripts/) — used
# below so OUTPUT_JSONL/LOG_FILE default into <root>/logs/ regardless of the
# directory this script is invoked from.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ============================================================================
# CONFIG — tweak these
# ============================================================================

# Folder to scan. Every regular file directly inside it (non-recursive) that
# matches FILE_PATTERN is scanned.
INPUT_DIR="${INPUT_DIR:-/Users/abhijit.chaudhry/Downloads/03_split/relevant_context}"

# Glob, relative to INPUT_DIR. "*" = every file; "*.txt" = only .txt files.
FILE_PATTERN="${FILE_PATTERN:-*}"

# 0 = scan every matching file. Set e.g. 30 to only scan the first 30 (sorted
# by filename) — handy for a quick sample run before committing to the whole
# folder.
MAX_FILES="${MAX_FILES:-0}"

# How many files to scan concurrently per batch. Note this is CLIENT-side
# concurrency only — if the guard server's llm_layer/precision_control calls
# end up serialized behind one local model on its end, requests later in a
# batch can queue behind earlier ones rather than truly run in parallel.
# Raising this doesn't help if the server itself is the bottleneck.
BATCH_SIZE="${BATCH_SIZE:-5}"

# Per-file request timeout (seconds). A scan involves three detection layers
# plus an LLM precision-control pass, and with BATCH_SIZE>1 the later
# requests in a batch may queue behind earlier ones server-side (see above),
# so this needs real headroom — 120s was observed timing out on the 2nd/3rd
# file of a batch of 3 even though each file alone scans in well under a
# minute. Raise further if you see "non-JSON response" / "No such file or
# directory" errors in the output for files that aren't unusually large.
CURL_MAX_TIME="${CURL_MAX_TIME:-300}"

# jarvis_guard_server location and credentials. Leave APP_KEY/APP_SECRET
# blank to auto-register a fresh throwaway app via /api/v1/apps/register on
# every run (fine for ad-hoc batch runs; set real ones for a persistent key).
SERVER_URL="${SERVER_URL:-http://localhost:8600}"
APP_KEY="${APP_KEY:-}"
APP_SECRET="${APP_SECRET:-}"

# Where results/progress land — jarvis_guard_server's own logs/ folder by
# default, alongside jarvis_guard_server_pipeline.log / _llm.log.
OUTPUT_JSONL="${OUTPUT_JSONL:-$SCRIPT_DIR/logs/batch_scan_results.jsonl}"
LOG_FILE="${LOG_FILE:-$SCRIPT_DIR/logs/batch_scan_progress.log}"

# true  = skip files whose name is already a completed entry in OUTPUT_JSONL
#         (resume a previous run instead of re-scanning everything).
# false = start OUTPUT_JSONL/LOG_FILE fresh every run.
SKIP_EXISTING="${SKIP_EXISTING:-true}"

# ============================================================================
# End of config — the rest just executes the above.
# ============================================================================

mkdir -p "$(dirname "$OUTPUT_JSONL")" "$(dirname "$LOG_FILE")"
if [ "$SKIP_EXISTING" != "true" ]; then
  : > "$OUTPUT_JSONL"
  : > "$LOG_FILE"
else
  touch "$OUTPUT_JSONL" "$LOG_FILE"
fi
# OUTPUT_JSONL holds the same kind of content as jarvis_guard_server_pipeline.log
# (entity values and context quotes) — same 0600 treatment as that file.
chmod 600 "$OUTPUT_JSONL" "$LOG_FILE" 2>/dev/null || true

log() {
  echo "$(date '+%Y-%m-%d %H:%M:%S')  $*" | tee -a "$LOG_FILE"
}

# ── Server reachability check ────────────────────────────────────────────────
if ! curl -s -o /dev/null -w '' --max-time 5 "$SERVER_URL/health"; then
  log "ERROR: $SERVER_URL/health is not reachable — is jarvis_guard_server running?"
  exit 1
fi

# ── Credentials — auto-register a throwaway app if none given ───────────────
if [ -z "$APP_KEY" ] || [ -z "$APP_SECRET" ]; then
  log "No APP_KEY/APP_SECRET set — registering a throwaway app"
  REG_JSON=$(curl -s -X POST "$SERVER_URL/api/v1/apps/register" \
    -H "Content-Type: application/json" \
    -d "{\"app_name\":\"batch-scan-$(date +%s)\"}")
  APP_KEY=$(python3 -c "import json,sys; print(json.loads(sys.argv[1])['app_key'])" "$REG_JSON" 2>/dev/null)
  APP_SECRET=$(python3 -c "import json,sys; print(json.loads(sys.argv[1])['app_secret'])" "$REG_JSON" 2>/dev/null)
  if [ -z "$APP_KEY" ] || [ -z "$APP_SECRET" ]; then
    log "ERROR: failed to auto-register an app. Response: $REG_JSON"
    exit 1
  fi
  log "Registered app_key=$APP_KEY"
fi

# ── Build the file list ──────────────────────────────────────────────────────
# Portable read loop rather than `mapfile`/`readarray` — those need bash 4+,
# and macOS ships bash 3.2 as /bin/bash (mapfile errors out with "unbound
# variable" further down since it never populates FILES at all on 3.2).
FILES=()
while IFS= read -r -d '' f; do
  FILES+=("$f")
done < <(find "$INPUT_DIR" -maxdepth 1 -type f -name "$FILE_PATTERN" -print0 | sort -z)
if [ "${#FILES[@]}" -eq 0 ]; then
  log "ERROR: no files matching '$FILE_PATTERN' found in $INPUT_DIR"
  exit 1
fi
if [ "$MAX_FILES" -gt 0 ] && [ "$MAX_FILES" -lt "${#FILES[@]}" ]; then
  FILES=("${FILES[@]:0:$MAX_FILES}")
fi
TOTAL=${#FILES[@]}
log "Found $TOTAL file(s) in $INPUT_DIR (pattern '$FILE_PATTERN', batch size $BATCH_SIZE)"
log "Output: $OUTPUT_JSONL   Log: $LOG_FILE"

# ── Skip already-completed files (resume support) ────────────────────────────
if [ "$SKIP_EXISTING" = "true" ] && [ -s "$OUTPUT_JSONL" ]; then
  DONE_FILE=$(mktemp)
  python3 -c "
import json
with open('$OUTPUT_JSONL') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            print(json.loads(line)['file'])
        except Exception:
            pass
" > "$DONE_FILE" 2>/dev/null
  REMAINING=()
  for f in "${FILES[@]}"; do
    fname="$(basename "$f")"
    if ! grep -qxF "$fname" "$DONE_FILE"; then
      REMAINING+=("$f")
    fi
  done
  rm -f "$DONE_FILE"
  # "${REMAINING[@]:-}" not "${REMAINING[@]}": bash treats a truly-empty
  # array as unset under `set -u` (a long-standing bash gotcha, still present
  # in the bash 3.2 macOS ships as /bin/bash) — an all-skipped run would
  # otherwise die here with "unbound variable" instead of reporting 0 left.
  SKIPPED=$(( TOTAL - ${#REMAINING[@]:-0} ))
  if [ "$SKIPPED" -gt 0 ]; then
    log "Skipping $SKIPPED already-completed file(s) from a previous run"
  fi
  FILES=("${REMAINING[@]:-}")
  # A 1-element array holding "" (possible if REMAINING was empty) must not
  # count as one file left to scan.
  if [ "${#FILES[@]}" -eq 1 ] && [ -z "${FILES[0]}" ]; then
    FILES=()
  fi
  TOTAL=${#FILES[@]}
fi

if [ "$TOTAL" -eq 0 ]; then
  log "Nothing left to scan — all files already completed. Done."
  exit 0
fi

TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

# One file: text -> JSON payload -> POST -> {file, http_status, ...response} -> $3
scan_one() {
  # Backgrounding a function ("scan_one ... &") forks a subshell that
  # INHERITS the main script's `trap ... EXIT` (rm -rf "$TMP_DIR" below) —
  # without this reset, whichever parallel file in the batch finishes first
  # deletes $TMP_DIR out from under every other file still being scanned in
  # the same batch, which surfaced as "no such file or directory" reading
  # perfectly good in-flight results.
  trap - EXIT
  local path="$1" fname="$2" outfile="$3"
  local payload_file="${outfile}.payload"
  local body_file="${outfile}.body"

  python3 -c "
import json, sys
text = open(sys.argv[1], encoding='utf-8', errors='replace').read()
json.dump({'text': text}, open(sys.argv[2], 'w'))
" "$path" "$payload_file"

  local http_code
  http_code=$(curl -s -o "$body_file" -w "%{http_code}" --max-time "$CURL_MAX_TIME" \
    -X POST "$SERVER_URL/api/v1/entities/scan" \
    -H "X-App-Key: $APP_KEY" -H "X-App-Secret: $APP_SECRET" \
    -H "Content-Type: application/json" \
    --data-binary "@$payload_file")

  python3 -c "
import json, sys
fname, http_code, body_path, out_path = sys.argv[1:5]
if http_code == '000':
    # curl never got a response at all — connection failed, or it hit
    # CURL_MAX_TIME. Not a JSON-parsing problem, so say so plainly rather
    # than a confusing 'expecting value' / file-not-found message.
    result = {'ok': False, 'error': f'no response from server (timeout after CURL_MAX_TIME, or connection failed)'}
else:
    try:
        with open(body_path) as f:
            result = json.load(f)
    except Exception as e:
        result = {'ok': False, 'error': f'non-JSON response ({e})'}
record = {'file': fname, 'http_status': int(http_code), **result}
with open(out_path, 'w') as f:
    json.dump(record, f)
" "$fname" "$http_code" "$body_file" "$outfile"

  rm -f "$payload_file" "$body_file"
}

# ── Run in batches of BATCH_SIZE, appending each batch's results as it finishes ──
i=0
done_count=0
while [ "$i" -lt "$TOTAL" ]; do
  batch_end=$(( i + BATCH_SIZE > TOTAL ? TOTAL : i + BATCH_SIZE ))
  log "── Batch: files $((i+1))-$batch_end of $TOTAL ──"

  pids=()
  for (( j=i; j<batch_end; j++ )); do
    f="${FILES[$j]}"
    fname="$(basename "$f")"
    log "  [$((j+1))/$TOTAL] scanning: $fname"
    scan_one "$f" "$fname" "$TMP_DIR/$((j+1)).json" &
    pids+=($!)
  done
  for pid in "${pids[@]}"; do wait "$pid"; done

  # Batch done — append results IN ORDER, one JSON object per line.
  for (( j=i; j<batch_end; j++ )); do
    idx=$((j+1))
    fname="$(basename "${FILES[$j]}")"
    result_file="$TMP_DIR/$idx.json"
    if [ -s "$result_file" ]; then
      cat "$result_file" >> "$OUTPUT_JSONL"
      echo >> "$OUTPUT_JSONL"
      has_sensitive=$(python3 -c "
import json
try:
    print(json.load(open('$result_file')).get('has_sensitive_data', '?'))
except Exception:
    print('?')
")
      log "  [$idx/$TOTAL] done: $fname  (has_sensitive_data=$has_sensitive)"
      done_count=$((done_count+1))
    else
      log "  [$idx/$TOTAL] FAILED: $fname — no result produced"
      echo "{\"file\": $(python3 -c 'import json,sys;print(json.dumps(sys.argv[1]))' "$fname"), \"ok\": false, \"error\": \"scan_one produced no output\"}" >> "$OUTPUT_JSONL"
    fi
    rm -f "$result_file"
  done

  i=$batch_end
done

log "All done. $done_count/$TOTAL scanned successfully."
log "Results (JSON Lines): $OUTPUT_JSONL"
log "Log: $LOG_FILE"
