# `lab/sagemaker/` — Work Mac Phase 3 SageMaker Training & Synthesis Kit

Production training, scoring, and verifiable synthesis kit implementing **Priorities 2 & 3**
from `lab/WORK_MAC_HANDOFF.md`:

| Script | Role | Local CPU (`$0.00`) | SageMaker GPU (A10G / A100) |
|---|---|---|---|
| `schema.py` | Unified zero-leakage loader for `lab/runlog.py` (Parquet/JSONL), `lab/appworld/runs.jsonl`, and JobBench `rollouts.jsonl` | Always on | Always on |
| `train_world_model.py` | **Ensemble Trajectory World Model + LCB Multi-Edit Scorer** (beat HarnessWorld `63.6` on AppWorld) | `--backend ridge_mlp` / `--smoke-test` (`<2s`) | `--backend lora` (3-member LoRA ensemble) |
| `train_self_hpo.py` | **Self-HPO Weight Consolidation (`Gen k -> Gen k+1`)** experience distillation with strict soundness filter & Pool Oracle lineage tracking | `--backend dry_run` / `--smoke-test` (`<2s`) | `--backend lora` (TRL `SFTTrainer` + PEFT LoRA) |
| `level2_verifier_synth.py` | **Cross-Domain Level-2 Sound-Verifier Synthesizer** with AST safety sandbox & strict `0%`-FN gate | `--eval-bank` / `--smoke-test` (`<1s`) | Runs on CPU or GPU pre-rollout |
| `test_sagemaker_kit.py` | Offline zero-spend end-to-end verification suite | `python3 lab/sagemaker/test_sagemaker_kit.py` | Run in CI before launching SageMaker jobs |

---

## 1. Zero-Leakage Guardrails (Always Enforced)

1. **No raw trajectories or rubrics inside the git repo:** keep all inputs and checkpoints under
   `$LAB_RUNS_DIR` (`~/zshaked/lab_runs`), `$LAB_RESULTS` (gitignored), or SageMaker `/opt/ml/{input,model,output}`.
2. **Strict held-out exclusion:** always pass `--heldout-split lab/jb_lab_31_34.json` (or your AppWorld
   `dev`/`test_normal`/`test_challenge` split JSON). Held-out tasks are dropped in `schema.py` before
   feature extraction, validation splitting, or SFT dataset export.
3. **Never ingest or print rubric text:** `schema.py` strips raw `tests[].name` / `tests[].requirement`
   criteria strings, retaining only aggregate counts and numeric scores.
4. **Fail-closed canary & leak screening:** `train_world_model.py`, `train_self_hpo.py`, and
   `level2_verifier_synth.py` reuse `lab/canary_guard.py` and `lab/audit_leaks.py` rules to reject
   sycophancy boilerplate, `RUBRICS.json`, `hf.co/`, `judge.py`, and task-ID memorization.

---

## 2. Local CPU Verification (`$0.00` Spend)

```bash
# Run full offline test suite (<3s on CPU)
python3 lab/sagemaker/test_sagemaker_kit.py

# Individual CLI smoke tests
python3 lab/sagemaker/train_world_model.py --smoke-test
python3 lab/sagemaker/train_self_hpo.py --smoke-test
python3 lab/sagemaker/level2_verifier_synth.py --smoke-test
```

---

## 3. SageMaker GPU Setup (Single A10G `ml.g5.2xlarge` or A100 `ml.p4d.24xlarge`)

### Environment Installation

```bash
pip install --upgrade pip
pip install torch transformers peft trl datasets accelerate bitsandbytes pyarrow numpy
```

> **Sizing guide:**
> - **3B world model ensemble (`3 × LoRA`)**: single **A10G (24 GB VRAM)** (`ml.g5.2xlarge`) with `bf16`.
> - **7B–14B Self-HPO LoRA consolidation (`Gen k -> Gen k+1`)**: single **A10G (24 GB)** with gradient
>   checkpointing + `batch_size=2`, or single **A100 (40/80 GB)** for faster full-context (`max_seq_length=4096`) runs.

---

## 4. SageMaker Launch Commands

Assume synced logs outside the repo:
- Unified Parquet run log: `LAB_RUNLOG=/opt/ml/input/data/runlog` (exported from `~/zshaked/lab_runs/runlog`)
- AppWorld runs: `AW_RUNS=/opt/ml/input/data/appworld/runs.jsonl`
- JobBench rollouts: `JB_RUNS=/opt/ml/input/data/jobbench/rollouts.jsonl`

### Stage 1 — Train 3-Member LoRA Trajectory World Model + LCB Multi-Edit Scorer

```bash
python3 lab/sagemaker/train_world_model.py \
  --inputs /opt/ml/input/data/runlog /opt/ml/input/data/appworld/runs.jsonl \
  --heldout-split lab/jb_lab_31_34.json \
  --backend lora \
  --base-model Qwen/Qwen2.5-3B-Instruct \
  --n-members 3 \
  --beta 1.5 \
  --top-k 4 \
  --diversity-weight 0.15 \
  --candidates /opt/ml/input/data/candidates/multi_surface_proposals.json \
  --out-dir /opt/ml/model/world_model_v1
```

Outputs written to `/opt/ml/model/world_model_v1/`:
- `member_0/`, `member_1/`, `member_2/` (PEFT LoRA adapters + dual `pass_head` / `phase_head` weights)
- `ensemble_manifest.json`
- `world_model_report.json` (Brier, ROC-AUC, ECE, phase accuracy, OOD/ID uncertainty ratio, LCB + MMR ranking)

### Stage 2 — Level-2 Sound-Verifier Synthesis (`0%`-FN Anti-Meta-Overfitting Gate)

```bash
python3 lab/sagemaker/level2_verifier_synth.py \
  --eval-bank /opt/ml/input/data/cross_domain_bank.jsonl \
  --candidates-dir /opt/ml/input/data/proposed_verifiers \
  --out /opt/ml/output/data/level2_promoted_verifiers.json
```

Only AST-safe checkers with **strictly `0` false negatives** across every domain in `--eval-bank`
(AppWorld + Banking + JobBench) are promoted into the Level-1 MBR consensus loop, ranked by
macro cross-domain defect-catch rate.

### Stage 3 — Self-HPO Weight Consolidation (`Gen 0 -> Gen 1 -> Gen 2`)

```bash
# Gen 0 -> Gen 1
python3 lab/sagemaker/train_self_hpo.py \
  --inputs /opt/ml/input/data/appworld/runs.jsonl /opt/ml/input/data/runlog \
  --heldout-split lab/jb_lab_31_34.json \
  --backend lora \
  --base-model Qwen/Qwen2.5-7B-Instruct \
  --generation 1 \
  --parent-checkpoint gen0_base \
  --min-score 0.85 \
  --recovery-weight 2.0 \
  --epochs 2 \
  --lr 2e-4 \
  --out-dir /opt/ml/model/self_hpo_gen1

# After running the Level-1 sound harness on Gen 1 checkpoint to harvest new multi-attempt wins:
# Gen 1 -> Gen 2
python3 lab/sagemaker/train_self_hpo.py \
  --inputs /opt/ml/input/data/appworld/gen1_runs.jsonl \
  --heldout-split lab/jb_lab_31_34.json \
  --backend lora \
  --base-model /opt/ml/model/self_hpo_gen1/lora_adapter \
  --generation 2 \
  --parent-checkpoint /opt/ml/model/self_hpo_gen1/lora_adapter \
  --out-dir /opt/ml/model/self_hpo_gen2
```

Outputs written to `--out-dir`:
- `self_hpo_gen{k}.jsonl` (`messages` JSONL format compatible with TRL, HuggingFace `datasets`, and `mlx-lm`)
- `lora_adapter/` (PEFT adapter + tokenizer)
- `lineage.json` (`gen0 -> gen1 -> gen2` lineage + Pass@1 vs. Pool Oracle ceiling delta)
- `self_hpo_report.json` (soundness filter audit + zero-leakage post-check)
