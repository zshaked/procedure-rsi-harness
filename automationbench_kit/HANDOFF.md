# AutomationBench harness comparison — run kit (for you or Codex)

**Also in this kit:** the skill-ablation experiment (remove one skill from a working harness, test rediscovery and
transfer to held-out domains). See `SKILLS.md` and `run_skills.sh`; it needs only the `baseline` stage below.

## The question

At the same agent model, the same training tasks and roughly the same compute, does writing the harness **once**
from all observed failures beat the usual **propose-and-gate loop**, and does either beat **best-of-k** selection?
Harness here = text appended to the agent's system prompt. Model, tools, step cap and scoring stay AutomationBench's.

| Arm | What it does | Extra agent episodes (beyond the shared baseline) |
|---|---|---|
| stock | AutomationBench's own prompt | 0 |
| compile | one proposer call over all stock failures on the build split | 0 |
| bestk | 4 compile candidates, each run on the gate split, keep the best | 4 × 90 = 360 |
| loop | 3 rounds: revise on 25 current failures, run on gate, keep if not worse | 3 × (90 + 25) ≈ 345 |

Split (fixed, `make_splits.py`, per domain): 60% train (build 75% / gate 25%) and 40% test, about
270 / 90 / 240 tasks. Only the test split is reported. The proposer never sees test tasks.

## Setup

```bash
git clone https://github.com/zapier/AutomationBench.git && (cd AutomationBench && uv sync)
git clone https://github.com/zshaked/procedure-rsi-harness.git && cd procedure-rsi-harness && git checkout docs/descent
cd automationbench_kit
export ANTHROPIC_API_KEY=...
export AB=../../AutomationBench MODEL=claude-sonnet-5-5 EFFORT=medium PROPOSER=claude-sonnet-5-5
```

Use whatever Haiku/Sonnet model strings your account has; keep them fixed for the whole run.

## Run, stage by stage

```bash
STAGE=smoke    bash run_all.sh   # 5 tasks; check it runs, read the cost
STAGE=baseline bash run_all.sh   # 600 tasks x 2 seeds; writes splits.json
# STOP here and look: python3 analyze.py --splits splits.json --split test --arm stock runs/stock_s1.json runs/stock_s2.json
STAGE=arms     bash run_all.sh   # compile, best-of-k, loop
STAGE=test     bash run_all.sh   # three arms x 2 seeds on the 240 test tasks
STAGE=analyze  bash run_all.sh   # results.json
```

Cost: read `summary.total_cost` from `runs/smoke.json` and multiply by 120 per 600-task run. Total is about
2 × 600 (baseline) + ~800 (arms) + 3 × 2 × 240 (test) ≈ 3,500 task episodes, plus about 10 proposer calls.
The `loophist` arm (loop with an edit log; on by default, `LOOP_HISTORY=0` to skip) adds about
3 × 90 (gate) + up to 75 (build) + 2 × 240 (test) ≈ 800 episodes, roughly +25%.

## Stop rules (decided now)

1. After baseline: if stock passes more than 85% of tasks in a domain, drop that domain. If the two stock seeds
   differ by more than 8 points overall, add a third seed before going on.
2. The idea survives only if `compile - loop` is above +3 points with the 95% interval above zero. If not, the
   result is the measurement itself (stock vs best-of-k vs loop at matched compute), which is still worth reporting.
3. With 240 test tasks and 2 seeds, differences under about 5 points are not resolvable. Do not read them.

## What to send back

`results.json`, `splits.json`, `harnesses/*.txt` and `*.meta.json`, and the `runs/*.json` exports (or at least
the test ones). With those I can do the failure breakdown by domain and by failed check.

## Not in this kit (next, if the idea survives)

Checker routing (send low-confidence tasks to a person), GEPA's own code via `pilot/compare/gepa_adapter.py`
adapted to this prompt, and Harness² on JobBench.
