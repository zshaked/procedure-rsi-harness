# SageMaker GPU Pod RSI Runbook (Stages R1–R5 + `g6e.48xlarge` 8× L40S Split-GPU)

Maintained by `antigravity-macmini` (branch `agent/antigravity-macmini/t4-grpo-8gpu`).
Runs the self-contained Recursive Self-Improvement & Verifiable-RL suite (`lab/gpu_rsi/` + `lab/sagemaker/train_appworld_grpo.py`, Stages **R1–R5**) on the **exact same work GPU pod** and local weights as `lab/gpu/run_gpu.sh` (**G0–G3 + T3**).

- **Zero Hugging Face downloads at runtime:** enforces `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`; loads strictly from local `MODEL_PATH`.
- **Zero external benchmark dependencies for R1–R3 & R5 (`code_bundle`):** `lab/gpu_rsi/tasks_bundle.py` + `lab/gpu_rsi/tasks_powered_100.py` bundle all **100** held-out verified tasks (`CORE_15` + `EXT_15` + `POWERED_70` = `TEST_100`, **691** hidden assertions; `TRAIN_30` = 30 strictly disjoint train / 150 assertions) with 0.0%-FN preflight and `0` overlap against `TRAIN_30` and `frontier_curriculum.py`. Stage **R5** also supports `--env appworld` (Track **T4** in `lab/coord/PROGRAM.md`).
- **8× L40S Split-GPU (`SPLIT_GPU=1`)**: keeps vLLM live continuously on **GPUs 0–3** (`SERVE_GPUS="0,1,2,3"`, runtime LoRA hot-reload enabled) while PyTorch + PEFT trains R2/R4/R5 on **GPUs 4–7** (`TRAIN_GPUS="4,5,6,7"`), eliminating vLLM teardown/restart overhead and cutting pod wall time ~40%.
- **Zero-leakage paste-back:** outputs live under `$LAB_RUNS_DIR` (outside the repo). `summarize_rsi.py` runs a fail-closed leak scanner (refuses output if any URL, home path, key, code, or rubric text appears) and prints one compact numbers-only JSON (`rsi_pod_summary.json`) to paste back.

---

## 1. Recommended GPU Pod Sizing (`g6e.48xlarge` Primary + Single-Pool Fallback)

| Pod / Hardware | Layout | Serving (`R1, R3, G0–G3`, rollouts) | Training (`R2` Self-HPO, `R4` World Model, `R5` GRPO/DAPO) | Recommended flags |
|---|---|---|---|---|
| **`g6e.48xlarge` (8× L40S 48 GB = 384 GB VRAM)** | **Split-GPU (`SPLIT_GPU=1`)** | **GPUs 0–3** (`192 GB`): vLLM live with `--enable-lora` + runtime LoRA hot-reload | **GPUs 4–7** (`192 GB`): PyTorch + PEFT BF16 LoRA / GRPO (`device_map="auto"`) | `SPLIT_GPU=1 SERVE_GPUS="0,1,2,3" TRAIN_GPUS="4,5,6,7" VLLM_EXTRA="--tensor-parallel-size 4 --max-model-len 16384"` |
| **1×–2× A100 (80 GB)** | Fallback (`SPLIT_GPU=0`) | vLLM stops before R2/R4 training | BF16 LoRA | `SPLIT_GPU=0 VLLM_EXTRA="--tensor-parallel-size 2 --max-model-len 16384"` |
| **1×–4× A10G (24 GB)** | Fallback (`SPLIT_GPU=0`) | vLLM stops before R2/R4 training | 4-bit NF4 QLoRA | `SPLIT_GPU=0 QLORA_4BIT=1 VLLM_EXTRA="--tensor-parallel-size 4 --max-model-len 16384"` |

> **Why `SPLIT_GPU=1` on `g6e.48xlarge`:**
> - **R2 Self-HPO** no longer stops/restarts vLLM across Gen 1 → Gen 2 → Gen 3; adapters hot-load via `/v1/load_lora_adapter` into live GPUs 0–3.
> - **R5 T4 GRPO/DAPO** requires concurrent on-policy rollout serving (GPUs 0–3) and PyTorch/PEFT gradient updates (GPUs 4–7), with zero extra base-model VRAM for the KL reference policy (`model.disable_adapter()`).

---

## 2. Pod Setup (Once per Pod)

```bash
git clone https://github.com/zshaked/procedure-rsi-harness
cd procedure-rsi-harness
git checkout agent/antigravity-macmini/t4-grpo-8gpu

# 1) vLLM venv (shared with lab/gpu/run_gpu.sh)
python3.12 -m venv ~/vllm-venv && ~/vllm-venv/bin/pip install vllm

# 2) Training + RSI/GRPO runner venv (PyTorch + Transformers + PEFT + TRL)
python3.12 -m venv ~/train-venv && ~/train-venv/bin/pip install \
  torch transformers peft trl datasets accelerate numpy
# Optional for 24GB-48GB pods running 27B-32B QLoRA:
# ~/train-venv/bin/pip install bitsandbytes

# 3) Optional AppWorld venv (for G0-G3, T3, and R5 --env appworld)
python3.12 -m venv ~/aw-venv && ~/aw-venv/bin/pip install appworld && ~/aw-venv/bin/appworld install
export APPWORLD_ROOT=~/appworld-data
```

---

## 3. One-Command `g6e.48xlarge` (8× L40S) Launch Recipes

### Recipe A — Full Split-GPU RSI + GRPO Suite (`R1–R5` on `code_bundle`)

```bash
MODEL_PATH=/path/to/local/qwen3-14b-or-32b-weights \
LAB_RUNS_DIR=~/lab_runs \
VLLM_PY=~/vllm-venv/bin/python \
TRAIN_PY=~/train-venv/bin/python \
SPLIT_GPU=1 SERVE_GPUS="0,1,2,3" TRAIN_GPUS="4,5,6,7" \
VLLM_EXTRA="--tensor-parallel-size 4 --max-model-len 16384" \
STAGES="r1 r2 r3 r4 r5" \
  bash lab/gpu_rsi/run_rsi_pod.sh
```

### Recipe B — Track **T4** AppWorld Verifiable-Reward GRPO Pilot (`PROGRAM.md` T4)

Runs 1 epoch on **50 AppWorld `train` tasks** ($G=8$ rollouts/task, DAPO `clip_low=0.20, clip_high=0.28`, zero-variance group skipping, Schulman k3 KL anchor `kl_beta=0.04`), then scores the exact **2×2 matrix** (`base`, `base_harness`, `rl`, `rl_harness`) on `dev` × 3 seeds against the pilot MDE gate:

```bash
MODEL_PATH=/path/to/local/qwen3-14b-weights \
LAB_RUNS_DIR=~/lab_runs \
VLLM_PY=~/vllm-venv/bin/python \
TRAIN_PY=~/aw-venv/bin/python \
SPLIT_GPU=1 SERVE_GPUS="0,1,2,3" TRAIN_GPUS="4,5,6,7" \
VLLM_EXTRA="--tensor-parallel-size 4 --max-model-len 32768" \
STAGES="r5" \
R5_ENV="appworld" R5_BACKEND="lora" R5_GROUP_SIZE=8 \
R5_MAX_TRAIN_TASKS=50 R5_MAX_EVAL_TASKS=57 R5_EVAL_SPLIT="dev" R5_EVAL_SEEDS="100,101,102" \
R5_HARNESS_DIR=/path/to/best_t2a_harness \
R5_PILOT_MDE=0.08 \
  bash lab/gpu_rsi/run_rsi_pod.sh
```

> If the pilot passes `pilot_mde_gate.passed == true`, scale to full `test_normal` (`168` tasks) × 5 seeds (`R5_EVAL_SPLIT="test_normal" R5_MAX_EVAL_TASKS=168 R5_EVAL_SEEDS="100,101,102,103,104"`).

### Recipe C — Single-Pool Fallback (`SPLIT_GPU=0`, e.g., `4× A10G` or `1×–2× A100`)

```bash
MODEL_PATH=/path/to/local/qwen3-32b-weights \
LAB_RUNS_DIR=~/lab_runs \
VLLM_PY=~/vllm-venv/bin/python \
TRAIN_PY=~/train-venv/bin/python \
SPLIT_GPU=0 QLORA_4BIT=1 \
VLLM_EXTRA="--tensor-parallel-size 4 --max-model-len 16384" \
STAGES="r1 r2 r3 r4" \
  bash lab/gpu_rsi/run_rsi_pod.sh
```

### Running Alongside Lane A (`G0–G3` + `T3`, `lab/gpu/run_gpu.sh`)

Run `G0–G3` first (see `lab/coord/PROGRAM.md` run order) so `G2/G3` populate `$LAB_RUNS_DIR/appworld/runs.jsonl` for Stage **R3**'s optional AppWorld verifier audit and Stage **R4**'s within-task edit-grouped CV world model:

```bash
MODEL_PATH=/path/to/local/weights SERVED_NAME=qwen3-aw \
  VLLM_PY=~/vllm-venv/bin/python APPWORLD_PY=~/aw-venv/bin/python \
  VLLM_EXTRA="--tensor-parallel-size 2 --max-model-len 32768" \
  STAGES="g0 g1 g2" bash lab/gpu/run_gpu.sh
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
| `STAGES` | `r1 r2 r3 r4` | Space-separated subset of `r1 r2 r3 r4 r5` |
| `SPLIT_GPU` | `0` | `1` = `g6e.48xlarge` split serving (`SERVE_GPUS`) & training (`TRAIN_GPUS`); `0` = stop/start fallback |
| `SERVE_GPUS` | `0,1,2,3` | `CUDA_VISIBLE_DEVICES` for live vLLM server when `SPLIT_GPU=1` |
| `TRAIN_GPUS` | `4,5,6,7` | `CUDA_VISIBLE_DEVICES` for PyTorch/PEFT R2/R4/R5 training when `SPLIT_GPU=1` |
| `VLLM_EXTRA` | `""` | Extra vLLM CLI flags (e.g., `--tensor-parallel-size 4 --max-model-len 16384`) |
| `LAB_RUNS_DIR` | `~/lab_runs` | Output root strictly outside the git repo |
| `POD_NO_THINK` | `1` | Appends Qwen3 `/no_think` (`0` for non-Qwen3 or thinking mode) |
| `TEST_SPLIT` | `fresh70` | Held-out `code_bundle` split for R1/R2/R5: `fresh70` (default, 70 brand-new tasks / 490 assertions, strictly disjoint from familiar `test30`), `powered100` (100 / 691, reporting `test_30_subset` and `fresh_70_subset` separately), `test30` (30 / 201), or `core15` (15 / 96) |
| `CALIB_SPLIT` | `train30` | Strictly disjoint calibration split for pre-run base-repeat MDE (`train30` default, or `test30` / `core15` when evaluating `fresh70`; overlap with `TEST_SPLIT` fails closed) |
| `RSI_MODEL_REVISION` / `RSI_SUITE_REVISION` | *(auto)* | Fail-closed checkpoint identity bindings (auto-computed in `run_rsi_pod.sh` from `MODEL_PATH` fingerprint and `git HEAD`; prevents silent checkpoint reuse across weight/code changes) |
| `R2_MAX_GEN` | `3` | Number of Self-HPO LoRA generations (`Gen 0 -> Gen 3`) |
| `R2_RECOVERY_W` | `2.0` | Advantage weight for multi-attempt recovery wins |
| `QLORA_4BIT` | `0` | Set `1` to use 4-bit NF4 QLoRA during R2/R5 |
| `R4_BACKEND` | `lora` | `lora` (GPU ensemble) or `ridge_mlp` (fast CPU baseline) |
| `R5_ENV` | `code_bundle` | `code_bundle` (`TRAIN_30`/`TEST_30`) or `appworld` (`train`/`dev`/`test_normal`) |
| `R5_BACKEND` | `lora` | `lora` (real multi-GPU PyTorch/PEFT GRPO) or `dry_run` |
| `R5_GROUP_SIZE` | `8` | On-policy rollouts $G$ per train task |
| `R5_CLIP_LOW` / `R5_CLIP_HIGH` | `0.20` / `0.28` | DAPO asymmetric Clip-Higher bounds |
| `R5_KL_BETA` | `0.04` | Schulman k3 reference-policy KL anchor weight |
| `R5_MAX_TRAIN_TASKS` / `R5_EVAL_SPLIT` | `30` / `dev` | Train task cap (`50` for T4 AppWorld pilot) & AppWorld held-out eval split (`R5_MAX_EVAL_TASKS=0` auto-uses full `TEST_SPLIT` for `code_bundle`) |
| `R5_EVAL_SEEDS` | `100,101,102` | Paired seeds for the 2×2 evaluation matrix (`100,101,102,103,104` for main) |
| `R5_HARNESS_DIR` | `""` | Optional AppWorld harness directory (`guidance.md`) for `base_harness` & `rl_harness` |
| `R5_PILOT_MDE` | `0.08` | MDE gate threshold on `rl - base` `Pass@1` |

---

## 5. Statistical Power & Split Isolation (`TEST_SPLIT=fresh70` + Disjoint Calibration)

Binary `Pass@1` on `n=15` (`core15`) or `n=30` (`test30`) is statistically underpowered for moderate harness/weight gains (`+10–15 pp`), and `CORE_15 + EXT_15` (`test30`) are familiar tasks used during earlier Mac mini development. To avoid mixing familiar and unseen tasks—and to keep pre-run MDE calibration strictly out of the evaluation split—`run_rsi_pod.sh` defaults to `TEST_SPLIT=fresh70` (`POWERED_70`: **70 brand-new deterministic tasks / 490 hidden assertions**, `0.0%` FN, `0` overlap with `TRAIN_30`, `TEST_30`, and `frontier_curriculum.py`) and `CALIB_SPLIT=train30`:

| Split (`--test-split`) | Tasks ($n$) | Hidden Assertions | Exact McNemar ($b=0, p<0.05$) Min Lift | Paired MDE ($\sigma_{\text{run}}=0.15$) | Paired MDE ($\sigma_{\text{run}}=0.25$) | Paired MDE ($\sigma_{\text{run}}=0.35$) |
|---|---:|---:|---:|---:|---:|---:|
| `core15` *(familiar)* | 15 | 96 | +40.0 pp (`6/15`) | 16.50 pp | 27.50 pp | 38.51 pp |
| `test30` *(familiar)* | 30 | 201 | +20.0 pp (`6/30`) | 11.23 pp | 18.71 pp | 26.20 pp |
| **`fresh70`** *(default, brand-new)* | **70** | **490** | **+8.6 pp (`6/70`)** | **7.21 pp** (−56.3% vs `n=15`) | **12.01 pp** (−35.8% vs `n=30`) | **16.82 pp** (−35.8% vs `n=30`) |
| `powered100` (`test30` + `fresh70`) | 100 | 691 | +6.0 pp (`6/100`) | 6.00 pp (−63.6% vs `n=15`) | 10.00 pp (−46.6% vs `n=30`) | 14.01 pp (−46.5% vs `n=30`) |

> Paired 80%-power MDE at $\alpha=0.05$ two-sided, $s=1$ seed/task: $\text{MDE} = (t_{0.975,n-1} + t_{0.80,n-1})\sqrt{2\sigma_{\text{run}}^2 / (s \cdot n)}$.
> Both `run_r1_sound_exec.py` and `run_r2_self_hpo.py` run pre-run base-repeat calibration strictly on `--calib-split` (default `train30`; overlapping splits raise `ValueError`) and enforce fail-closed checkpoint identity (`resume_identity.py`), strict seed/model response verification (`VLLMClient` / `VLLMRolloutClient`), and hard abort on R5 LoRA reload failure.

---

## 6. What Each Stage Measures & What to Paste Back

| Stage | Design | Key Metrics in `rsi_pod_summary.json` |
|---|---|---|
| **R1** | 5 compute-matched arms on `TEST_SPLIT` (default `fresh70`: `n=70`, `490` assertions; `powered100` also reports `test_30_subset` & `fresh_70_subset` separately): `plain`, `prose_guardrails`, `best_of_k` (`k=4`), `sound_exec_task_agnostic`, `sound_exec_mbr` | Disjoint pre-run base-repeat MDE (`pre_run_mde`), primary binary **Pass@1**, exact McNemar $p$-value, 10k paired bootstrap 95% CI, **Pool Oracle**, secondary Assertion Score |
| **R2** | `Gen 0 -> Gen 1 -> Gen 2 -> Gen 3` LoRA compounding + `unsound_gen1` negative control (`TRAIN_30` harvest with zero hidden-test access, evaluated on `TEST_SPLIT`) | Pre-run base-repeat MDE (`pre_run_mde`), 1-shot `plain_gen{g}` Pass@1, `sound_exec_gen{g}` Pass@1, **Pool Oracle** (`broke_gen0_pool_oracle`), **Discovery Acceleration (`EPB`)**, McNemar & bootstrap CIs |
| **R3** | Level-2 verifier synthesis meta-trained on `reconciliation + data_pipeline` (`n=20`), gated at `0.0%` FN, transferred to unseen `algorithmic` (`n=10`) + optional AppWorld `G0–G3` trace audit | `l2_prose_meta` vs `l2_unsound_verifier` vs `l2_sound_verifier` Pass@1 & unseen FN counts + AppWorld audit counts |
| **R4** | Edit-grouped within-task CV ensemble world model on `$LAB_RUNS_DIR/appworld/runs.jsonl` (skips gracefully if `G3` hasn't run yet) | **Within-task Spearman** (primary gate: CI low > 0.22), cluster-bootstrap 95% CI, within-task permutation $p$, pooled confound diagnostic, Brier/AUC/ECE, **OOD/ID uncertainty ratio** |
| **R5 (T4)** | Multi-turn verifiable-reward LoRA **GRPO / DAPO** (`clip_low=0.20, clip_high=0.28`, zero-variance group skip, k3 KL anchor) + exact **2×2 Evaluation Matrix** (`base`, `base_harness`, `rl`, `rl_harness`) | Reward curve & zero-var skip rate; paired **`rl - base`** (primary), `harness_on_base`, `harness_on_rl`, and **2×2 interaction** `(rl_harness - rl) - (base_harness - base)` with 10k task-clustered bootstrap 95% CIs, exact McNemar $p$-values, and `pilot_mde_gate` |

At the end of `run_rsi_pod.sh`, copy and paste back the single leak-scanned JSON printed to stdout (also saved at `$LAB_RUNS_DIR/rsi_pod/rsi_pod_summary.json`).
