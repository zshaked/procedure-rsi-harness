#!/usr/bin/env bash
# One-command SageMaker GPU Pod RSI launcher (Stages R1-R4).
# Mirrors lab/gpu/run_gpu.sh env vars and vLLM lifecycle; zero Hugging Face downloads at runtime.
# Stops vLLM cleanly before PyTorch+PEFT LoRA training (R2, R4) so 100% GPU VRAM is free,
# and restarts vLLM with `--enable-lora --lora-modules ...` between Self-HPO generations.
#
#   MODEL_PATH=/path/to/weights bash lab/gpu_rsi/run_rsi_pod.sh
#   MODEL_PATH=/path/to/weights STAGES="r1 r3" VLLM_EXTRA="--tensor-parallel-size 2" bash lab/gpu_rsi/run_rsi_pod.sh
#   MODEL_PATH=/path/to/weights QLoRA_4BIT=1 STAGES="r2" bash lab/gpu_rsi/run_rsi_pod.sh
#
# Settings (env):
#   MODEL_PATH      required: local directory of model weights (zero HF downloads)
#   SERVED_NAME     name vLLM serves base model under (default qwen3-rsi)
#   PORT            default 8766
#   VLLM_PY         python with vllm installed (default: python3)
#   TRAIN_PY        python with torch+transformers+peft+trl+datasets installed (default: python3)
#   STAGES          any subset of: r1 r2 r3 r4 (default "r1 r2 r3 r4")
#   VLLM_EXTRA      extra vllm flags (e.g. "--tensor-parallel-size 2 --max-model-len 16384")
#   LAB_RUNS_DIR    outside the repo (default: $HOME/lab_runs)
#   POD_NO_THINK    1 (default, appends Qwen3 /no_think) or 0
#   R2_MAX_GEN      number of Self-HPO LoRA generations (default: 3)
#   R2_EPOCHS       LoRA epochs per generation (default: 2)
#   R2_LR           LoRA learning rate (default: 2e-4)
#   R2_RECOVERY_W   advantage weight for multi-attempt recovery wins (default: 2.0)
#   QLORA_4BIT      set to 1 on 24GB-48GB GPU pods to train 27B-32B LoRA in 4-bit NF4
#   R4_BACKEND      "lora" (default on GPU) or "ridge_mlp"
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
: "${MODEL_PATH:?set MODEL_PATH to local model weights directory}"
SERVED_NAME="${SERVED_NAME:-qwen3-rsi}"
PORT="${PORT:-8766}"
VLLM_PY="${VLLM_PY:-python3}"
TRAIN_PY="${TRAIN_PY:-python3}"
STAGES="${STAGES:-r1 r2 r3 r4}"
VLLM_EXTRA="${VLLM_EXTRA:-}"
POD_NO_THINK="${POD_NO_THINK:-1}"
R2_MAX_GEN="${R2_MAX_GEN:-3}"
R2_EPOCHS="${R2_EPOCHS:-2}"
R2_LR="${R2_LR:-2e-4}"
R2_RECOVERY_W="${R2_RECOVERY_W:-2.0}"
QLORA_4BIT="${QLORA_4BIT:-0}"
R4_BACKEND="${R4_BACKEND:-lora}"

export LAB_LOCAL=1
export LAB_PROXY_URL="http://127.0.0.1:${PORT}"
export LAB_LOCAL_MODEL="$SERVED_NAME"
export LAB_RUNS_DIR="${LAB_RUNS_DIR:-$HOME/lab_runs}"
export LAB_BUDGET_USD=0
export POD_NO_THINK="$POD_NO_THINK"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

LOGS="$LAB_RUNS_DIR/rsi_pod/logs"
mkdir -p "$LOGS"
cd "$REPO"

# ---- preflight
case "$REPO" in "$LAB_RUNS_DIR"*) echo "LAB_RUNS_DIR must be outside the repo"; exit 1;; esac
[ -d "$MODEL_PATH" ] || { echo "MODEL_PATH must be an existing local directory (no HF downloads): $MODEL_PATH"; exit 1; }

has() { case " $STAGES " in *" $1 "*) return 0;; *) return 1;; esac; }

if has r1 || has r2 || has r3; then
  "$VLLM_PY" -c "import vllm" || { echo "vllm not importable with $VLLM_PY"; exit 1; }
fi
if has r2 || { has r4 && [ "$R4_BACKEND" = "lora" ]; }; then
  "$TRAIN_PY" -c "import torch, transformers, peft" || { echo "torch/transformers/peft not importable with $TRAIN_PY"; exit 1; }
fi

# Strict 0%-FN preflight check before launching GPU server
echo "[rsi-pod] running strict 0.0%-FN preflight (Train-30 + Test-30)"
"$TRAIN_PY" -c "import sys; sys.path.insert(0, 'lab/gpu_rsi'); import sound_harness as SH; SH.run_strict_preflight()"

VLLM_PID=""
stop_vllm() {
  if [ -n "$VLLM_PID" ]; then
    echo "[rsi-pod] stopping vLLM (pid=$VLLM_PID)"
    kill "$VLLM_PID" 2>/dev/null || true
    wait "$VLLM_PID" 2>/dev/null || true
    VLLM_PID=""
    sleep 3
  fi
}
trap stop_vllm EXIT

start_vllm() { # $1 = tag, $2 = optional lora modules string ("gen1=/path gen2=/path")
  stop_vllm
  local tag="$1"
  local loras="${2:-}"
  local lora_args=""
  if [ -n "$loras" ]; then
    lora_args="--enable-lora --lora-modules $loras"
  fi
  echo "[rsi-pod] starting vLLM ($tag) on 127.0.0.1:${PORT}"
  # shellcheck disable=SC2086
  "$VLLM_PY" -m vllm.entrypoints.openai.api_server \
    --model "$MODEL_PATH" --served-model-name "$SERVED_NAME" \
    --host 127.0.0.1 --port "$PORT" --seed 0 $lora_args $VLLM_EXTRA \
    > "$LOGS/vllm_${tag}.log" 2>&1 &
  VLLM_PID=$!
  for _ in $(seq 1 180); do
    if curl -sf "http://127.0.0.1:${PORT}/v1/models" > /dev/null; then
      echo "[rsi-pod] vLLM ($tag) ready"
      return 0
    fi
    kill -0 "$VLLM_PID" 2>/dev/null || { echo "vLLM exited; tail $LOGS/vllm_${tag}.log:"; tail -25 "$LOGS/vllm_${tag}.log"; exit 1; }
    sleep 10
  done
  echo "vLLM ($tag) did not come up in 30 min; see $LOGS/vllm_${tag}.log"
  exit 1
}

QLORA_FLAG=""
[ "$QLORA_4BIT" = "1" ] && QLORA_FLAG="--qlora-4bit"

# ---- Stage R1: Powered n=30 / 201-assertion scaling & ablations (5 arms)
if has r1; then
  start_vllm "r1_base"
  echo "[rsi-pod] Stage R1: 5 compute-matched arms on TEST_30 (n=30, 201 assertions)"
  "$TRAIN_PY" lab/gpu_rsi/run_r1_sound_exec.py \
    --runs-dir "$LAB_RUNS_DIR" --model "$SERVED_NAME" --port "$PORT" \
    2>&1 | tee "$LOGS/r1.log"
fi

# ---- Stage R2: Gen 0 -> Gen 1 -> Gen 2 -> Gen 3 Self-HPO LoRA compounding
if has r2; then
  echo "[rsi-pod] Stage R2: Gen 0..${R2_MAX_GEN} Self-HPO LoRA compounding + Unsound Gen-1 control"
  # Ensure base vLLM is running for Gen 0 eval & harvest
  if [ -z "$VLLM_PID" ]; then start_vllm "r2_gen0"; fi

  "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
    --phase eval --gen 0 --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" --port "$PORT" \
    2>&1 | tee "$LOGS/r2_eval_gen0.log"
  "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
    --phase harvest --gen 0 --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" --port "$PORT" \
    2>&1 | tee "$LOGS/r2_harvest_gen0.log"

  LORA_MODULES=""
  for g in $(seq 1 "$R2_MAX_GEN"); do
    # Free 100% GPU VRAM before PyTorch+PEFT LoRA fine-tuning
    stop_vllm
    echo "[rsi-pod] R2 training LoRA gen${g} (vLLM stopped, 100% VRAM free)"
    TRAIN_UNSOUND_FLAG=""
    [ "$g" = "1" ] && TRAIN_UNSOUND_FLAG="--train-unsound"
    # shellcheck disable=SC2086
    "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
      --phase train --gen "$g" --runs-dir "$LAB_RUNS_DIR" --model-path "$MODEL_PATH" \
      --served-name "$SERVED_NAME" --recovery-weight "$R2_RECOVERY_W" \
      --epochs "$R2_EPOCHS" --lr "$R2_LR" $QLORA_FLAG $TRAIN_UNSOUND_FLAG \
      2>&1 | tee "$LOGS/r2_train_gen${g}.log"

    ADAPTER_DIR="$LAB_RUNS_DIR/rsi_pod/r2/adapter_gen${g}/lora_adapter"
    if [ -d "$ADAPTER_DIR" ]; then
      LORA_MODULES="${LORA_MODULES:+$LORA_MODULES }gen${g}=${ADAPTER_DIR}"
    fi
    UNSOUND_DIR="$LAB_RUNS_DIR/rsi_pod/r2/adapter_unsound_gen1/lora_adapter"
    if [ "$g" = "1" ] && [ -d "$UNSOUND_DIR" ]; then
      LORA_MODULES="${LORA_MODULES:+$LORA_MODULES }unsound_gen1=${UNSOUND_DIR}"
    fi

    start_vllm "r2_gen${g}" "$LORA_MODULES"

    "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
      --phase eval --gen "$g" --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" --port "$PORT" \
      2>&1 | tee "$LOGS/r2_eval_gen${g}.log"

    if [ "$g" = "1" ] && [ -d "$UNSOUND_DIR" ]; then
      "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
        --phase eval --gen 1 --unsound --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" --port "$PORT" \
        2>&1 | tee "$LOGS/r2_eval_unsound_gen1.log"
    fi

    if [ "$g" -lt "$R2_MAX_GEN" ]; then
      "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
        --phase harvest --gen "$g" --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" --port "$PORT" \
        2>&1 | tee "$LOGS/r2_harvest_gen${g}.log"
    fi
  done

  "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
    --phase summarize --max-gen "$R2_MAX_GEN" --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" \
    2>&1 | tee "$LOGS/r2_summary.log"
fi

# ---- Stage R3: Cross-domain Level-2 sound-verifier synthesis (n=20 -> unseen algorithmic n=10)
if has r3; then
  if [ -z "$VLLM_PID" ]; then start_vllm "r3_base"; fi
  echo "[rsi-pod] Stage R3: Cross-domain Level-2 sound-verifier synthesis"
  "$TRAIN_PY" lab/gpu_rsi/run_r3_level2.py \
    --runs-dir "$LAB_RUNS_DIR" --model "$SERVED_NAME" --port "$PORT" \
    2>&1 | tee "$LOGS/r3.log"
fi

# Stop vLLM before R4 LoRA training so 100% GPU VRAM is free
stop_vllm

# ---- Stage R4: Within-task edit-grouped CV world model on AppWorld G2/G3 runs
if has r4; then
  echo "[rsi-pod] Stage R4: Edit-grouped within-task CV world model (backend=${R4_BACKEND})"
  "$TRAIN_PY" lab/gpu_rsi/run_r4_world_model.py \
    --runs-dir "$LAB_RUNS_DIR" --backend "$R4_BACKEND" --model-path "$MODEL_PATH" \
    2>&1 | tee "$LOGS/r4.log"
fi

echo "[rsi-pod] === SAFE PASTE-BACK SUMMARY (leak-scanned; no code/task/URL/path text) ==="
"$TRAIN_PY" lab/gpu_rsi/summarize_rsi.py \
  --runs-dir "$LAB_RUNS_DIR" \
  --out "$LAB_RUNS_DIR/rsi_pod/rsi_pod_summary.json"
