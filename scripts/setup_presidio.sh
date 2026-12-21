#!/usr/bin/env bash
# Installs everything presidio_detection_mode needs (see README.md and
# app/models/presidio_adapter.py) into this project's existing virtualenv.
#
# CPU-only: this installs vanilla `spacy` (no `spacy[cuda*]`/GPU extras), and
# the adapter itself calls `spacy.require_cpu()` before loading the model, so
# no GPU is ever used regardless of what the host has installed.
#
# Usage (run from the repo root, after the normal
#   python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
# has already been done):
#   bash scripts/setup_presidio.sh
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

if [ ! -d .venv ]; then
  echo "error: .venv not found — run 'python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt' first" >&2
  exit 1
fi

PIP=.venv/bin/pip
PYTHON=.venv/bin/python

echo "== installing presidio-analyzer + spacy (CPU-only) =="
"$PIP" install "presidio-analyzer>=2.2,<3" "spacy>=3.7,<3.8"

echo "== installing the en_core_web_lg spaCy model (~587MB) =="
"$PIP" install "en_core_web_lg @ https://github.com/explosion/spacy-models/releases/download/en_core_web_lg-3.7.1/en_core_web_lg-3.7.1-py3-none-any.whl"

echo "== verifying the analyzer loads on CPU =="
"$PYTHON" - <<'PYEOF'
import spacy
spacy.require_cpu()

from presidio_analyzer import AnalyzerEngine
from presidio_analyzer.nlp_engine import NlpEngineProvider

provider = NlpEngineProvider(nlp_configuration={
    "nlp_engine_name": "spacy",
    "models": [{"lang_code": "en", "model_name": "en_core_web_lg"}],
})
analyzer = AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["en"])
results = analyzer.analyze(text="My name is Priya Sharma, email priya.sharma@example.com", language="en")
assert results, "expected at least one entity to be detected"
print(f"OK — detected {len(results)} entities: {[r.entity_type for r in results]}")
PYEOF

echo "== done — set presidio_detection_mode: true in config/config.yml and restart the server =="
