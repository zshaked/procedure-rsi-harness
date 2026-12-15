# Handoff: where the project stands and what to do next (2026-12-07)

> **2026-12-14: `DIRECTION.md` supersedes this file where they conflict.** Directions and their tests are tracked in `STREAM_REGISTRY.md`. The GPU / open-weights phase is now in scope.

For any agent or person picking this work up. It replaces the "For a coding agent" note in `README.md`.

## 1. The project in five lines

- **Goal:** an effective harness for agentic operations workflows, and a way of improving it that holds up
  against published harness optimizers. The method work is aimed at a paper.
- **So far:** seven trials (v3 to v9) on a synthetic pilot (env2), plus a check of SOP-Bench. Nothing has run on a
  real agent benchmark.
- **Main finding:** proposing edits is easy; deciding whether an edit helped is where things fail. Plain data
  (operator answers, a deeper archive) beat every piece of machinery built on the same data.
- **Plan:** `RESEARCH_STREAMS.md` lists 40 streams and an order. The first step costs nothing.
- **Constraint:** small budgets. A comparison on 65 tasks cannot see effects under about 10 points.

## 2. Read in this order

1. `DIRECTION.md` and `STREAM_REGISTRY.md`.
2. This file.
3. `RESEARCH_STREAMS.md`, sections 1 and 6 (the short version and the order).
4. `RETRO.md` (one entry per trial: bet, bar, result, why, decision).
5. The pre-registration of the task you take (`pilot/PREREG_X1_draft.md` for the flagship; `pilot/PREREG_v10.md` is free and can run alongside).

`STATUS.md` and `README.md` describe the project as of 2026-11-20 and are still accurate about what was withdrawn
and parked. They do not cover v5 to v9, the benchmark kit or the streams.

## 3. Where things are

| Path | What it is | State |
|---|---|---|
| `RESEARCH_STREAMS.md` | The 40 streams, literature notes, order | Written 2026-12-05. Only entries marked ✓ were checked |
| `RETRO.md` | Retro of every trial | Current |
| `pilot/` | env2 pilot: generator, graders, build scripts, `PREREG_v*.md`, `RESULTS_v*.md` | v3 to v9 run; v10 pre-registered, not run |
| `pilot/results/` | Saved outputs of every run (`arms_v3` … `arms_v9`), summaries, logs | Complete as of today (v9 outputs were added) |
| `pilot/rebuild.py` | Recreates every run sandbox from the saved outputs, no model calls | Tested in a clean clone |
| `pilot/paths.py` | `PILOT_RUNS`: where sandboxes live, outside the repository | New |
| `automationbench_kit/` | Compile-once vs best-of-k vs loop on AutomationBench, plus the skill-ablation experiment | Built, tested offline with fake exports only, never run on the benchmark |
| `sopbench/` | SOP-Bench check (too easy: 30/30, 30/30, 22/30) | Done |
| `aop_rsi/` | Measurement scaffold for real cases | Only run on env2 |
| branch `phase1-harness-eval` | Compute-matched audit of Harness² on WorkBuddy-Bench (another agent's package, reviewed and fixed) | Base and Harness² wired; Best-of-4, Meta-Harness and the results parser are missing. See `CHANGES_v2.1.md` there |

## 4. Check your environment first (no cost, about six minutes)

```bash
git clone https://github.com/zshaked/procedure-rsi-harness.git
cd procedure-rsi-harness && git checkout docs/descent
python3 -m pip install -r pilot/requirements.txt    # numpy and scikit-learn
cd pilot
export PILOT_RUNS=~/pilot_runs                      # any folder outside the repository
python3 rebuild.py --check
python3 route_tail.py --cases && git status --short
```

- `rebuild.py --check` regenerates `data2/` (it is ignored by git, and identical on regeneration), rebuilds the
  82 sandboxes of v6 to v9, replays the six v8 loops, grades everything again and compares with the committed
  results. It must end with `done: everything checked reproduces the committed results`.
- `route_tail.py --cases` must leave `results/route_tail.json` unchanged. It also writes the per-email file that
  v10 needs.
- This was run on 2026-12-07 in a fresh clone with a different `PILOT_RUNS`: all 61 graded runs of v6, v7 and v8,
  the v8 gate counts, the six v9 outputs and the routing result reproduced exactly (Python 3.13, numpy 2.5.3,
  scikit-learn 1.9.1). With another scikit-learn version the archive model can shift slightly; the grading of
  saved procedures does not depend on it.
- If the check fails, stop and report the lines under `NOT REPRODUCED`. Do not build on numbers you cannot
  reproduce.

## 5. The work, in order

### T1. Run v10 as pre-registered (free, no model calls)

- **Spec:** `pilot/PREREG_v10.md`. Three analyses: the gate's error rates on edits of known size, the twelve v8
  gate decisions under better rules, and a routing threshold with a risk guarantee.
- **Why first:** every later experiment keeps or rejects edits with a gate, and the only gate we have used was
  wrong on its two most important decisions. This sizes the gate before any money is spent.
- **Building blocks, all tested:** `v9_build.render`, `faulty_source`, `load_src`, `run`, `tools_for`,
  `fresh_acc`; `v6_build.gen`; `bench2.perturb`; `bench.grade`; `route_tail.py --cases`. A model-written
  `procedure.py` can be loaded with `load_src(text, name)` and run with `tools_for(policy)`.
- **Deliver:** `pilot/v10_build.py`, `pilot/results/v10_gate.json`, `pilot/results/v10_routing.json`,
  `pilot/RESULTS_v10.md` (each prediction marked held or not, deviations listed), an entry in `RETRO.md`.
- **Then apply D1 to D3** from the pre-registration to `automationbench_kit/` (gate rule and size, sequential
  gate, routing design).

### T2. One baseline run on a real agent benchmark (paid: ask the owner first)

- **Guide:** `automationbench_kit/HANDOFF.md`, stages `smoke` then `baseline` (600 tasks, 2 seeds).
- **Why:** it produces the first real agent traces. Most streams are blocked on them. It is also the headroom
  test: if the stock agent leaves little to gain, change the executor or the benchmark before optimizing.
- **Needs from the owner:** the executor model, the budget, and an API key in an environment file. A weaker,
  cheaper executor leaves more headroom and makes effects easier to detect (`RESEARCH_STREAMS.md` 2.5 and E3).
- **Unknown until the smoke run:** the real export format. The kit's parsers were written against the benchmark's
  source, not against a real export. Read `runs/smoke.json` and fix the parsers before the baseline.
- **Stop rules:** in the kit's guide. Report the stock pass rate by domain and the gap between the two seeds.

### T3. Free analyses on the baseline traces

Write a short pre-registration first (`automationbench_kit/PREREG_traces.md`), then:

| Stream | Output |
|---|---|
| C9 | The share of tasks whose outcome differs between the two seeds, and the power of a paired test on that subset |
| D2 | Each failure tagged consistent (fails on both seeds) or inconsistent, with the first step where the runs differ |
| D1 | Failure groups by failed check, last tool and domain, validated on about 30 hand labels |
| B1 | A model's forecast of each task's score from its trace, framed as bug-hunting: ranking quality and calibration (small model cost) |
| G1 | The share of lost points a deterministic check on the final state would have caught |

### T4. Design changes before any paid experiment

- **C3:** in `skills.py`, replace one-at-a-time skill removal (stage `s1`) with an 8- or 12-run screening design,
  and estimate each skill's effect from all runs. Same cost, a third of the variance.
- **C8:** count behavior on every rollout (which skill each run used, verification steps taken) and reject edits
  that change no behavior before paying for an outcome test.
- **E5:** add a retrieval arm to the kit: the k nearest solved training tasks as worked examples. It is the
  plain-data baseline, and on the pilot plain data won every time.
- **Gate:** the rule and size from T1.
- Update `automationbench_kit/SKILLS.md` (its pre-registration) for these changes before running it.

### T5. One or two paid streams, chosen from T3

The table is in `RESEARCH_STREAMS.md`, section 6, step 5. Pre-register each. State the cost and get the owner's
go-ahead before running.

### Independent, lower priority

- **v8.1:** does the proposer need the history of its own attempts? `pilot/v8_build.py` arm `LH` is built and
  dry-run only. It needs a short pre-registration and model calls with a small model.
- **Phase 1 branch:** the missing runners and parser listed in section 3. Do not spend on it until T1 is done
  and the owner has chosen the benchmark (section 7).

## 6. Rules

- **Money:** no paid model call without the owner's go-ahead. Give the estimated cost first. T1 is free. T3 is
  free except B1.
- **Keys:** API keys live in an environment file outside the repository. Never print, paste or commit one.
- **Public repository:** no firm data, no internal names, no personal email addresses in any file.
- **Git:** work on `docs/descent` or a branch off it. Never commit to `main`. No force-push.
- **Pre-register** before any run that tests an idea: question, setup, metric, the bar, what each outcome will
  make us do. Afterwards write `RESULTS_*.md`, list deviations, and add a `RETRO.md` entry.
- **Sandboxes:** a model run works in its own folder under `PILOT_RUNS` and must not read `pilot/data2`,
  `pilot/results`, truth files or other sandboxes. The prompts in `pilot/prompts/` carry the wording.
- **Statistics:** compare on the same tasks and seeds, report intervals, and do not read differences below what
  the task count can detect (power table in `STATUS.md`).
- **Literature:** in `RESEARCH_STREAMS.md` only entries marked ✓ were checked against the source, most at
  abstract level. Check before citing. No novelty claim without a fresh search.

## 7. What needs the owner's answer

1. **Benchmark for development:** AutomationBench (about 600 tasks, cheap, no published optimizer results found)
   or WorkBuddy-Bench (published comparisons, about 65 tasks per half). Suggested: develop on the first, compare
   on the second later.
2. **Executor and budget** for T2.
3. **Open weights and GPUs:** in scope or not. It decides whether the trained-editor streams are worth designing.
4. **Paper framing:** a new optimizer, or a measurement paper on crediting harness edits. The results so far
   support the second.

## 8. About the eight-stream funnel proposal

Reviewed on 2026-12-05. One part is adopted: get a baseline first and read its failures before choosing a
method (T2 and T3). The rest is shelved, for these reasons:

- About 65 held-out tasks cannot referee eight ideas. The smallest claimable effect there is 10 to 15 points.
- Screening on 10 tasks is noise: a one-seed comparison on 10 tasks has a noise standard deviation of about 10
  points on the Code track and about 5 on Office.
- Two of its promotion rules would fire on almost any data.
- It adds code before there is any trace to design it against.
- Several of its citations exist but are stretched (see the notes on B1, B6, E1 and G1 in `RESEARCH_STREAMS.md`).

## 9. How to report back

The owner reads on a phone. Lead with the result in two sentences, then one small table, then what you would do
next and what it costs. Plain words, no internal labels without a gloss. Say what was not shown as clearly as
what was.
