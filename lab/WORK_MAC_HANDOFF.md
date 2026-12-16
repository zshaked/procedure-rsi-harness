# Work Mac Reference Handoff (`lab/jobbench-cheap`)

> **Security boundary:** This document is a **human-readable reference for Zach** — not an agent prompt.
> Per `lab/RUN_ON_BEDROCK.md` §5f, the Work Mac's automated runner (`~/lab-runner/queue_runner.py`,
> kept outside the repo) executes **only** allowlisted data jobs in `lab/queue/jobs.json` after Zach
> inspects the git diff and approves the commit SHA. Any non-queue work (such as AppWorld,
> ScienceWorld, or SageMaker training jobs) is initiated by Zach directly in chat.

---

## 1. Current Queued Jobs (`lab/queue/jobs.json`)

| Job ID | Command | Purpose | Notes |
|---|---|---|---|
| `001-screen-plan` | `screen plan --base-tags rep_a,rep_b,rep_c` | Print exact run/call counts (`0` model calls) | Verifies reuse of Phase 1 baselines (`baseline: 0`) |
| `002-smoke-3` | `run_base --tag smoke3 --tasks-file lab/jb_subset12.json --first 3 --workers 3` | 3-task sanity check | Skip or mark done if Phase 1 `rep_a` already verified the bridge |
| `003-screen-viability` | `screen all --base-tags rep_a,rep_b,rep_c --tasks-file lab/jb_subset12.json --screen-runs 2 --judge-reps 1 --confirm-top 3 --confirm-runs 2 --workers 4` | **JobBench Step 5e viability screen** across all 18 candidates | Reuses all 36 overnight Phase 1 runs (`jb_subset12` is 100% a subset of `jb_noise20`); uses `--judge-reps 1` (2 total judgements/run) because Phase 1 showed `run_sd = 10.58 >> judge_sd = 4.33` |

### What Is New in `screen.py` (18 Candidates Total)
Alongside the existing 6 trace-fed, 4 score-fed, 2 expert, and 4 control/pilot candidates, `screen.py`
now tests two **zero-LLM sound executable-auditor harnesses** (`condition="executable"`):
1. **`exec_audit`** — bundles `scripts/deliverable_auditor.py` (pure Python stdlib, 0% false positives on clean deliverables) + coupled `guardrails.md` & `tool_descriptions/tool_guidance.md`.
2. **`exec_anti_thrash`** — adds bounded anti-thrashing discipline (stop repetitive failing shell loops and ship a verified deliverable) on top of `exec_audit`.

Every candidate also logs passive `canary_guard.py` risk metadata (`canary_passed`, `canary_risk_score`)
without blocking control arms.

---

## 2. Work Mac Approval & Run Commands (for Zach's Terminal)

```bash
cd ~/Projects/procedure-rsi-harness
git fetch origin && git checkout lab/jobbench-cheap && git pull --ff-only
git log --stat 792266d..HEAD -- lab
python3 ~/lab-runner/queue_runner.py --repo ~/Projects/procedure-rsi-harness --approve <HEAD_SHA>
~/lab-runner/run_queue.sh
```

**Before running `003-screen-viability`:** confirm that `rep_a`, `rep_b`, and `rep_c` from the Phase 1
`jb_noise20` run are present in the `$LAB_RESULTS/rollouts.jsonl` used by `run_queue.sh`, so `screen.py`
reuses them (`baseline: 0`) instead of re-running 36 baseline rollouts.

---

## 3. Why Previous Work Mac Threads Plateaued (and What to Run Next)

### Diagnosis from Local 9-Arm Real-LLM Scaling + Work Mac Readouts
Local 9-arm real-LLM tests (`gemma3:4b` & `qwen3:14b`, 15 multi-constraint Python tasks, 96 hidden assertions,
`$0.00` local Ollama) directly explain three Work Mac negative results:

1. **Why generic "Code execution" lost on tau2 (`-1.9`) & AppWorld (`55.1` vs. `58.6`):**
   - *Unsound* executable self-tests (`metadiff_exec_4b`, high false-negative rate on valid solutions)
     collapsed `gemma3:4b` to `6.7%` `Pass@1` / `43.5%` assertion score.
   - Replacing them with **100%-sound deterministic checks (`0%` FN) + Clean-Slate Anti-Anchoring +
     Minimum-Bayes-Risk (MBR) Execution Consensus** jumped to **`59.5%` (`+16.0 pp` CI `[+5.0, +27.6]`)**
     on 4B and **`60.0%` `Pass@1` / `79.2%` assertion score (`+25.3 pp` CI `[+3.2, +50.7]` vs. plain 14B;
     `+6.3 pp` CI `[+0.3, +13.7]` vs. prose guardrails 14B)** on `qwen3:14b`—while static prose
     guardrails stayed **strictly flat (`40.0% -> 40.0%`)** on `Pass@1`.
   - **Action on Work Mac:** JobBench Step 5e (`003-screen-viability`) tests whether sound executable
     auditing (`exec_audit`, `exec_anti_thrash`) beats prose-only proposals on Nemotron Ultra.
2. **Why naive "RSI-on-RSI" (Harness² improver-of-the-improver) regressed (`+1.7` -> `-2.4` unseen; `+7.1` tax / `-7.0` AppWorld):**
   - Optimizing unconstrained free-text meta-prompts over only 2–3 training domains suffers severe
     **meta-overfitting** (memorizing domain-specific prose rules) with no deterministic soundness gate.
   - Furthermore, on frozen weights, a strong Level-1 sound harness already captures **90%–100% of the
     Pool Oracle generator ceiling** (`3/3` on 4B, `9/10` on 14B), leaving almost no headroom for
     prose-only Level-2 tweaks without either expanding verification soundness or updating model weights.
3. **Why "showing the improver full traces" (`+13` Banking / `+5–10` AppWorld) is necessary but not sufficient for a top-tier paper:**
   - Better failure context is strong baseline engineering, not a standalone breakthrough, and still trails
     HarnessWorld on AppWorld (`58.6` vs. `63.6`).

---

## 4. Prioritized Next Experiments for Zach to Approve on the Work Mac

Run in this priority order (highest scientific upside first):

### Priority 1 — JobBench Step 5e Viability Screen (Queued in `jobs.json`)
- **Command:** `003-screen-viability` (`~516` agent runs, `~540` extra judge passes, reuses `rep_a,rep_b,rep_c`).
- **Decision rule:** Check `screen/report.md`.
  - If `exec_audit` / `exec_anti_thrash` or trace-fed edits beat baseline beyond noise **and** hold up
    on the confirm pass → we have a real JobBench dial and proceed to Phase 2 on full `jb_all65` / 34-task split.
  - If **no dial detected** on JobBench → stop spending JobBench calls and pivot 100% of Work Mac compute
    to Priorities 2 & 3 below.

### Priority 2 — SageMaker Trained LM Trajectory World Model + LCB Multi-Edit Search (Beats HarnessWorld)
- **Why:** The single untried lever capable of beating HarnessWorld (`63.6` on AppWorld vs. current `58.6`).
- **Key upgrade over HarnessWorld:**
  1. Fine-tune an open-weight 3B–8B LM (LoRA on SageMaker GPU) on logged AppWorld + JobBench trajectory
     prefixes to predict **multi-step trajectory outcomes + epistemic uncertainty** (3-checkpoint ensemble or
     LoRA ensemble) rather than a single scalar reward.
  2. Pair it with **Lower Confidence Bound (LCB) multi-edit search** (`score_lcb = mean - beta * std`,
     proposing coupled multi-surface edits) instead of single-edit greedy screening.
  3. **Gate:** Must clear HarnessWorld's `63.6` on AppWorld with paired 95% CI excluding zero, using the
     same evaluation budget.

### Priority 3 — True Compounding RSI: Verifiable Level-2 RSI + Self-HPO Weight Consolidation (SageMaker)
Instead of mutating Level-2 improver prose (which overfits), test the two mechanisms that actually
compound across iterations:
1. **Level-2 Sound-Verifier Synthesis (Anti-Meta-Overfitting Gate):** Let the Level-2 improver propose
   candidate *executable invariant checkers* (Python assertions / schema / tool-contract validators),
   and **reject any checker that triggers even a single false negative** on a cross-domain bank of
   known-passing trajectories (Banking + AppWorld + ScienceWorld + RuleArena). Only 100%-sound checkers
   enter the Level-1 MBR consensus loop.
2. **H-Step → P-Step Self-HPO Weight Consolidation (Breaking the Frozen-Weight Ceiling):** Collect
   verified multi-attempt wins produced by the Level-1 sound harness on AppWorld / ScienceWorld,
   and run **On-Policy Experience Distillation / GRPO (LoRA)** on SageMaker so Episode-1 base weights
   internalize the harness's multi-attempt discoveries—then re-run the Level-1 sound harness on the
   newly distilled checkpoint to test **true multi-generation compounding** (whether the Pool Oracle
   ceiling itself moves upward from Gen 0 → Gen 1 → Gen 2).

---

## 5. Ready-to-Run Phase 3 SageMaker Kit (`lab/sagemaker/`)

Priorities 2 & 3 above are now implemented and offline-verified (`$0.00` CPU) under `lab/sagemaker/` (see `lab/sagemaker/README.md` for full A10G/A100 launch commands):

| Script | Purpose | Local CPU Smoke Test (`$0.00`) |
|---|---|---|
| `lab/sagemaker/train_world_model.py` | Ensemble trajectory world model (`--backend lora` 3-member LoRA on GPU; `--backend ridge_mlp` on CPU) + LCB (`mean - beta * std`) multi-edit scorer & calibration diagnostics | `python3 lab/sagemaker/train_world_model.py --smoke-test` |
| `lab/sagemaker/train_self_hpo.py` | Self-HPO `Gen k -> Gen k+1` experience distillation (`messages` JSONL + TRL/PEFT LoRA + strict soundness/canary/leak filter + Pool Oracle `lineage.json`) | `python3 lab/sagemaker/train_self_hpo.py --smoke-test` |
| `lab/sagemaker/level2_verifier_synth.py` | Cross-domain Level-2 sound-verifier synthesizer with fail-closed AST safety sandbox & strict `0%`-FN cross-domain gate | `python3 lab/sagemaker/level2_verifier_synth.py --smoke-test` |
| `lab/sagemaker/test_sagemaker_kit.py` | End-to-end offline verification suite across `runlog.py`, `appworld/runs.jsonl`, and `rollouts.jsonl` schemas | `python3 lab/sagemaker/test_sagemaker_kit.py` |
