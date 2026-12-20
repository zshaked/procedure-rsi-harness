#!/usr/bin/env bash
# One-command SageMaker GPU Pod RSI launcher (Stages R1-R5, 8x L40S split-GPU aware).
# Mirrors lab/gpu/run_gpu.sh env vars and vLLM lifecycle; zero Hugging Face downloads at runtime.
#
# Two GPU layouts:
#   - SPLIT_GPU=1 (`g6e.48xlarge` 8x L40S): GPUs 0-3 (`SERVE_GPUS`) run vLLM with
#     `--enable-lora` + `VLLM_ALLOW_RUNTIME_LORA_UPDATING=True` continuously while GPUs 4-7
#     (`TRAIN_GPUS`) train R2/R4/R5 LoRA & GRPO without tearing down vLLM (~40% faster!).
#   - SPLIT_GPU=0 (default fallback for 1-4 GPU pods): stops vLLM cleanly before PyTorch+PEFT
#     LoRA training (R2, R4) so 100% GPU VRAM is free, then restarts vLLM with `--enable-lora`.
#
# Examples:
#   # g6e.48xlarge (8x L40S) split-GPU full R1-R5 suite:
#   MODEL_PATH=/path/to/weights SPLIT_GPU=1 SERVE_GPUS="0,1,2,3" TRAIN_GPUS="4,5,6,7" \
#     VLLM_EXTRA="--tensor-parallel-size 4 --max-model-len 16384" \
#     STAGES="r1 r2 r3 r4 r5" bash lab/gpu_rsi/run_rsi_pod.sh
#
#   # g6e.48xlarge T4 AppWorld GRPO pilot (50 train tasks x 1 epoch, dev x 3 seeds):
#   MODEL_PATH=/path/to/weights SPLIT_GPU=1 SERVE_GPUS="0,1,2,3" TRAIN_GPUS="4,5,6,7" \
#     VLLM_EXTRA="--tensor-parallel-size 4 --max-model-len 32768" \
#     STAGES="r5" R5_ENV="appworld" R5_MAX_TRAIN_TASKS=50 R5_EVAL_SPLIT="dev" \
#     bash lab/gpu_rsi/run_rsi_pod.sh
#
#   # Single-GPU / 4x A10G fallback (SPLIT_GPU=0):
#   MODEL_PATH=/path/to/weights QLORA_4BIT=1 STAGES="r1 r2 r3 r4" bash lab/gpu_rsi/run_rsi_pod.sh
#
# Settings (env):
#   MODEL_PATH         required: local directory of model weights (zero HF downloads)
#   SERVED_NAME        name vLLM serves base model under (default qwen3-rsi)
#   PORT               default 8766
#   VLLM_PY            python with vllm installed (default: python3)
#   TRAIN_PY           python with torch+transformers+peft+trl+datasets installed (default: python3)
#   STAGES             any subset of: r1 r2 r3 r4 r5 (default "r1 r2 r3 r4")
#   SPLIT_GPU          1 = 8xL40S split serving/training; 0 = single-pool fallback (default: 0)
#   SERVE_GPUS         CUDA_VISIBLE_DEVICES for vLLM when SPLIT_GPU=1 (default: "0,1,2,3")
#   TRAIN_GPUS         CUDA_VISIBLE_DEVICES for PyTorch/PEFT when SPLIT_GPU=1 (default: "4,5,6,7")
#   VLLM_EXTRA         extra vllm flags (e.g. "--tensor-parallel-size 2 --max-model-len 16384")
#   LAB_RUNS_DIR       outside the repo (default: $HOME/lab_runs)
#   POD_NO_THINK       1 (default, appends Qwen3 /no_think) or 0
#   TEST_SPLIT         held-out code_bundle split: "fresh70" (default, 70 brand-new tasks), "powered100", "test30", or "core15"
#   CALIB_SPLIT        strictly disjoint MDE calibration split: "train30" (default), "test30", or "core15"
#   R2_MAX_GEN         number of Self-HPO LoRA generations (default: 3)
#   R2_EPOCHS          LoRA epochs per generation (default: 2)
#   R2_LR              LoRA learning rate (default: 2e-4)
#   R2_RECOVERY_W      advantage weight for multi-attempt recovery wins (default: 2.0)
#   QLORA_4BIT         set to 1 on 24GB-48GB GPU pods to train 27B-32B LoRA in 4-bit NF4
#   R4_BACKEND         "lora" (default on GPU) or "ridge_mlp"
#   R5_ENV             "code_bundle" (default) or "appworld"
#   R5_BACKEND         "lora" (default) or "dry_run"
#   R5_GROUP_SIZE      GRPO group size G (default: 8)
#   R5_CLIP_LOW        DAPO lower clip epsilon (default: 0.20)
#   R5_CLIP_HIGH       DAPO Clip-Higher upper epsilon (default: 0.28)
#   R5_KL_BETA         Reference-policy KL anchor beta (default: 0.04)
#   R5_LR              GRPO LoRA learning rate (default: 1e-5)
#   R5_TRAIN_EPOCHS    GRPO outer epochs (default: 1)
#   R5_MAX_TRAIN_TASKS Train tasks for GRPO (default: 30; set 50 for AppWorld T4 pilot)
#   R5_MAX_EVAL_TASKS  Held-out tasks for 2x2 eval (default: 30)
#   R5_EVAL_SPLIT      AppWorld eval split ("dev" for pilot, "test_normal" for main)
#   R5_EVAL_SEEDS      Comma-separated seeds for paired 2x2 eval (default: "100,101,102")
#   R5_HARNESS_DIR     Optional AppWorld harness directory for 2x2 eval
#   R5_PILOT_MDE       Pilot MDE gate threshold (default: 0.08)
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
: "${MODEL_PATH:?set MODEL_PATH to local model weights directory}"
SERVED_NAME="${SERVED_NAME:-qwen3-rsi}"
PORT="${PORT:-8766}"
VLLM_PY="${VLLM_PY:-python3}"
TRAIN_PY="${TRAIN_PY:-python3}"
STAGES="${STAGES:-r1 r2 r3 r4}"
SPLIT_GPU="${SPLIT_GPU:-0}"
SERVE_GPUS="${SERVE_GPUS:-0,1,2,3}"
TRAIN_GPUS="${TRAIN_GPUS:-4,5,6,7}"
VLLM_EXTRA="${VLLM_EXTRA:-}"
POD_NO_THINK="${POD_NO_THINK:-1}"
TEST_SPLIT="${TEST_SPLIT:-fresh70}"
CALIB_SPLIT="${CALIB_SPLIT:-train30}"
R2_MAX_GEN="${R2_MAX_GEN:-3}"
R2_EPOCHS="${R2_EPOCHS:-2}"
R2_LR="${R2_LR:-2e-4}"
R2_RECOVERY_W="${R2_RECOVERY_W:-2.0}"
QLORA_4BIT="${QLORA_4BIT:-0}"
R4_BACKEND="${R4_BACKEND:-lora}"
R5_ENV="${R5_ENV:-code_bundle}"
R5_BACKEND="${R5_BACKEND:-lora}"
R5_GROUP_SIZE="${R5_GROUP_SIZE:-8}"
R5_CLIP_LOW="${R5_CLIP_LOW:-0.20}"
R5_CLIP_HIGH="${R5_CLIP_HIGH:-0.28}"
R5_KL_BETA="${R5_KL_BETA:-0.04}"
R5_LR="${R5_LR:-1e-5}"
R5_TRAIN_EPOCHS="${R5_TRAIN_EPOCHS:-1}"
R5_MAX_TRAIN_TASKS="${R5_MAX_TRAIN_TASKS:-30}"
R5_MAX_EVAL_TASKS="${R5_MAX_EVAL_TASKS:-0}"
R5_EVAL_SPLIT="${R5_EVAL_SPLIT:-dev}"
R5_EVAL_SEEDS="${R5_EVAL_SEEDS:-100,101,102}"
R5_HARNESS_DIR="${R5_HARNESS_DIR:-}"
R5_PILOT_MDE="${R5_PILOT_MDE:-0.08}"

export LAB_LOCAL=1
export LAB_PROXY_URL="http://127.0.0.1:${PORT}"
export LAB_LOCAL_MODEL="$SERVED_NAME"
export LAB_RUNS_DIR="${LAB_RUNS_DIR:-$HOME/lab_runs}"
export LAB_BUDGET_USD=0
export POD_NO_THINK="$POD_NO_THINK"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
# Bind checkpoints to local model weight fingerprint & suite git revision (fail-closed resume identity)
if [ -z "${RSI_MODEL_REVISION:-}" ]; then
  RSI_MODEL_REVISION="$("$TRAIN_PY" -c "import hashlib, os, sys; p = sys.argv[1]; h = hashlib.sha256();
for fn in ('config.json', 'tokenizer_config.json', 'generation_config.json', 'model.safetensors.index.json'):
    fp = os.path.join(p, fn)
    if os.path.isfile(fp):
        h.update(fn.encode()); h.update(open(fp, 'rb').read())
for fn in sorted(os.listdir(p)):
    fp = os.path.join(p, fn)
    if os.path.isfile(fp):
        st = os.stat(fp)
        h.update(f'{fn}:{st.st_size}:{int(st.st_mtime)}'.encode())
print(h.hexdigest()[:16])" "$MODEL_PATH" 2>/dev/null || basename "$MODEL_PATH")"
fi
if [ -z "${RSI_SUITE_REVISION:-}" ]; then
  RSI_SUITE_REVISION="$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo unknown)"
fi
export RSI_MODEL_REVISION
export RSI_SUITE_REVISION

LOGS="$LAB_RUNS_DIR/rsi_pod/logs"
mkdir -p "$LOGS"
cd "$REPO"

# ---- preflight
case "$REPO" in "$LAB_RUNS_DIR"*) echo "LAB_RUNS_DIR must be outside the repo"; exit 1;; esac
[ -d "$MODEL_PATH" ] || { echo "MODEL_PATH must be an existing local directory (no HF downloads): $MODEL_PATH"; exit 1; }

has() { case " $STAGES " in *" $1 "*) return 0;; *) return 1;; esac; }

if has r1 || has r2 || has r3 || { has r5 && [ "$R5_BACKEND" = "lora" ]; }; then
  "$VLLM_PY" -c "import vllm" || { echo "vllm not importable with $VLLM_PY"; exit 1; }
fi
if has r2 || { has r4 && [ "$R4_BACKEND" = "lora" ]; } || { has r5 && [ "$R5_BACKEND" = "lora" ]; }; then
  "$TRAIN_PY" -c "import torch, transformers, peft" || { echo "torch/transformers/peft not importable with $TRAIN_PY"; exit 1; }
fi

if [ "$SPLIT_GPU" = "1" ]; then
  echo "[rsi-pod] SPLIT_GPU=1 enabled: SERVE_GPUS=${SERVE_GPUS} (vLLM live) | TRAIN_GPUS=${TRAIN_GPUS} (PyTorch/PEFT)"
else
  echo "[rsi-pod] SPLIT_GPU=0 fallback mode: vLLM stops before R2/R4 training to free 100% VRAM"
fi

# Strict 0%-FN preflight check before launching GPU server
echo "[rsi-pod] running strict 0.0%-FN preflight (Train-30 + TEST_SPLIT=${TEST_SPLIT})"
"$TRAIN_PY" -c "import sys; sys.path.insert(0, 'lab/gpu_rsi'); import sound_harness as SH; SH.run_strict_preflight(test_split='${TEST_SPLIT}')"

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

hot_load_lora() { # $1 = lora_name, $2 = adapter_dir
  local name="$1"
  local dir="$2"
  curl -sf -X POST "http://127.0.0.1:${PORT}/v1/unload_lora_adapter" \
    -H "Content-Type: application/json" \
    -d "{\"lora_name\":\"${name}\"}" > /dev/null 2>&1 || true
  curl -sf -X POST "http://127.0.0.1:${PORT}/v1/load_lora_adapter" \
    -H "Content-Type: application/json" \
    -d "{\"lora_name\":\"${name}\",\"lora_path\":\"${dir}\"}" > /dev/null 2>&1
}

start_vllm() { # $1 = tag, $2 = optional lora modules string ("gen1=/path gen2=/path")
  stop_vllm
  local tag="$1"
  local loras="${2:-}"
  local lora_args=""
  if [ -n "$loras" ]; then
    lora_args="--enable-lora --lora-modules $loras"
  elif [ "$SPLIT_GPU" = "1" ] || has r5; then
    lora_args="--enable-lora"
  fi

  if [ "$SPLIT_GPU" = "1" ]; then
    echo "[rsi-pod] starting vLLM ($tag) on GPUs [${SERVE_GPUS}] 127.0.0.1:${PORT} (runtime LoRA updating enabled)"
    # shellcheck disable=SC2086
    CUDA_VISIBLE_DEVICES="$SERVE_GPUS" VLLM_ALLOW_RUNTIME_LORA_UPDATING=True \
      "$VLLM_PY" -m vllm.entrypoints.openai.api_server \
      --model "$MODEL_PATH" --served-model-name "$SERVED_NAME" \
      --host 127.0.0.1 --port "$PORT" --seed 0 $lora_args $VLLM_EXTRA \
      > "$LOGS/vllm_${tag}.log" 2>&1 &
  else
    echo "[rsi-pod] starting vLLM ($tag) on 127.0.0.1:${PORT}"
    # shellcheck disable=SC2086
    VLLM_ALLOW_RUNTIME_LORA_UPDATING=True \
      "$VLLM_PY" -m vllm.entrypoints.openai.api_server \
      --model "$MODEL_PATH" --served-model-name "$SERVED_NAME" \
      --host 127.0.0.1 --port "$PORT" --seed 0 $lora_args $VLLM_EXTRA \
      > "$LOGS/vllm_${tag}.log" 2>&1 &
  fi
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

run_train_cmd() {
  if [ "$SPLIT_GPU" = "1" ]; then
    CUDA_VISIBLE_DEVICES="$TRAIN_GPUS" "$@"
  else
    "$@"
  fi
}

QLORA_FLAG=""
[ "$QLORA_4BIT" = "1" ] && QLORA_FLAG="--qlora-4bit"

# ---- Stage R1: Powered Sound-Verifier Scaling & Ablations (5 arms)
if has r1; then
  if [ -z "$VLLM_PID" ]; then start_vllm "r1_base"; fi
  echo "[rsi-pod] Stage R1: 5 compute-matched arms on TEST_SPLIT=${TEST_SPLIT}"
  "$TRAIN_PY" lab/gpu_rsi/run_r1_sound_exec.py \
    --runs-dir "$LAB_RUNS_DIR" --model "$SERVED_NAME" --port "$PORT" \
    --test-split "$TEST_SPLIT" --calib-split "$CALIB_SPLIT" \
    2>&1 | tee "$LOGS/r1.log"
fi

# ---- Stage R2: Gen 0 -> Gen 1 -> Gen 2 -> Gen 3 Self-HPO LoRA compounding
if has r2; then
  echo "[rsi-pod] Stage R2: Gen 0..${R2_MAX_GEN} Self-HPO LoRA compounding + Unsound Gen-1 control (TEST_SPLIT=${TEST_SPLIT})"
  if [ -z "$VLLM_PID" ]; then start_vllm "r2_gen0"; fi

  "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
    --phase eval --gen 0 --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" --port "$PORT" \
    --test-split "$TEST_SPLIT" --calib-split "$CALIB_SPLIT" \
    2>&1 | tee "$LOGS/r2_eval_gen0.log"
  "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
    --phase harvest --gen 0 --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" --port "$PORT" \
    2>&1 | tee "$LOGS/r2_harvest_gen0.log"

  LORA_MODULES=""
  for g in $(seq 1 "$R2_MAX_GEN"); do
    if [ "$SPLIT_GPU" = "1" ]; then
      echo "[rsi-pod] R2 training LoRA gen${g} on TRAIN_GPUS=[${TRAIN_GPUS}] (vLLM stays live on SERVE_GPUS=[${SERVE_GPUS}])"
    else
      stop_vllm
      echo "[rsi-pod] R2 training LoRA gen${g} (vLLM stopped, 100% VRAM free)"
    fi
    TRAIN_UNSOUND_FLAG=""
    [ "$g" = "1" ] && TRAIN_UNSOUND_FLAG="--train-unsound"
    # shellcheck disable=SC2086
    run_train_cmd "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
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

    if [ "$SPLIT_GPU" = "1" ] && [ -n "$VLLM_PID" ]; then
      HOT_OK=1
      if [ -d "$ADAPTER_DIR" ]; then
        hot_load_lora "gen${g}" "$ADAPTER_DIR" || HOT_OK=0
      fi
      if [ "$g" = "1" ] && [ -d "$UNSOUND_DIR" ]; then
        hot_load_lora "unsound_gen1" "$UNSOUND_DIR" || HOT_OK=0
      fi
      if [ "$HOT_OK" = "1" ]; then
        echo "[rsi-pod] hot-loaded gen${g} LoRA into live vLLM (zero restart)"
      else
        echo "[rsi-pod] runtime LoRA hot-load unavailable; restarting vLLM with --lora-modules"
        start_vllm "r2_gen${g}" "$LORA_MODULES"
      fi
    else
      start_vllm "r2_gen${g}" "$LORA_MODULES"
    fi

    "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
      --phase eval --gen "$g" --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" --port "$PORT" \
      --test-split "$TEST_SPLIT" \
      2>&1 | tee "$LOGS/r2_eval_gen${g}.log"

    if [ "$g" = "1" ] && [ -d "$UNSOUND_DIR" ]; then
      "$TRAIN_PY" lab/gpu_rsi/run_r2_self_hpo.py \
        --phase eval --gen 1 --unsound --runs-dir "$LAB_RUNS_DIR" --served-name "$SERVED_NAME" --port "$PORT" \
        --test-split "$TEST_SPLIT" \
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
    --test-split "$TEST_SPLIT" \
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

# ---- Stage R4: Within-task edit-grouped CV world model on AppWorld G2/G3 runs
if has r4; then
  if [ "$SPLIT_GPU" != "1" ]; then
    # Single-pool fallback: stop vLLM before R4 LoRA training so 100% GPU VRAM is free
    stop_vllm
  fi
  echo "[rsi-pod] Stage R4: Edit-grouped within-task CV world model (backend=${R4_BACKEND})"
  run_train_cmd "$TRAIN_PY" lab/gpu_rsi/run_r4_world_model.py \
    --runs-dir "$LAB_RUNS_DIR" --backend "$R4_BACKEND" --model-path "$MODEL_PATH" \
    2>&1 | tee "$LOGS/r4.log"
fi

# ---- Stage R5: T4 Multi-Turn Verifiable-Reward LoRA GRPO/DAPO vs Base 2x2 Matrix
if has r5; then
  if [ "$R5_BACKEND" = "lora" ]; then
    if [ "$SPLIT_GPU" != "1" ]; then
      echo "[rsi-pod] WARNING: Stage R5 live GRPO runs vLLM rollouts and PyTorch LoRA updates together; set SPLIT_GPU=1 on multi-GPU pods (g6e.48xlarge) to avoid VRAM contention."
    fi
    if [ -z "$VLLM_PID" ]; then start_vllm "r5_grpo"; fi
  fi
  echo "[rsi-pod] Stage R5: T4 Verifiable-Reward GRPO/DAPO (env=${R5_ENV}, backend=${R5_BACKEND}, G=${R5_GROUP_SIZE})"
  R5_HARNESS_ARGS=""
  [ -n "$R5_HARNESS_DIR" ] && R5_HARNESS_ARGS="--harness-dir $R5_HARNESS_DIR"
  # shellcheck disable=SC2086
  run_train_cmd "$TRAIN_PY" lab/sagemaker/train_appworld_grpo.py \
    --env "$R5_ENV" \
    --backend "$R5_BACKEND" \
    --model-path "$MODEL_PATH" \
    --served-name "$SERVED_NAME" \
    --port "$PORT" \
    --runs-dir "$LAB_RUNS_DIR" \
    --group-size "$R5_GROUP_SIZE" \
    --clip-low "$R5_CLIP_LOW" \
    --clip-high "$R5_CLIP_HIGH" \
    --kl-beta "$R5_KL_BETA" \
    --lr "$R5_LR" \
    --train-epochs "$R5_TRAIN_EPOCHS" \
    --max-train-tasks "$R5_MAX_TRAIN_TASKS" \
    --test-split "$TEST_SPLIT" \
    --max-eval-tasks "$R5_MAX_EVAL_TASKS" \
    --eval-split "$R5_EVAL_SPLIT" \
    --eval-seeds "$R5_EVAL_SEEDS" \
    --pilot-mde "$R5_PILOT_MDE" \
    $QLORA_FLAG $R5_HARNESS_ARGS \
    2>&1 | tee "$LOGS/r5.log"
fi

stop_vllm

echo "[rsi-pod] === SAFE PASTE-BACK SUMMARY (leak-scanned; no code/task/URL/path text) ==="
"$TRAIN_PY" lab/gpu_rsi/summarize_rsi.py \
  --runs-dir "$LAB_RUNS_DIR" \
  --out "$LAB_RUNS_DIR/rsi_pod/rsi_pod_summary.json"
