#!/usr/bin/env bash
# Daily job: pull CRM -> crawl website -> match -> propose. READ-ONLY: never writes to the CRM.
# Writes only happen when a reviewer approves a card in the review app (ARCHITECTURE §0).
set -euo pipefail
cd "$(dirname "$0")"
set -a; [ -f .env ] && source .env; set +a
PY=${PY:-.venv/bin/python}
mkdir -p logs out state
echo "== $(date -u +%FT%TZ) daily run"
$PY pull.py
$PY scrape.py
$PY propose.py
