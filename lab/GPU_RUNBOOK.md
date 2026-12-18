# GPU pod runbook (work compute)

Written 2026-12-17 by claude-chat for Zach. Branch: `agent/claude-chat/gpu-pods`
(built on `agent/claude-macmini/appworld-engine` at 18b677b, so it has `lab/power.py` and
`edit_test.py`).

## Quick start: one command

After the setup below (AppWorld venv + vLLM venv + model weights on the pod):

```bash
git pull && git checkout agent/claude-chat/gpu-pods
MODEL_PATH=/path/to/weights VLLM_PY=~/vllm-venv/bin/python APPWORLD_PY=~/aw-venv/bin/python \
  bash lab/gpu/run_gpu.sh
```

That runs G0, G1 (one-sequence and batched serving) and G2 in order, starting and stopping vLLM
itself, and ends by printing a summary JSON (counts, SDs, MDE table, pass/kill flags; no task
text or outputs). Paste that JSON back into the chat. For the edit test afterwards:
`STAGES="g3" MODEL_PATH=... bash lab/gpu/run_gpu.sh`. Multi-GPU or long-context flags go in
`VLLM_EXTRA`, e.g. `VLLM_EXTRA="--tensor-parallel-size 2"`.

Rough size: G0 3 runs, G1 120 runs, G2 300 runs. AppWorld runs took 20-40 s each on a hosted
model; G2 runs ten seeds in parallel against one batched server.

## Why GPU pods

The OpenRouter account is out of credits, and every paid job on the Mac mini is blocked by the
power gate anyway: at our measured noise, the designs we can afford there cannot detect a 10-point
effect. A self-hosted open-weight model removes both problems. Calls cost nothing, so we can run
the seed counts the gate asks for, and with batch size 1 and a fixed seed the model may be
deterministic, which a hosted provider is not (BOARD, 2026-12-17: GLM-5.3 at temperature 0
diverges at about step 4 with identical prompts).

The code already supports this: `LAB_LOCAL=1` sends every call to an OpenAI-compatible server on
localhost, uses `LAB_LOCAL_MODEL`, and is exempt from the spend guard and the power gate (zero
spend). No code changes are needed for G0-G2.

## Constraints

- Hugging Face model downloads are blocked at work. Get weights from the firm's approved model
  registry or bucket; note the exact model name and revision in BOARD.
- AppWorld data and trajectories must not be published. Keep `LAB_RUNS_DIR` outside the repo and
  never commit anything under it. Only the small JSON summaries listed below come back.
- Files cannot be copied out of the work environment. Bring results back by pasting the summary JSON into the chat, or by
  committing only the summary JSON on your own branch if pushing from work is allowed.
- Do not edit `lab/queue/jobs.json` (AGENTS.md). These runs are started by hand on the pod.

## Setup (once per pod)

```bash
git clone https://github.com/zshaked/procedure-rsi-harness
cd procedure-rsi-harness && git checkout agent/claude-chat/gpu-pods

# AppWorld in its own venv (agent.py runs on AppWorld's venv; data lives in APPWORLD_ROOT)
python3.12 -m venv ~/aw-venv && . ~/aw-venv/bin/activate
pip install appworld && appworld install
export APPWORLD_ROOT=~/appworld-data && appworld download data --root "$APPWORLD_ROOT"
# If the data download is blocked, check whether the firm mirrors it before going further.

# Model server (separate venv), on the same pod so the URL is localhost
python3.12 -m venv ~/vllm-venv && . ~/vllm-venv/bin/activate && pip install vllm
```

Model choice: a Qwen3-family model if the registry has one. `llm.py` appends `/no_think` to the
system prompt in local mode, which is Qwen3 syntax; for another family, check that it is
harmless. HarnessWorld's main backbone is a ~27B Qwen3 model, so using the same family makes the
L2 replication cleaner.

## Environment for every run

```bash
. ~/aw-venv/bin/activate
export LAB_LOCAL=1
export LAB_PROXY_URL=http://127.0.0.1:8766
export LAB_LOCAL_MODEL=qwen3-aw          # must match --served-model-name below
export LAB_RUNS_DIR=~/lab_runs           # outside the repo
export LAB_BUDGET_USD=0
```

## Experiments, in order

Each step has one primary readout, decided before running. Log each in `lab/coord/BOARD.md`
(what ran, result, noise/CI, $0, commit).

### G0: smoke test (minutes)

```bash
# terminal 1: deterministic serving for G0-G1
vllm serve /path/to/model --served-model-name qwen3-aw --port 8766 \
  --max-num-seqs 1 --seed 0
# terminal 2
LAB_DRY_RUN=1 python lab/appworld_lab/agent.py --tasks 50e1ac9_1 --tag gpu_dry
python lab/appworld_lab/agent.py --split dev --first 3 --tag gpu_smoke
```

Pass: 3 graded runs in `$LAB_RUNS_DIR/appworld/runs.jsonl` with no errors.

### G1: is a self-hosted model deterministic? (lane L1; about 60 runs)

```bash
python lab/appworld_lab/edit_test.py --mode noise --noise-tasks 10 --repeats 3 \
  --tag gpu_noise_b1 --workers 1
```

Then restart vLLM without `--max-num-seqs 1` (normal batching) and rerun with
`--tag gpu_noise_batched --workers 8`.

- Readout: `mean_abs_diff_between_repeats` at temperature 0 and at default, from
  `$LAB_RUNS_DIR/appworld/edit_test/<tag>/noise_result.json`.
- PASS (same rule as job 005): temperature-0 value < 0.08 AND at most a third of the
  default-temperature value. If batch-1 passes and batched does not, batching is the cause of
  temperature-0 drift, which is itself a reportable finding.
- Bring back: both `noise_result.json` files.

### G2: variance decomposition at scale (lane L1; 300 runs)

Default temperature, plain agent, 30 train tasks x 10 seeds. This gives the MDE table for this
model with real precision (the GLM-5.3 numbers rest on 24 tasks and 79 runs).

`agent.py` takes one `--seed` per call and runs tasks one at a time, so launch the ten seeds
as parallel processes (vLLM batches them; this step is about variance, not determinism):

```bash
for s in $(seq 100 109); do
  python lab/appworld_lab/agent.py --split train --first 30 --seed $s --tag gpu_var30x10_s$s \
    > ~/lab_runs/gpu_var_s$s.log 2>&1 &
done; wait
```

- Readout: per-run SD within task, task SD, share of tasks that flip success across seeds, and
  the paired MDE for 30/60 tasks at 1/3/5/10 seeds (`python lab/power.py` or
  `paper/NOISE_PAPER.md` method).
- Kill rule for the paper's premise (paper/NOISE_PAPER.md): MDE at 30 tasks x 3 seeds <= 0.05.
- Bring back: a summary JSON with those numbers and the run count. Not the runs.

### G3: do edits separate, at a power that can see it? (lane L3 prerequisite)

The power audit says the six-edit test needs about 7 repeats per task per arm on 8 tasks to
detect 0.10 at GLM-5.3's noise. `edit_test.py --mode edits` now takes `--edit-repeats R`
(default 1, the original design): each edit and the plain repeat run R times per kept task, each
task's delta is the edit mean minus the plain mean, and `result.json` gives a paired 95% CI per
edit. If G1 shows the self-hosted model is deterministic at batch 1, repeats at temperature 0 add
nothing; use G2's default-temperature noise and the gate's seed count instead.

```bash
python lab/appworld_lab/edit_test.py --mode edits --edit-repeats 7 --tag gpu_edit6 --workers 8
```

Signal/kill rules: as in the six-edit preregistration in BOARD.

### G4: HarnessWorld replication (lane L2), preparation only

First check whether HarnessWorld (arXiv 2612.15249) released code. Their protocol per the paper:
2 rollouts per task, acceptance on held-out, one evolution run, +1.7 TGC over exhaustive
evaluation. Our replication repeats their headline comparison with the seed count G2's MDE table
requires. Nothing to run until G2 is in.

### G5: world-model training (lane L3), after G2/G3

`lab/sagemaker/train_world_model.py` exists. Train only once G3 gives edit-outcome pairs whose
differences exceed noise; the gate to pass is within-task signal, not pooled Spearman (BOARD,
2026-12-16: pooled Spearman is confounded by task difficulty).

### T3 step 1: verifier transfer (PROGRAM.md)

After G2 (its train-split runs give the checklist), run `STAGES="t3" MODEL_PATH=... bash
lab/gpu/run_gpu.sh`. It runs the plain agent on the dev split (2 seeds), then scores those runs
with three verifiers (self-report, zero-shot judge, judge + train-derived checklist) and prints
`t3_report.json`: AUROC and accept-a-failure / reject-a-success rates per verifier. Numbers only;
paste it back with the G0-G2 summary.

## Preregistration

The reviewer agent owns `lab/prereg/`. G1 and G2 are calibration and measurement (no arm
comparison), so they need only the BOARD entry. G3 onward needs the reviewer's prereg before the
run.

## What to send back after each step

| Step | Bring back |
|---|---|
| G0 | "pass" or the error |
| G1 | both `noise_result.json` |
| G2 | summary JSON (SDs, flip share, MDE table, run count, model name and revision) |
| G3 | per-edit mean paired delta vs plain, plain-repeat noise, n |
