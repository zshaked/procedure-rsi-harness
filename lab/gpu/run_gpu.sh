#!/usr/bin/env bash
# One command for the GPU-pod measurement runs (lab/GPU_RUNBOOK.md G0-G2, optional G3).
# Self-hosted model via vLLM on this pod: every call is free (LAB_LOCAL=1), so the power gate and
# spend guard do not apply. Outputs stay in $LAB_RUNS_DIR (outside the repo); the only thing to
# bring back is the summary JSON printed at the end.
#
#   MODEL_PATH=/path/to/weights bash lab/gpu/run_gpu.sh              # G0 G1 G2
#   MODEL_PATH=... STAGES="g3" bash lab/gpu/run_gpu.sh                # edit test with repeats
#
# Settings (env):
#   MODEL_PATH      required: local path (or registry id vLLM can load) of the model weights
#   SERVED_NAME     name vLLM serves it under (default qwen3-aw)
#   PORT            default 8766
#   VLLM_PY         python with vllm installed (default: python3)
#   APPWORLD_PY     python with appworld installed (default: python3)
#   STAGES          any of: g0 g1 g2 g3 t3 (default "g0 g1 g2"); t3 = verifier transfer (PROGRAM.md T3 step 1)
#   VLLM_EXTRA      extra vllm serve flags (e.g. "--tensor-parallel-size 2 --max-model-len 65536")
#   G2_SEEDS        default "100 101 102 103 104 105 106 107 108 109"
#   G2_TASKS        default 30
#   G3_REPEATS      default 7
#   T3_DEV_SEEDS    default "100 101"  (plain runs on the dev split for the verifiers to judge)
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
: "${MODEL_PATH:?set MODEL_PATH to the model weights}"
SERVED_NAME="${SERVED_NAME:-qwen3-aw}"
PORT="${PORT:-8766}"
VLLM_PY="${VLLM_PY:-python3}"
APPWORLD_PY="${APPWORLD_PY:-python3}"
STAGES="${STAGES:-g0 g1 g2}"
VLLM_EXTRA="${VLLM_EXTRA:-}"
G2_SEEDS="${G2_SEEDS:-100 101 102 103 104 105 106 107 108 109}"
G2_TASKS="${G2_TASKS:-30}"
G3_REPEATS="${G3_REPEATS:-7}"
T3_DEV_SEEDS="${T3_DEV_SEEDS:-100 101}"

export LAB_LOCAL=1
export LAB_PROXY_URL="http://127.0.0.1:${PORT}"
export LAB_LOCAL_MODEL="$SERVED_NAME"
export LAB_RUNS_DIR="${LAB_RUNS_DIR:-$HOME/lab_runs}"
export LAB_BUDGET_USD=0
export APPWORLD_PYTHON="$APPWORLD_PY"
mkdir -p "$LAB_RUNS_DIR/gpu_logs"
LOGS="$LAB_RUNS_DIR/gpu_logs"
cd "$REPO"

# ---- preflight
"$APPWORLD_PY" -c "import appworld" || { echo "appworld not importable with $APPWORLD_PY"; exit 1; }
"$VLLM_PY" -c "import vllm" || { echo "vllm not importable with $VLLM_PY"; exit 1; }
case "$REPO" in "$LAB_RUNS_DIR"*) echo "LAB_RUNS_DIR must be outside the repo"; exit 1;; esac

VLLM_PID=""
stop_vllm() { if [ -n "$VLLM_PID" ]; then kill "$VLLM_PID" 2>/dev/null || true; wait "$VLLM_PID" 2>/dev/null || true; VLLM_PID=""; fi; }
trap stop_vllm EXIT
start_vllm() {  # $1 = b1 (one sequence at a time, fixed seed) | batched
  stop_vllm
  local extra=""
  [ "$1" = "b1" ] && extra="--max-num-seqs 1"
  echo "[gpu] starting vLLM ($1)"
  # shellcheck disable=SC2086
  "$VLLM_PY" -m vllm.entrypoints.openai.api_server --model "$MODEL_PATH" --served-model-name "$SERVED_NAME" \
    --host 127.0.0.1 --port "$PORT" --seed 0 $extra $VLLM_EXTRA > "$LOGS/vllm_$1.log" 2>&1 &
  VLLM_PID=$!
  for _ in $(seq 1 180); do
    if curl -sf "http://127.0.0.1:${PORT}/v1/models" > /dev/null; then echo "[gpu] vLLM up"; return 0; fi
    kill -0 "$VLLM_PID" 2>/dev/null || { echo "vLLM exited; see $LOGS/vllm_$1.log"; tail -20 "$LOGS/vllm_$1.log"; exit 1; }
    sleep 10
  done
  echo "vLLM did not come up in 30 min; see $LOGS/vllm_$1.log"; exit 1
}
has() { case " $STAGES " in *" $1 "*) return 0;; *) return 1;; esac; }

if has g0 || has g1; then start_vllm b1; fi
if has g0; then
  echo "[gpu] G0 smoke"
  "$APPWORLD_PY" lab/appworld_lab/agent.py --split dev --first 3 --tag gpu_smoke 2>&1 | tee "$LOGS/g0.log"
fi
if has g1; then
  echo "[gpu] G1 determinism, one sequence at a time"
  "$APPWORLD_PY" lab/appworld_lab/edit_test.py --mode noise --noise-tasks 10 --repeats 3 \
    --tag gpu_noise_b1 --workers 1 2>&1 | tee "$LOGS/g1_b1.log"
fi
if has g1 || has g2 || has g3 || has t3; then start_vllm batched; fi
if has g1; then
  echo "[gpu] G1 determinism, batched serving"
  "$APPWORLD_PY" lab/appworld_lab/edit_test.py --mode noise --noise-tasks 10 --repeats 3 \
    --tag gpu_noise_batched --workers 8 2>&1 | tee "$LOGS/g1_batched.log"
fi
if has g2; then
  echo "[gpu] G2 variance: $G2_TASKS train tasks x seeds $G2_SEEDS, default temperature"
  pids=()
  for s in $G2_SEEDS; do
    "$APPWORLD_PY" lab/appworld_lab/agent.py --split train --first "$G2_TASKS" --seed "$s" \
      --tag "gpu_var30x10_s$s" > "$LOGS/g2_s$s.log" 2>&1 &
    pids+=($!)
  done
  fail=0; for p in "${pids[@]}"; do wait "$p" || fail=1; done
  [ "$fail" = 0 ] || echo "[gpu] some G2 seeds exited non-zero; see $LOGS/g2_s*.log (agent.py does not resume: rerunning a seed repeats all its tasks)"
fi
if has g3; then
  echo "[gpu] G3 edit test, $G3_REPEATS repeats"
  "$APPWORLD_PY" lab/appworld_lab/edit_test.py --mode edits --edit-repeats "$G3_REPEATS" \
    --tag gpu_edit6 --workers 8 2>&1 | tee "$LOGS/g3.log"
fi
if has t3; then
  echo "[gpu] T3: plain runs on the dev split, then three verifiers judge dev runs"
  pids=()
  for s in $T3_DEV_SEEDS; do
    "$APPWORLD_PY" lab/appworld_lab/agent.py --split dev --seed "$s" --tag "gpu_dev_s$s" \
      > "$LOGS/t3_dev_s$s.log" 2>&1 &
    pids+=($!)
  done
  for p in "${pids[@]}"; do wait "$p" || true; done
  "$APPWORLD_PY" lab/verifier/transfer.py checklist > "$LOGS/t3_checklist.log" 2>&1
  for v in self_report judge checklist; do
    "$APPWORLD_PY" lab/verifier/transfer.py score --verifier "$v" --splits dev --max-runs 2000 \
      2>&1 | tee "$LOGS/t3_$v.log"
  done
  "$APPWORLD_PY" lab/verifier/transfer.py report | tee "$LAB_RUNS_DIR/t3_report.json"
fi
stop_vllm

echo "[gpu] summary (paste this back; it holds no task text or outputs):"
"$APPWORLD_PY" lab/gpu/summarize.py --out "$LAB_RUNS_DIR/gpu_summary.json"
