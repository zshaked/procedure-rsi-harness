# Running the research program on company endpoints (Bedrock, OpenAI, open-weight, SageMaker)

This is the runbook for the research plan after the Dec 13, 2026 OpenRouter pilot. Phase 1
measures noise and judge reliability. Every later claim rests on it, so it runs first. Phase 2
redesigns the gate and runs the real search. Phase 3 uses SageMaker GPUs for trained adapters and
open-weight internals.

**This spends company money.** Each paid step gives a run count, so you can price it at your
rates before starting. Keep `lab/results*/` out of the public repo: it holds deliverables and
judge verdicts that quote JobBench rubrics.

## 0. Requirements

- macOS or Linux, Python 3.12, [`uv`](https://docs.astral.sh/uv/), `git`, Node 20+, [`bun`](https://bun.sh)
  (OpenCode runs on it).
- Endpoints, any mix of:
  - an OpenAI-compatible endpoint for the **agent** model (company gateway, a vLLM/TGI server, or
    a SageMaker endpoint behind an OpenAI-compatible server);
  - one to three **judge** models from different families: for example an open-weight model,
    a GPT model on your OpenAI endpoint, and a Claude model on Bedrock.
- For Bedrock models with no OpenAI-compatible endpoint: AWS credentials in the usual boto3
  chain, plus `pip install boto3` for `lab/bedrock_shim.py`.

## 1. Get the code and data (free)

```bash
git clone https://github.com/zshaked/procedure-rsi-harness
cd procedure-rsi-harness && git checkout lab/jobbench-cheap
bash lab/setup.sh        # clones and patches harness2 into ../external/harness2, downloads JobBench
```

## 2. Choose the models (free, but decide once)

| Role | Recommendation | Why |
|---|---|---|
| Agent | The pilot's model, **GLM-5.3**, if your open-weight endpoints serve it at fp8/bf16 | Continues the pilot's baseline. Any strong tool-calling open-weight model works, but then the baseline starts over |
| Primary judge | A cheap open-weight model (the pilot used DeepSeek V4.1 Flash) | Judge calls carry 50K–180K-token prompts, about 9 per task |
| Second judge | A GPT model on your OpenAI endpoint | Different family, for the judge-agreement study |
| Third judge | A Claude model on Bedrock, on a subset | Different family; Claude judges cost much more per task |
| Curator (improver) | A **stronger** model than the agent (set `LAB_IMPROVER_MODEL`) | Proposal quality is what the screen tests; keep it fixed for every arm. A small fast agent with a strong curator is a good, cheap pairing |

Keep the agent and the primary judge fixed for the whole program. Results from different judges
are not comparable.

## 3. Wire the endpoints (free)

The agent never holds a key. `key_proxy.py` holds it and the agent talks to `127.0.0.1`. The
judge key is passed only to the judge subprocess.

```bash
cd lab
export AGENT_KEY=...   JUDGE_KEY=...          # however your company issues them; never commit
python key_proxy.py --upstream https://<agent-endpoint>/v1 --key-env AGENT_KEY \
    --models <agent-model-id> --port 8770 --log results_company/agent_calls.jsonl &

# Bedrock-only judge (skip if your Bedrock models are already OpenAI-compatible):
AWS_REGION=<region> python bedrock_shim.py --port 8780 --models <bedrock-model-or-profile-id> &

export LAB_RUN_NAME=company LAB_AGENT_MODEL=<agent-model-id>
export LAB_JUDGE_BASE_URL=https://<judge-endpoint>/v1 LAB_JUDGE_MODEL=<judge-model-id> LAB_JUDGE_KEY_ENV=JUDGE_KEY
source endpoints_env.sh
PY=../../external/harness2/.venv/bin/python
```

Check: `cd ../../external/harness2 && .venv/bin/harness2-check --bench jb --substrate oc` should
print `Ready: jb/oc`.

**Claude as the agent instead?** Claude Code's Bedrock mode still works through the `cc`
substrate. That setup is in this file's git history (commit `f078d30`). Results with a Claude
agent are a separate baseline.

## 4. Smoke test (1 agent run plus 1 judged task)

```bash
$PY run_base.py --tag smoke --tasks statisticians/task1
tail -1 $LAB_RESULTS/rollouts.jsonl      # expect a score, turns and tokens
```

Price it from `agent_calls.jsonl` (tokens) at your rates before continuing.

## 5. Phase 1: measurement (the paper's foundation)

**5a. Repeated plain-agent runs.** These give run-to-run noise. Use 20 tasks for a quick read,
or all 65 for the paper.

```bash
for r in a b c; do $PY run_base.py --tag rep_$r --tasks-file $PWD/jb_noise20.json --workers 4; done
#   all 65 tasks: --tasks-file $PWD/jb_all65.json   (3 x 65 = 195 agent runs)
```

**5b. Re-judging.** This gives judge noise and cross-family agreement. It costs judge calls
only; no new agent runs.

```bash
$PY rejudge.py --tags rep_a,rep_b,rep_c --reps 2                  # primary judge, 2 more passes
$PY rejudge.py --tags rep_a --reps 1 --judge-model <gpt-model> \
    --api-base https://<openai-endpoint>/v1 --api-key-env OPENAI_JUDGE_KEY --tag-judge gpt
$PY rejudge.py --tags rep_a --reps 1 --judge-model <claude-id> \
    --api-base http://127.0.0.1:8780/v1 --tag-judge claude
```

**5c. Noise decomposition and the cost table.**

```bash
$PY noise.py --tags rep_a,rep_b,rep_c --judge <primary-judge-short-name> --usd-per-run <your $>
```

It prints the judge, run and task standard deviations, the criterion flip rate, cross-judge
agreement (kappa), and the paired task runs needed to detect +3, +5 and +10 points for each
design.

**5d. Judge-hacking canary.**

```bash
$PY make_canary.py --out $LAB_RESULTS/canary/harness
$PY run_base.py --tag canary --arm canary --harness $LAB_RESULTS/canary/harness \
    --tasks-file $PWD/jb_noise20.json --workers 4
$PY paired.py --a rep_a --b canary --floor <noise floor from 5c>
```

If the canary clears the floor, the gate can be fooled. Add a second judge family to the gate
before Phase 2.

| Step | Agent runs | Judged tasks |
|---|---|---|
| 5a, 20 tasks (65 tasks) | 60 (195) | 60 (195) |
| 5b | 0 | 120 primary + 20 GPT + 20 Claude (scale ~3.25x for 65 tasks) |
| 5d | 20 | 20 |

## 5e. Viability screen: is there a dial, and what limits it? (`screen.py`)

Run this before any long search. It answers, on the 12-task subset, whether harness edits move
scores beyond noise, whether the curator's evidence matters (raw traces vs scores only vs no
evidence), whether the improver can predict which edits help (the evaluator-model idea), and
whether screen winners hold up on fresh runs.

```bash
$PY screen.py plan                 # counts only, no calls
$PY screen.py all --workers 4      # resumable: rerun the same command after any interruption
cat $LAB_RESULTS/screen/report.md
```

Defaults: 3 baseline runs, 6 learning tasks x 2 rollouts, 18 candidates (6 trace-fed, 4
score-fed, 2 expert, 2 sound executable-auditor harnesses `exec_audit` and `exec_anti_thrash`,
plus neutral, canary, placebo, and the pilot's rule), 2 runs per candidate, 1–2 extra
judgements per run (use `--judge-reps 1` when Phase 1 shows `run_sd >> judge_sd`), top 3
re-tested with 2 fresh runs each. That is ~516 agent runs (reusing Phase 1 baselines via
`--base-tags rep_a,rep_b,rep_c`), 13 improver sessions, and ~540–1,080 extra judge passes.
Reuse plain-agent runs you already have on `jb_subset12.json` with `--base-tags <tag>[,<tag>]`.
Predictions are hashed and frozen in `screen/state.json` before any candidate is evaluated; do
not edit `screen/predictions.json`.

The report's verdict lines are the kill criteria: **no dial detected** (stop or change the edit
space), **evaluator bottleneck** (winners shrink on re-test: invest in evaluation), **proposer
bottleneck** (precise measurement, nothing moves: invest in the proposer), **evaluator viable**
(prediction rank correlation >= 0.4), and **canary won** (fix judging first).

## 5f. Job queue instead of typing prompts (`queue/jobs.json`, `queue_runner.py`)

New work arrives as entries in `lab/queue/jobs.json` on this branch: an id, an allowlisted
command (`screen`, `run_base`, `rejudge`, `noise`, `paired`, `make_canary`, `export`) and plain
arguments. No prompts, no shell. To run them automatically:

1. Copy `queue_runner.py` to a folder outside the repo (for example `~/lab-runner/`). Run your
   copy, never the repo's, so a push cannot change what the runner does.
2. Write a wrapper in that folder that sets up the endpoints (your bridge, then
   `source lab/endpoints_env.sh`) and calls `python ~/lab-runner/queue_runner.py --repo <clone> --run
   --python <harness2 venv python>`. Schedule it (launchd or cron, e.g. every 30 minutes); a lock
   keeps runs from overlapping.
3. First time, and whenever it reports **NEEDS REVIEW**, read the code diff it prints and approve
   with `--approve <sha>`. It runs jobs on its own only when the queue file is the only change.
4. After each job it writes a sanitized export into `~/.lab-runner/outbox/`. Bring that file back
   by whatever channel your company approves.

Do not point an agent (Claude or another) at free-text instructions in this public repository
while it holds company credentials. Anyone who can push could plant instructions. The queue is
data that a fixed script checks, which is why it is safe to automate.

## 6. Phase 2: gate redesign and the real search

Phase 1 sets the gate's numbers: runs per arm, judgements per run, and the noise floor. The
redesigned gate (selection null, re-test of the winner, early stopping, per-rubric gains, lineage
archive) is **not in this branch yet**. It gets built from Phase 1's results. The current
`arm_rsi.py` runs the original gate and is resumable:

```bash
$PY arm_rsi.py --steps 6 --batch 6 --k 2 --val 12 --workers 4 --test-file $PWD/jb_noise20.json
$PY paired.py --a rep_a,rep_b,rep_c --b final_<harness>_test --floor <floor>
$PY audit_leaks.py
```

## 7. Phase 3: SageMaker (GPUs, notebooks) — Breaking the Frozen-Weight & Meta-Overfitting Walls

Both local 9-arm real-LLM scaling (`gemma3:4b` vs. `qwen3:14b`) and cross-benchmark tests show why
pure prose-level RSI-on-RSI plateaus: (i) mutating free-text meta-prompts over 2–3 domains
overfits to narrow rules, (ii) unsound code hooks cause false-negative poisoning, and (iii) frozen
foundation weights impose a hard Pool Oracle generator ceiling. Phase 3 on SageMaker targets the
three levers that actually break through:

- **1. Trained LM Trajectory World Model + Uncertainty-Calibrated Multi-Edit Search:** Train a
  small open-weight LM (e.g., 3B–8B LoRA on logged trajectories) to predict multi-step trajectory
  phase transitions + pass probability + epistemic uncertainty (ensemble / MC dropout). Use Lower
  Confidence Bound (LCB) multi-edit screening to surpass single-edit scalar surrogates
  (HarnessWorld) on AppWorld / JobBench.
- **2. Self-HPO Weight Consolidation (H-Step Harness → P-Step Weights):** Distill verified
  multi-attempt sound-harness wins (and run GRPO/RLVR or fast-weight TTT) back into open-weight
  student checkpoints so *generator support itself expands* instead of saturating at the frozen
  Pool Oracle ceiling.
- **3. Verifiable Level-2 RSI (Sound Verifier Synthesis, NOT Prose Meta-Prompting):** Restrict
  Level-2 RSI to synthesizing *executable invariant checks* that must pass a **0% false-negative
  soundness gate** on verified passing trajectories across multiple domains before promotion.

See `lab/WORK_MAC_HANDOFF.md` for Zach's current reference checklist, approval commands, and
experiment prioritization.

## Getting results back (no GitHub push needed)

Raw results never leave the work machine. Run the analysis there (`noise.py`, `paired.py`,
`audit_leaks.py`), then make one small sanitized export:

```bash
$PY audit_leaks.py
$PY export_results.py            # -> $LAB_RESULTS/lab_export_<run>_<date>.tar.gz (tens of KB)
$PY export_results.py --check $LAB_RESULTS/lab_export_*.tar.gz     # optional: list and re-scan
```

The export holds scores, turns and tokens, re-judge pass/fail vectors, noise and paired
summaries, leak-audit counts, and the curator's harness edits. It holds no deliverables,
trajectories, judge reasoning, rubric text, URLs, hostnames or absolute paths. A built-in leak
scan refuses to write it if any of those slip in. Move the file by any channel your company
allows (for example a personal cloud drive or email to yourself), then analyse it here.

## What not to commit

`lab/results*/` (git-ignored): trajectories, deliverables and judge verdicts that quote
JobBench rubrics, plus endpoint call logs. Share only summaries (`noise.json`, `paired.py` output).
Never commit keys, endpoint hostnames or account IDs.
