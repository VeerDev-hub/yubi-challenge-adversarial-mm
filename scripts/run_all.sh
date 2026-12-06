#!/bin/sh
# End-to-end routine used by `make run` and as the container's default command.
#   1. the automated test suite (unit, edge-case, property-based and stateful invariants)
#   2. the out-of-sample evaluation sweep, benchmarks and report generation
# Environment knobs: SEEDS (default 8), STEPS (default 3000), WORKERS (default: cores-1).
set -eu
cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"

echo "==> [1/2] test suite"
"$PY" -m pytest

echo "==> [2/2] out-of-sample evaluation"
set -- --seeds "${SEEDS:-8}" --steps "${STEPS:-3000}" --out "${OUT:-reports}"
if [ -n "${WORKERS:-}" ]; then set -- "$@" --workers "$WORKERS"; fi
PYTHONPATH="${PYTHONPATH:-src}" "$PY" -m mm_agent evaluate "$@"
