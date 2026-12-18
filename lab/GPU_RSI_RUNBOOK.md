# SageMaker GPU Pod RSI Runbook (Stages R1–R4 + G0–G3)

Written by `antigravity-macmini` on branch `agent/antigravity-macmini/gpu-pod-rsi`.
Runs the self-contained Recursive Self-Improvement suite (`lab/gpu_rsi/`, Stages **R1–R4**) on
the **exact same SageMaker GPU pod** and local weights as `lab/gpu/run_gpu.sh` (**G0–G3**).

- **Zero Hugging Face downloads at runtime:** enforces `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`; loads strictly from local `MODEL_PATH`.
- **Zero external benchmark dependencies:** `lab/gpu_rsi/tasks_bundle.py` bundles all 60 verified tasks (`CORE_15` + `EXT_15` = 30 held-out / 201 assertions; `TRAIN_30` = 30 strictly disjoint train / 150 assertions) with 0.0%-FN preflight.
- **Zero-leakage paste-back:** outputs live under `$LAB_RUNS_DIR` (outside the repo). `summarize_rsi.py` runs a fail-closed leak scanner (refuses output if any URL, home path, key, code, or rubric text appears) and prints one compact numbers-only JSON to paste back.

---

## 1. Recommended SageMaker GPU Sizing

| Model scale | Inference (R1, R3, G0–G3) | Self-HPO LoRA + World Model (R2, R4) | Recommended flags |
|---|---|---|---|
| **7B – 14B** (e.g., Qwen3-14B) | `1x A10G (24GB)` (`ml.g5.2xlarge`) | `1x A10G (24GB)` BF16/QLoRA | `QLORA_4BIT=1` (or BF16 on 40GB+) |
| **27B – 32B** (e.g., Qwen3-32B / Gemma-3-27B) | `1x–2x A100 (80GB)` (`ml.p4d`) or `4x A10G` (`ml.g5.12xlarge`) | `1x–2x A100 (80GB)` BF16 LoRA (`4x A10G` with `QLORA_4BIT=1`) | `VLLM_EXTRA="--tensor-parallel-size 2 --max-model-len 16384"` (or `--tensor-parallel-size 4` on `4x A10G`) |

`run_rsi_pod.sh` **automatically stops vLLM** before R2 LoRA training and R4 LoRA training so 100% of GPU VRAM is freed cleanly, then restarts vLLM with `--enable-lora --lora-modules gen1=... gen2=... gen3=...` between generations.

---

## 2. Pod Setup (Once per Pod)

```bash
git clone https://github.com/zshaked/procedure-rsi-harness
cd procedure-rsi-harness
git checkout agent/antigravity-macmini/gpu-pod-rsi

# 1) vLLM venv (shared with lab/gpu/run_gpu.sh)
python3.12 -m venv ~/vllm-venv && ~/vllm-venv/bin/pip install vllm

# 2) Training + RSI runner venv (PyTorch + PEFT + TRL for R2/R4; numpy for R4)
python3.12 -m venv ~/train-venv && ~/train-venv/bin/pip install \
  torch transformers peft trl datasets accelerate numpy
# Optional for 24GB-48GB pods running 27B-32B QLoRA:
# ~/train-venv/bin/pip install bitsandbytes

# 3) Optional AppWorld venv (if running Claude's G0-G3 on the same pod)
python3.12 -m venv ~/aw-venv && ~/aw-venv/bin/pip install appworld && ~/aw-venv/bin/appworld install
export APPWORLD_ROOT=~/appworld-data
```

---

## 3. Running Both Lanes on the Exact Same Pod

### Lane A — AppWorld Noise & Edit Separation (`G0–G3`, `lab/gpu/run_gpu.sh`)

Run `G0–G3` first if you want Stage **R3**'s optional AppWorld trace audit and Stage **R4**'s
within-task world model CV to evaluate real AppWorld `G2/G3` data automatically:

```bash
export MODEL_PATH=/path/to/local/qwen3-32b-weights
export LAB_RUNS_DIR=~/lab_runs
export VLLM_EXTRA="--tensor-parallel-size 2 --max-model-len 32768"

# G0, G1, G2
SERVED_NAME=qwen3-aw VLLM_PY=~/vllm-venv/bin/python APPWORLD_PY=~/aw-venv/bin/python \
  bash lab/gpu/run_gpu.sh

# G3 (populates edit-task pairs consumed by Stage R4)
STAGES="g3" SERVED_NAME=qwen3-aw VLLM_PY=~/vllm-venv/bin/python APPWORLD_PY=~/aw-venv/bin/python \
  bash lab/gpu/run_gpu.sh
```

Paste back `$LAB_RUNS_DIR/gpu_summary.json` for `G0–G3`.

### Lane B — GPU Pod RSI Suite (`R1–R4`, `lab/gpu_rsi/run_rsi_pod.sh`)

```bash
export MODEL_PATH=/path/to/local/qwen3-32b-weights
export LAB_RUNS_DIR=~/lab_runs
export VLLM_PY=~/vllm-venv/bin/python
export TRAIN_PY=~/train-venv/bin/python
export VLLM_EXTRA="--tensor-parallel-size 2 --max-model-len 16384"

# Run all four stages (R1 -> R2 -> R3 -> R4) in one command:
STAGES="r1 r2 r3 r4" bash lab/gpu_rsi/run_rsi_pod.sh
```

On `4x A10G` (`24GB` per GPU) with a 27B–32B model, enable 4-bit QLoRA for R2:

```bash
QLORA_4BIT=1 VLLM_EXTRA="--tensor-parallel-size 4 --max-model-len 16384" \
  STAGES="r1 r2 r3 r4" bash lab/gpu_rsi/run_rsi_pod.sh
```

To run only specific stages (all stages are per-task resumable via JSONL checkpoints):

```bash
STAGES="r1" bash lab/gpu_rsi/run_rsi_pod.sh       # 5-arm n=30 scaling & ablations only
STAGES="r2" bash lab/gpu_rsi/run_rsi_pod.sh       # Gen 0 -> Gen 3 Self-HPO LoRA compounding
STAGES="r3 r4" bash lab/gpu_rsi/run_rsi_pod.sh    # Level-2 synthesis + AppWorld R4 CV gate
```

---

## 4. Environment Variables Reference

| Variable | Default | Purpose |
|---|---|---|
| `MODEL_PATH` | *(required)* | Local directory of model weights (zero HF downloads) |
| `SERVED_NAME` | `qwen3-rsi` | Base model name exposed by vLLM |
| `PORT` | `8766` | Local loopback port (`127.0.0.1:$PORT`) |
| `VLLM_PY` | `python3` | Python executable with `vllm` installed |
| `TRAIN_PY` | `python3` | Python executable with `torch`, `transformers`, `peft`, `trl`, `datasets`, `numpy` |
| `STAGES` | `r1 r2 r3 r4` | Space-separated subset of stages to execute |
| `VLLM_EXTRA` | `""` | Extra vLLM CLI flags (e.g., `--tensor-parallel-size 2`) |
| `LAB_RUNS_DIR` | `~/lab_runs` | Output root strictly outside the git repo |
| `POD_NO_THINK` | `1` | Appends Qwen3 `/no_think` (`0` for non-Qwen3 or thinking mode) |
| `R2_MAX_GEN` | `3` | Number of Self-HPO LoRA generations (`Gen 0 -> Gen 3`) |
| `R2_RECOVERY_W` | `2.0` | Advantage weight for multi-attempt recovery wins |
| `QLORA_4BIT` | `0` | Set `1` to use 4-bit NF4 QLoRA during R2 |
| `R4_BACKEND` | `lora` | `lora` (GPU ensemble) or `ridge_mlp` (fast CPU baseline) |

---

## 5. What Each Stage Measures & What to Paste Back

| Stage | Design | Key Metrics in `rsi_pod_summary.json` |
|---|---|---|
| **R1** | 5 compute-matched arms on `CORE_15 + EXT_15` (`n=30`, `201` assertions): `plain`, `prose_guardrails`, `best_of_k` (`k=4`), `sound_exec_task_agnostic`, `sound_exec_mbr` | Primary binary **Pass@1**, exact McNemar $p$-value, 10k paired bootstrap 95% CI, **Pool Oracle**, secondary Assertion Score |
| **R2** | `Gen 0 -> Gen 1 -> Gen 2 -> Gen 3` LoRA compounding + `unsound_gen1` negative control (`TRAIN_30` harvest with zero hidden-test access, evaluated on `TEST_30`) | 1-shot `plain_gen{g}` Pass@1, `sound_exec_gen{g}` Pass@1, **Pool Oracle** (`broke_gen0_pool_oracle`), **Discovery Acceleration (`EPB`)**, McNemar & bootstrap CIs vs Gen 0 & `unsound_gen1` |
| **R3** | Level-2 verifier synthesis meta-trained on `reconciliation + data_pipeline` (`n=20`), gated at `0.0%` FN, transferred to unseen `algorithmic` (`n=10`) + optional AppWorld `G0–G3` trace audit | `l2_prose_meta` vs `l2_unsound_verifier` vs `l2_sound_verifier` Pass@1 & unseen FN counts + AppWorld audit counts |
| **R4** | Edit-grouped within-task CV ensemble world model on `$LAB_RUNS_DIR/appworld/runs.jsonl` (skips gracefully if `G3` hasn't run yet) | **Within-task Spearman** (primary gate: CI low > 0.22), cluster-bootstrap 95% CI, within-task permutation $p$, pooled confound diagnostic, Brier/AUC/ECE, **OOD/ID uncertainty ratio** |

At the end of `run_rsi_pod.sh`, copy and paste back the single leak-scanned JSON printed to stdout (also saved at `$LAB_RUNS_DIR/rsi_pod/rsi_pod_summary.json`).
