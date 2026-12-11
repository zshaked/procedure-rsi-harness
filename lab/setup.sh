#!/usr/bin/env bash
# One-time setup: Harness² at the pinned commit + the Claude Code patch, JobBench data.
# Run from the repo root:  bash lab/setup.sh
set -euo pipefail
LAB="$(cd "$(dirname "$0")" && pwd)"
EXT="$(cd "$LAB/../.." && pwd)/external"
PIN=6868817518876de8fd170c6a8354daca273b6191
mkdir -p "$EXT"
if [ ! -d "$EXT/harness2/.git" ]; then
  git clone https://github.com/google-research/harness2 "$EXT/harness2"
fi
cd "$EXT/harness2"
git checkout -q "$PIN"
git apply --check "$LAB/patches/harness2-claude-code.patch" 2>/dev/null \
  && git apply "$LAB/patches/harness2-claude-code.patch" \
  || echo "patch already applied (or conflicts: check git status)"
uv venv -q --python 3.12 .venv
. .venv/bin/activate
uv pip install -q -e '.[render]'
harness2-setup jb          # downloads JobBench main (public Hugging Face dataset) + judge deps
echo "Setup done. Harness² at $EXT/harness2. Next: write $EXT/harness2/.env (see lab/RUN_ON_BEDROCK.md)."
