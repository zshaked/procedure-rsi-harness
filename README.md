# `phase1-harness-eval` (v2.1): Pre-Registered WorkBuddy-Bench Harness Audit

`phase1-harness-eval` v2 implements the tightened, peer-reviewed Phase 1 protocol (`PREREG_PHASE1.md`) comparing `Base`, `Base-Compute-Matched` (`Best-of-k` with anonymized selector), [`Harness²`](https://github.com/google-research/harness2) ([arXiv:2610.14224](https://arxiv.org/html/2610.14224v1)), and [`Meta-Harness`](https://github.com/stanford-iris-lab/meta-harness) ([arXiv:2603.28052](https://arxiv.org/html/2603.28052v1)) on [`WorkBuddy-Bench`](https://github.com/Tencent/workbuddy-bench) ([arXiv:2607.20911](https://arxiv.org/html/2607.20911v1)).

## v2.1 status

Base and Harness² runs are planned with verified Harness² flags. **Base-Compute-Matched and Meta-Harness have no runner yet** and fail closed; see `CHANGES_v2.1.md` for what is fixed and what is still open before the paid sweep.

## What Changed in v2

- **Published `Harness²` 50/50 Split (`40 Code + 25 Office` Test Tasks)**: Splits `Code` (`80 -> 40/40`) and `Office` (`50 -> 25/25`) by `metadata.role` / `metadata.category` (or imports `Harness²`'s exact test ID partition) and reports **`Code` and `Office` separately** so `Office` judge noise ($w_i \in [0.70, 0.95]$ rule + `gemini-3.5-flash` judge) never contaminates `Code` hidden unit tests.
- **Gate 1 (Setup Reproduction Gate)**: Verifies `Base` and `Harness²` (`k=1`) align with [`Harness²` Table 1](https://arxiv.org/html/2610.14224v1) (`73.4` Code, `74.0` Office on `Gemini 3.5 Flash` + `OpenCode`) before interpreting weaknesses.
- **Comparative Gate 2 + `Base`-vs-`Base` Noise Floor (MDE 10 pts Code / 15 pts Office in v2.1)**: Uses `2,000`-resample task-clustered paired bootstrap 95% CIs over the 3 seeds per arm, measuring excess regression strictly above `base`-vs-`base` seed discordance and requiring top-3 (not top-5) structural cluster concentration `>= 50%`.
- **Blinded, Double-Labeled Audit (`Cohen's kappa >= 0.60`)**: `phase1-eval export-blinded` strips `arm`, `regime`, `seed`, and `adopted_components` into `BLIND_XXXX` worksheets for two independent raters and seals `blind_key_SEALED.json`.
- **Four-Bucket USD Cap & Apple Silicon Docker Check**: Counts `offline_search`, `online_probe`, `runtime_exec`, and `judge_eval` tokens under a hard `$500` `BudgetCapExceededError` circuit breaker, and runs `phase1-eval check-docker` on `linux/amd64` containers before trusting Mac mini estimates.

## Quick Verification Commands

```bash
# 1. Run unit tests
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 2. Print cell-by-cell pre-run token & USD budget table
PYTHONPATH=src python3 -m phase1_harness_eval.cli estimate-cost

# 3. Check Apple Silicon / linux/amd64 Docker support on Mac mini
PYTHONPATH=src python3 -m phase1_harness_eval.cli check-docker

# 4. Run $0 offline pipeline smoke check (STRICTLY FOR SCRIPT VERIFICATION, NOT EVIDENCE)
PYTHONPATH=src python3 -m phase1_harness_eval.cli smoke-test --output runs/v2_smoke
```
