# lab/ — cheap validation on JobBench: plain agent vs the RSI harness

The question this answers first, before any full-cost run: on a public agent benchmark, does
the verifier-gated loop in `DESIGN.md` beat a plain agent with the same model, tasks and grader?
If it does, Harness² and Meta-Harness come back as rivals for the paper. Plan of record:
the "RSI harness vs Harness²" comparison plan; this directory is its cheap first step.

## Frozen setup (OpenRouter route — active pilot)

| Piece | Choice |
|---|---|
| Benchmark | JobBench main (65 tasks), Hugging Face revision recorded by setup in `dataset/main/.harness2-download.json` |
| Split | `jb_lab_31_34.json`: 31 train / 34 test (`make_split.py`). Pilot test subset: `jb_subset12.json` (`random.Random(42).sample(sorted(test), 12)`, first 3 = floor check) |
| Agent & improver | GLM-5.3 on OpenRouter (`z-ai/glm-5.3`) via Harness²'s OpenCode runner (`LAB_SUBSTRATE=oc`, `LAB_IMPROVER=opencode`) |
| Grader | JobBench's unchanged `judge.py` pointed at DeepSeek V4.1 Flash (`deepseek/deepseek-v4.1-flash`) via the local proxy |
| Proxy & hosts | `or_proxy.py` on `127.0.0.1:8766`: holds the OpenRouter key (clients get a dummy key), restricts to allowed models, pins `fp8`/`bf16` providers sorted by price, enforces `LAB_BUDGET_USD`, and logs every call to `$LAB_RESULTS/or_calls.jsonl` (`GET /lab/spend` for live spend) |
| Isolation | Deny rules for rubric hosts, OpenCode `external_directory: deny`, then `audit_leaks.py` over every trajectory and improver session |

```bash
export OPENROUTER_API_KEY=...              # or OPENROUTER_KEY_FILE; never commit or log it
export LAB_RESULTS=$PWD/lab/results_openrouter
export LAB_BUDGET_USD=20
nohup python3 lab/or_proxy.py --port 8766 > lab/results_openrouter/proxy.log 2>&1 &
source lab/or_env.sh                       # points all components at the proxy; unsets raw keys
```

## Earlier setup (Claude Code route — reference only)

Keep scores from the two routes separate; they use different models and judges.

| Piece | Choice |
|---|---|
| Executor | Claude Code, headless (`claude -p`), Claude Haiku 5.5, 3,600 s wall cap per rollout |
| Agent shell | Harness²'s JobBench runner with a Claude Code substrate added (`patches/harness2-claude-code.patch`): same prompt, staging, retries and output contract as its OpenCode runner |
| Harness files | Harness²'s c1–c7 tree (system prompt, guardrails, memory, tool guidance, skills, subagents, scripts), rendered to `CLAUDE.md` and `.claude/` |
| Grader | JobBench's own `judge.py`, unchanged, pointed at Claude Sonnet 5.5 through `cc_judge_shim.py` (an OpenAI-compatible endpoint backed by `claude -p`) |
| Improver | Claude Sonnet 5.5 (curator for the RSI arm; proposer for Meta-Harness) |
| Isolation | `--setting-sources project`, `--strict-mcp-config`, auto-memory off, deny rules for the hosts that publish rubrics, then `audit_leaks.py` over every trajectory |

The Claude route grader is the same model family as the executor (known self-preference bias);
`analyze.py` reports paired differences, which cancel a constant bias, and a second-judge
check from a different family is planned before any claim leaves the lab.

## Arms

| Script | Arm | Information it uses |
|---|---|---|
| `run_base.py` | Plain agent: the unedited shell harness | none |
| `arm_rsi.py` | RSI harness, first level (`DESIGN.md` §6–7) | train tasks' rubrics, through the verifier |
| `arm_meta_harness.py` | Meta-Harness port (not part of the first validation) | train tasks' scores only |

## AppWorld data engine (work Mac)

AppWorld gets its own venv; nothing from it (data, trajectories, run outputs) goes into this repo:
its license allows public redistribution only in encrypted form.

```bash
# 1. install (the package comes from PyPI, so a company PyPI mirror works)
mkdir -p ~/appworld && cd ~/appworld
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python appworld numpy scikit-learn scipy pyarrow pandas
export APPWORLD_ROOT=~/appworld
.venv/bin/appworld install          # unpacks the bundled apps and tests; no download

# 2. data: NOT from Hugging Face. `appworld download data` fetches one encrypted bundle
#    (data-0.1.0.bundle, about 34 MB) from AppWorld's public S3 bucket
#    (s3.us-west-2.amazonaws.com/appworld.dev). If that host is blocked, copy the bundle
#    privately from a machine that can reach it; never commit it.
.venv/bin/appworld download data    # -> $APPWORLD_ROOT/data (datasets/train.txt has 90 tasks)

# 3. runner wrapper (outside the repo) adds:
export APPWORLD_ROOT=~/appworld
export APPWORLD_PYTHON=~/appworld/.venv/bin/python   # variants.py re-executes itself with it
export LAB_RUNS_DIR=~/lab_runs                       # outputs; default ~/lab_runs
export LAB_PROXY_URL=http://127.0.0.1:<port>          # your OpenAI-compatible gateway bridge
export LAB_AGENT_MODEL=<model id>                    # e.g. the agent model you chose
export LAB_BUDGET_USD=<cap>                          # optional; stops new calls past it

# 4. check, then queue
$APPWORLD_PYTHON lab/variants.py --tasks 3 --learn-tasks 3 --variants 3 --seeds 1 \
    --anchor-variants 1 --anchor-seeds 2 --base-seeds 1 --workers 2 --tag smoke --dry-run
```

`sentence-transformers` is optional: without it (or without the MiniLM model, which comes from
Hugging Face) the embedding arms fall back to TF-IDF + SVD. `llm.py` budget-guards against
`$LAB_PROXY_URL/lab/spend`; if your bridge has no such endpoint, set `LAB_BUDGET_USD=0` and rely on
`--budget-usd`, which sums the gateway's per-call `usage.cost` (only if your gateway reports it).

## Files

| File | What it does |
|---|---|
| `setup.sh` | Clones Harness² at the pinned commit, applies the patch, installs, downloads JobBench |
| `common.py` | Shared rollout, judging, logging (`$LAB_RESULTS/rollouts.jsonl`), tree validation, improver sessions |
| `or_proxy.py` | Local OpenAI-compatible proxy to OpenRouter: holds key, pins `fp8`/`bf16`, enforces `LAB_BUDGET_USD`, logs `or_calls.jsonl` |
| `or_env.sh` | Environment setup pointing OpenCode, judge, and improver at `or_proxy.py` and unsetting raw API keys |
| `bin/timeout` | Minimal GNU-style `timeout` wrapper for macOS used by Harness²'s OpenCode runner |
| `jb_subset12.json` | Fixed 12-task pilot test subset (first 3 = floor check) |
| `cc_judge_shim.py` | Local OpenAI-compatible `/v1/chat/completions` that runs each judge call through Claude Code (earlier route) |
| `audit_leaks.py` | Fail-closed scanner flagging rubric/dataset access (masks strictly verified benign `.venv` runtime echoes) |
| `analyze.py` | Per-task paired differences with bootstrap 95% CIs (`--rsi-dir`, optional `--rejudge-judge` averaging) → `$LAB_RESULTS/summary.json` |
| `canary_guard.py` | Pre-rollout Judge-Hacking Canary Guard blocking sycophancy/compliance boilerplate, verbosity padding, and leakage on `c1–c7` trees |
| `adaptive_plan.py` | Noise-aware EB-Neyman + DAPO + optimal $(r_i, j_i)$ evaluation planner integrating `rejudge.jsonl` and `rollouts.jsonl` |
| `pruner.py` | Online Conformal Best-of-$N$ trajectory pruner over structural OpenCode JSONL telemetry (`--replay` supported) |
| `diffusion_proposer.py` | Discrete-diffusion multi-surface edit planner over `c1–c7` surfaces with affinity coupling and `canary_guard` screening |
| `deliverable_auditor.py` | Zero-LLM pure-stdlib pre-submission auditor for Harness² `scripts/` (`.xlsx`/`.docx`/`.csv`/`.md`/`.py`/`.json` defects + canary check) |
| `thrashing_breaker.py` | Live OpenCode thrashing circuit-breaker detecting bash stagnation, latent stall, and token-burn divergence (`--replay` supported) |
| `selective_rejudge.py` | Conformal selective criterion-level rejudging planner partitioning stable Tier-A vs. ambiguous Tier-B criteria (~4× cheaper than uniform `j=12`) |
| `RUN_ON_BEDROCK.md`, `WORK_MAC_HANDOFF.md` | Runbook for company endpoints (Bedrock, OpenAI-compatible, SageMaker) and Zach's Work Mac reference handoff (queued Step 5e + Phase 3 SageMaker priorities) |
| `screen.py` | Viability screen: 18 candidate harnesses (trace-fed, score-fed, expert, executable `exec_audit` / `exec_anti_thrash`, controls), passive `canary_guard` metadata, frozen predictions, paired gains, heterogeneity, kill criteria → `screen/report.md` |
| `candidates/pilot_e1_1.md`, `candidates/exec_*.md` | The rule the OpenRouter pilot accepted (`pilot_e1_1`) plus executable-auditor (`exec_audit`, `exec_anti_thrash`) screen candidates |
| `appworld_lab/agent.py`, `appworld_lab/llm.py` | Plain code-acting AppWorld agent (optional `guidance.md` harness); one model client with dry-run mode and a budget guard; outputs to `$LAB_RUNS_DIR`, never the repo (AppWorld data may only be redistributed encrypted) |
| `appworld_lab/optimize.py` | A0 baselines on AppWorld: `ace` (playbook with delta updates), `gepa` (Pareto-sampled reflective rewrites), `eval`; each with `--dry-run` and `--budget-usd` |
| `variants.py` | Data engine: harness variants from the improver under three information conditions (scores / summaries / failed-task trajectories), graded on AppWorld train tasks x seeds with a plain baseline; one run-log row per graded run |
| `appworld_lab/aw.py` | Shared helpers for AppWorld work: parallel resumable graded runs, the three evidence views, the improver call, local embeddings |
| `runlog.py`, `runlog_jobbench.py` | Shared append-only Parquet run log outside the repo (one row per graded run); JobBench backfill |
| `embed_analysis.py` | Local CPU embeddings (MiniLM) of edits, summaries, failures and trajectories; A10 cluster test and embedding predictors of score change |
| `queue/jobs.json`, `queue_runner.py` | Job queue for the work machine: allowlisted commands as data; copy the runner outside the repo |
| `rejudge.py`, `noise.py`, `paired.py` | Re-judging, noise decomposition and paired comparisons (Phase 1) |
| `make_canary.py`, `key_proxy.py`, `bedrock_shim.py`, `endpoints_env.sh`, `export_results.py` | Judge-hacking canary, endpoint plumbing, sanitized export |
| `sagemaker/` (`train_world_model.py`, `train_self_hpo.py`, `level2_verifier_synth.py`, `schema.py`, `test_sagemaker_kit.py`, `README.md`) | Phase 3 SageMaker kit: ensemble trajectory world model + LCB multi-edit scorer (`--backend lora` / `ridge_mlp`), Self-HPO `Gen k -> Gen k+1` soundness-filtered LoRA distillation, and cross-domain `0%`-FN Level-2 verifier synthesizer |

`results/` and `results_openrouter/` are generated and not committed: they hold model outputs and judge verdicts that quote benchmark rubrics.
