#!/usr/bin/env bash
# Rebuild viewer/assets and viewer/layers.json from terrain/ and data/processed/.
# Optional: viewer/refresh.sh 2049   (height samples on a side; default 1025)
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
if [[ ! -x .venv/bin/python ]]; then
  echo "missing $root/.venv — the project virtualenv is required" >&2
  exit 1
fi
exec nice -n 10 .venv/bin/python -u viewer/refresh.py "$@"
