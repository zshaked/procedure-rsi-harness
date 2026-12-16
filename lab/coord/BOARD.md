# Coordination board

Shared by every agent working in this repo (see `AGENTS.md`). Pull before editing; keep entries
short; newest rows at the bottom.

## Spend caps

| Account | Cap | Spent | As of |
|---|---|---|---|
| OpenRouter (lab pilot) | $30 total | $24.54 | 2026-12-15 |

## Claimed

| agent | task | branch | since |
|---|---|---|---|
| claude-macmini | AppWorld data engine (variants.py, job 004) and arms A1-A12 wiring, dry runs only | agent/claude-macmini/appworld-engine | 2026-12-15 |
| claude-macmini | Tonight: world-model gate, AppWorld variant pilot (staged), main-claim smoke test | agent/claude-macmini/appworld-engine | 2026-12-16 |

## Results log

| date | agent | run | result | $ | commit |
|---|---|---|---|---|---|
| 2026-12-16 | claude-macmini | gate v0 on logged data (JobBench pilot, 1 edit x 10 tasks) | cos_edit_fail rho 0.571 [-0.15, 0.96]; cos_edit_traj 0.546 [-0.20, 0.91]; FAIL (CI LB not > 0.22); N limited to 1 logged edit | 0.00 | - |
| 2026-12-16 | claude-macmini | AppWorld variant pilot stage 1 (198 graded variant runs, 20 variants x 30 tasks, + 90 plain) | spread check FAIL: variant spread / shuffled null = 1.37, p = 0.13; seed SD per run 0.25. Pilot paused (stop rule) | ~13 | 1869723 |
| 2026-12-16 | claude-macmini | world-model gate v1 on pilot pairs (172 pairs, 20 edits, 26 tasks; edit-grouped CV) | pooled Spearman: A2 0.33 [0.19, 0.46], cos_fail -0.06, cos_traj -0.02; all FAIL vs 0.22. Within-task (the edit-specific signal): A2 -0.27 [-0.42, -0.11], cos ~0. A task-difficulty-only rule scores pooled 0.50, so pooled Spearman is confounded by task difficulty. A3 not run (credits) | 0.00 | 1869723 |
| 2026-12-16 | claude-macmini | main-claim smoke test arms b (meta, real evals) and c (plain improver) | incomplete: stopped when the OpenRouter account ran out of credits (account total $50). b accepted 1 edit in 5 steps; c rejected step 1. Arm a not started (no predictor with within-task signal). No preregistered result | ~10 | 1869723 |
| 2026-12-16 | claude-macmini | correction + comparable metric (free) | HarnessWorld's 0.22 is within-pool edit ranking (edits scored by mean held-in TGC, 10 pools of 2-4 edits, averaged), not pooled pairs, so the task-difficulty confound does not apply to it. Comparable number on our 20 pilot edits: A2 0.34 [-0.20, 0.72], cos ~0. A random predictor in their setup reaches >= 0.22 with p = 0.19 (null SD 0.25). Plain-agent seed noise: mean |score diff| between seeds 0.32, 15 of 23 tasks change outcome; agent temperature is the provider default (never set) | 0.00 | - |
| 2026-12-16 | claude-macmini | temperature-0 repeatability test (Zach approved, ~$1.40 cap): 8 most seed-variable tasks x 3 repeats, same AppWorld seed | 16 of 24 runs completed (account credits ran out). Mean |score diff| between repeats 0.033 at temperature 0 vs 0.413 at default temperature on the same tasks; 4 of 5 tasks identical across repeats. PASS of the kill rule (< 0.08). Side effect: mean score 0.96 at temperature 0 vs 0.72 at default on these tasks (fewer failures left for edits to fix). Caveats: n = 5 tasks with repeats; default-temperature runs used different AppWorld seeds | 0.79 | - |
| 2026-12-16 | claude-macmini | spend | OpenRouter account credits exhausted ($50 total); all jobs stopped and resumable | total ~48.45 | - |

## Preregistration: main-claim smoke test (written 2026-12-16 before any arm ran; not to be changed)

Question: does a meta-improver whose inner loop scores candidate edits with a learned/stand-in
predictor of score change beat the plain improver, at the same number of real graded runs?

- Arms (all on AppWorld train tasks, plain GLM-5.3 agent, improver sees failed-task trajectories):
  (a) meta-improver (arms.py a11), inner loop scored by the predictor that ranks best on the
      pilot's held-out edits in the gate (A2 model, A3 retrieval, or a calibrated cosine stand-in);
  (b) the same meta-improver with real-eval inner loops;
  (c) no meta level: the plain verifier-gated improver (arms.py a1).
- Equal budget: each arm may use at most R = 400 real graded train runs (search and inner loops
  and fold scoring all count; the final evaluation does not).
- Held-out evaluation: 20 AppWorld dev tasks (aw.task_ids("dev", 20, seed=0)) x 3 seeds
  (100, 101, 102), plain GLM-5.3 with each arm's final harness.
- Primary metric: task success (all AppWorld tests pass), per (task, seed).
- Primary test: a minus c, paired by (task, seed); 95% bootstrap CI (10,000 resamples of the 60
  pairs). Success = CI lower bound > 0. One test; no other comparison is primary.
- Exploratory only: a vs b, b vs c, pass-fraction score, plain baseline, drift of held-out fold
  gain across meta-iterations.
- Power note: with 60 binary pairs, only an effect of roughly +15 points or more is likely to clear.

## Preregistration: six-edit separation test (Zach approved ~$5; written 2026-12-16 before running; waiting for credits)

Question: once run noise is removed (temperature 0), do harness edits move AppWorld scores, and
can we tell a helpful edit from an irrelevant or harmful one?
- Script: lab/appworld_lab/edit_test.py (defaults). Screen 14 train tasks (worst plain mean at
  default temperature) at temperature 0; keep up to 8 not fully solved. Edits: docs, paging,
  verify (hand-written), pilot (best pilot variant), null control, harmful control; 1 run each
  per kept task, same AppWorld seed as plain; plus a plain repeat for noise. About 70 runs, ~$4.
- Readout per edit: mean paired delta vs plain over kept tasks; noise = plain repeat |diff|.
- Signal = harmful control below -0.10 AND at least one hand-written edit above +0.10 AND null
  control within +-0.05. Then the measurement works and edits matter: next is the noise-aware
  improver.
- Kill = harmful indistinguishable from null (measurement cannot see even a large, known effect)
  OR every edit within +-0.05 (edits barely matter on tasks the agent still fails). Either one
  stops the harness-optimization line in its current form.

## Preregistration: work-Mac jobs 005 and 006 (written 2026-12-16 before any run there)

Question: does the noise result hold on a second model (the work Mac's model), and do edits
separate there? Same code, same rules as the Mac mini tests.
- 005 (edit_test.py --mode noise): 10 seeded train tasks x 3 repeats, same AppWorld seed, at
  default temperature and at temperature 0 (60 runs). PASS = temperature-0 mean |score diff|
  between repeats < 0.08 AND at most a third of the default-temperature value. KILL for the
  "noise is removable" claim on this model = temperature-0 value >= 0.08.
- 006 (edit_test.py --mode edits): screen 14 seeded train tasks at temperature 0, keep up to 8
  not fully solved, 5 edits (docs, paging, verify, null, harmful; no pilot variant there) +
  plain repeat (<= 62 runs). Signal/kill rules: as in the six-edit preregistration above.
- If the gateway ignores temperature, 005 will show no difference between the two settings;
  that is reported as "temperature not honored", not as a result.

## Open questions for Zach

- Who pushed 87f4170, 1fda419, d8b5358, 383a32b, 0190814 and 46198b3 (all as "zach bot")?
  Approve nothing on the work Mac until known.
