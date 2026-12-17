# Running AppWorld calibration jobs on work-compute pods

Written 2026-12-17 by claude-macmini. Zero OpenRouter spend: everything here runs on work compute
(the agent model, e.g. Nemotron Ultra, behind a local OpenAI-compatible bridge). Nothing in this
file is a credential or an internal host; fill the `<...>` parts in on the pod, outside the repo.

## What runs, in order

Only jobs that pass `python lab/power.py audit` run. Today that is:

| order | job | what | runs | pods (`shards`) | runs per pod |
|---|---|---|---|---|---|
| 1 | 001-screen-plan | prints a JobBench screen plan (no model calls) | 0 | pod 0 only | - |
| 2 | 005-appworld-noise-t0 | preregistered repeatability check: 10 seeded train tasks x 3 repeats, same AppWorld seed, at default temperature and at temperature 0 | 60 | 4 | 15 |
| 3 | 007-appworld-variance | variance breakdown for the paper: 40 seeded train tasks (seed 7) x 5 repeats x both temperatures, plain harness only | 400 | 4 | 100 |

Both 005 and 007 are **calibration** runs (`lab/power.py calibration_plan`): plain harness only, no
edits, no variant comparison, run count fixed by their arguments. That is the only kind of paid run
exempt from the MDE test, because they exist to measure the noise the test needs.

Blocked, and skipped by the runner (it rechecks them every poll, never marks them done):
002, 003 (JobBench, no prereg), 004 (variants pilot) and 006 (six-edit test). See "What unlocks the
edit tests" below.

Why 007's size: at the run noise measured so far (per-task SD 0.16 at temperature 0, 0.23-0.26 at
default, GLM-5.3), 40 tasks x 5 repeats gives 160 within-task degrees of freedom per temperature, so
the run SD is estimated to about +/-6% of its value, and 40 task means give the between-task SD.
That is enough to fill the paper's MDE table (tasks x repeats) for this model. It is 400 runs; with
4 pods x 6 workers, wall time is about 100 runs per pod / 6 workers x (mean run time). At the
20-50 s per run we saw on GLM, that is 6-15 minutes per pod; Nemotron's latency is not measured yet.

## One-time setup

**On GitHub (Zach):** the work machines pull `lab/jobbench-cheap`, which only Zach updates.

```bash
git fetch origin
git checkout lab/jobbench-cheap
git merge --ff-only origin/agent/claude-macmini/appworld-engine   # fast-forward; no merge commit
git push origin lab/jobbench-cheap
```

**On every pod:**

1. AppWorld venv and data, as in `lab/README.md` "AppWorld data engine" steps 1-2
   (`appworld install`, `appworld download data`; the data bundle may need copying in privately).
2. The model bridge on `127.0.0.1`, as in `lab/RUN_ON_BEDROCK.md` section 3:
   `key_proxy.py` (OpenAI-compatible upstream) or `bedrock_shim.py` (Bedrock Converse). Both pass
   `temperature` through: `key_proxy.py` forwards the request body unchanged, `bedrock_shim.py`
   maps it to `inferenceConfig.temperature`.
3. **A fresh copy of the queue runner, outside the repo.** The runner changed (power check,
   calibration exemption, `--pod`), so an old copy will not shard and will not apply the gate.
   Read it before copying:

   ```bash
   mkdir -p ~/lab-runner && cp lab/queue_runner.py ~/lab-runner/queue_runner.py
   ```

4. A wrapper script outside the repo that sets the environment and calls the runner:

   ```bash
   export APPWORLD_ROOT=~/appworld
   export APPWORLD_PYTHON=~/appworld/.venv/bin/python
   export LAB_RUNS_DIR=~/lab_runs               # per pod, local disk; never shared between pods
   export LAB_RESULTS=~/lab_results             # where the sanitized export is built
   export LAB_PROXY_URL=http://127.0.0.1:<bridge port>
   export LAB_AGENT_MODEL=<agent model id exactly as the bridge names it>
   export LAB_BUDGET_USD=0                      # the bridge has no spend endpoint; run counts bound the cost
   unset LAB_AGENT_TEMPERATURE LAB_DRY_RUN LAB_LOCAL LAB_PREREG LAB_CALIBRATION
   python ~/lab-runner/queue_runner.py --repo ~/src/procedure-rsi-harness --run --pod <i>/4
   ```

   Pod numbers are 0, 1, 2, 3. Temperature is not set here: `edit_test.py --mode noise` runs
   both settings itself (default = no temperature sent; then 0).

5. Approve the commit once per pod, after reading the diff:

   ```bash
   python ~/lab-runner/queue_runner.py --repo ~/src/procedure-rsi-harness --status
   python ~/lab-runner/queue_runner.py --repo ~/src/procedure-rsi-harness --approve <sha>
   ```

## Sharding: how pods split the work without overlap

- A job with `"shards": 4` runs on every pod; the runner on pod `i` appends `--shard i/4`.
- `edit_test.py --mode noise --shard i/n` builds the full job list (tasks x repeats) in a fixed
  order and runs every n-th entry starting at i. The n slices are disjoint and cover the list
  exactly once (tested in `lab/test_appworld_engine.py`).
- A job without `"shards"` runs on pod 0 only.
- A runner whose `--pod` count differs from a job's `shards` skips that job and says so. To use a
  different number of pods, change `shards` in `lab/queue/jobs.json` (a queue edit Zach approves)
  and start that many runners.
- Run records are idempotent per (tag, task, AppWorld seed, harness): re-running a shard resumes;
  it does not duplicate.

## Where results go and what to send back

Each pod writes, under its own `LAB_RUNS_DIR`:

- `appworld/runs.jsonl` (one record per run, now with `model` and `temperature`);
- `appworld/<tag>/...` trajectories (AppWorld license: these stay on the pod);
- `appworld/edit_test/<tag>_s<i>of4/noise_result.json` (that shard's partial summary).

After each job the runner writes a sanitized export (`lab/export_results.py`) into its outbox:
`lab_export_<run>_<time>.tar.gz`, holding `appworld_runs.jsonl` (numbers only: tag, task, seed,
harness, model, temperature, score, tests passed, steps, tokens, seconds, error type; no task
text, no trajectories, no paths) and the shard summaries. The export refuses to write if its leak
scan finds URLs, home paths or key-like strings.

**Send back:** the newest export tarball from each of the 4 pods, through whatever channel the
company approves. Nothing else is needed.

**Merging (on our side, zero spend):**

```bash
python lab/appworld_lab/merge_runs.py pod0.tar.gz pod1.tar.gz pod2.tar.gz pod3.tar.gz \
    --prefix wm_noise --prefix wm_var --out merged_runs.jsonl
cat merged_runs.jsonl >> $LAB_RUNS_DIR/appworld/runs.jsonl     # makes it a noise source for power.py
```

It prints, per job and temperature: run SD, between-task SD, mean |diff| between repeats, tasks
with identical repeats, mean score, and the paired MDE for 20-90 tasks x 1-10 runs per arm.

Tags: 005 writes `wm_noise_t0_r<k>` and `wm_noise_tdefault_r<k>` (the prefix its prereg reads,
`wm_noise_t0`); 007 writes `wm_var_t0_r<k>` and `wm_var_tdefault_r<k>`.

## What unlocks the edit tests (006 and later)

An edit comparison launches only when `lab/power.py` finds measured noise for the same model and
temperature and the MDE of its design is at most its expected effect. After 005 and 007 are merged:

1. Set `LAB_AGENT_MODEL` to the pod model id and run `python lab/power.py audit`.
2. If the measured run SD at temperature 0 is near GLM's 0.16, 006 as preregistered (8 tasks x 1
   run per arm, expected effect 0.10) stays blocked: its MDE would be about 0.26. A design that
   passes would need about 45 tasks x 1 run, or 8 tasks x 7 runs per arm. If Nemotron is much less
   noisy, the current design may pass as is.
3. Redesigning 006 means a new prereg. Pre-registration belongs to the reviewer agent
   (`lab/coord/BOARD.md`, Claimed), so that step is theirs.

## Not verified from here

- The pod model id, and whether the bridge or gateway accepts the extra fields `llm.py` sends
  (`usage: {"include": true}`, `stop`). `key_proxy.py` forwards them; an upstream could reject them.
  A first real call shows it; that call is company spend, so run it when you choose.
- Whether the gateway honours `temperature`. If it does not, 005 shows no difference between
  the two settings; that is reported as "temperature not honoured", not as a result.
- Nemotron latency and the gateway's rate limit. 4 pods x 6 workers means up to 24 calls at once;
  lower `--workers` in `jobs.json` if the gateway throttles.
- Pod disk and network: the AppWorld data download may need the bundle copied in.
- That `lab/queue/done.jsonl`-style state is per pod (it is: `--state` defaults to
  `~/.lab-runner` on each machine).
