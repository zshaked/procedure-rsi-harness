#!/usr/bin/env bash
# X1 smoke test on Apple silicon (the Mac mini). Usage, from the repository root or pilot/:
#   ./pilot/run_x1_smoke.sh                     two default models, Q0-Q4, 4 samples each
#   ./pilot/run_x1_smoke.sh --samples 2         any x1_smoke.py flags pass through
# Needs Python 3.10+, about 6 GB free disk for the two models, and access to huggingface.co.
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
  echo "This needs an Apple-silicon Mac (MLX). Use --backend reference elsewhere for a pipeline check." >&2
fi
python3 -m venv .venv_x1
source .venv_x1/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt scipy
pip install -q mlx-lm || echo 'mlx-lm not installed (not an Apple-silicon Mac?)'
export PILOT_RUNS="${PILOT_RUNS:-$HOME/pilot_runs}"
if [[ ! -f data2/Q1.jsonl ]]; then python3 bench2.py build; fi
python3 x1_smoke.py --backend reference --policies Q1 --samples 1 > /dev/null && echo "pipeline self-test: ok"
rm -f results/x1_smoke_reference.json; rm -rf results/x1_smoke_src/reference_*
python3 x1_smoke.py "$@" 2>&1 | tee results/x1_smoke_log.txt
echo
echo "Done. Results: pilot/results/x1_smoke_*.json and pilot/results/x1_smoke_log.txt"
echo "To share them: git checkout -b x1-smoke-results && git add pilot/results/x1_smoke* && git commit -m 'X1 smoke results' && git push -u origin x1-smoke-results"
