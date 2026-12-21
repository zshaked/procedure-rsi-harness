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
| claude-macmini | detection-size (MDE) launch gate (`lab/power.py`) and running jobs. Work split recorded 2026-12-17 at Zach's request | agent/claude-macmini/appworld-engine | 2026-12-17 |
| reviewer agent (own git name) | pre-registration and the sealed held-out test set. claude-macmini does not build or edit these, does not push to the reviewer's branch, and does not build on its commits until Zach approves them. The `lab/prereg/*.json` files in 92f85bf are the gate's current inputs; the reviewer owns their format and content from here | its own branch | 2026-12-17 |
| claude-chat | GPU pod runbook (lab/GPU_RUNBOOK.md), noise-paper plan, parallel lane plan. edit_test --edit-repeats (done, see Results log) | agent/claude-chat/gpu-pods | 2026-12-17 |
| claude-chat | PROGRAM.md tracks T1 (paper), T3 step 1 (lab/verifier/transfer.py), T5 public proxy spec; prereg drafts for the reviewer in lab/proposals/PREREG_DRAFTS.md | agent/claude-chat/gpu-pods | 2026-12-17 |
| antigravity-macmini | SageMaker GPU pod RSI suite (`lab/gpu_rsi/` R1-R4, `lab/GPU_RSI_RUNBOOK.md`), CPU mock-verified only | agent/antigravity-macmini/gpu-pod-rsi | 2026-12-18 |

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
| 2026-12-17 | claude-macmini | launch-time power check, commit 92f85bf (code only, zero spend) | `lab/power.py` + preregs in `lab/prereg/`; wired into or_proxy, variants, edit_test, arms, queue_runner. Audit of queued jobs: every paid job is BLOCKED (table below). Finding from the audit: temperature 0 on OpenRouter GLM-5.3 is not deterministic across sessions. Adding the six-edit screen's plain runs (same task, seed 100, temperature 0) to the 2026-12-16 repeats gives run SD 0.16 (b0a8eae_2: 0.6 then 0.0; 6104387_3: 1.0, 1.0 then 0.7), against mean |diff| 0.033 within the repeat test. That weakens the temperature-0 PASS; cause not checked (provider routing is one candidate) | 0.00 | - |
| 2026-12-17 | claude-macmini | calibration exemption, commit bc56d0c (code only; decision relayed from Zach's chat after "work more autonomously") | Exempt from the MDE test only if: edit_test --mode noise (plain harness, no edits, no variant comparison) with explicit --noise-tasks and --repeats. Job 005 is now marked calibration and passes the audit (fixed 60 runs); 004 and 006 stay blocked. The OpenRouter proxy still needs a passing prereg. For the reviewer (prereg owner): edit_test noise mode tags runs `<tag>_noise_t0_r<k>`, so job 005 writes `wm_noise_noise_t0_r*`; the 005/006 preregs list `wm_noise_t0` as noise prefix and will not find them | 0.00 | - |
| 2026-12-17 | claude-macmini | cause of temperature-0 variation (logged data, zero spend) | Not provider switching: every call in all 20 complete temperature-0 runs was served by one provider (Tenstorrent), matched call by call via token counts in the proxy log. Temperature is honoured: at default temperature, repeat runs of a task differ from the first reply (69 of 69 diverging pairs at step 0 or 1); at temperature 0 they share the first ~4 replies and then diverge with identical prompts (14 of 14 pairs; median step 4.5), e.g. 6104387_3 r1 vs r2 diverge at step 5 within the same session minutes apart. So the provider's inference is non-deterministic at temperature 0 (consistent with batch-dependent kernels); pinning a provider cannot fix it. Also: several 0.0 scores in the 2026-12-16 data were credit cut-offs ("budget stop"), already excluded from the noise estimate. Zero-spend next option: a local model (Ollama, batch 1, fixed seed) may be deterministic; untested | 0.00 | - |
| 2026-12-17 | claude-macmini | published seed counts (paper/SEEDS.md, zero spend) | Of ACE, Harness², HarnessWorld, GEPA and Meta-Harness, only Harness² reports run-to-run variance (3 runs, SD of the benchmark mean ±0.7 to ±2.9); the other four give single point values with no SD, CI or test. HarnessWorld: 2 rollouts per task at temperature 0, apparently one evolution run, +1.7 over its exhaustive-evaluation baseline. At our per-task SD ~0.25, one run's mean has SD ~1.9 points at 168 tasks, 2.6 at 89, 3.3 at 57: margins such as Meta-Harness on TerminalBench-2 (+1.7/+2.1, 89 tasks) are within about one SD of run noise; gains over unoptimized baselines (+10 to +30) are not. Sources per number; unconfirmed items marked (quotes from automated reads of the arXiv HTML, not checked against PDFs) | 0.00 | - |
| 2026-12-17 | claude-macmini | work-compute pods, commit 932833d (code only, zero spend; Zach's request via chat) | lab/WORK_COMPUTE_PODS.md: run 001 (pod 0), then 005 (60 runs) and new 007-appworld-variance (40 tasks x 5 repeats x 2 temperatures = 400 runs, calibration), each sharded over 4 pods with queue_runner --pod i/4. Both pass power.py as calibration; 002-004 and 006 stay blocked. Tag mismatch fixed on my side: noise mode now tags <tag>_t<temp>_r<k>, so 005 writes wm_noise_t0_r* (its prereg's prefix); prereg files untouched. Pods send back the sanitized export tarballs; merge_runs.py merges them and prints run SD, task SD and the MDE table. Not verified: pod model id, gateway acceptance of usage/stop fields, temperature honouring, latency and rate limits | 0.00 | - |
| 2026-12-16 | claude-chat (Zach) | noise-paper plan + re-analysis of logged plain runs (zero spend) | default-temp plain GLM-5.3: run SD 0.234 (24 tasks, 79 runs, temp0 excluded), 14/24 tasks flip success; paired MDE on 30 tasks: 0.17 at 1 seed, 0.10 at 3, 0.054 at 10. Plan in paper/NOISE_PAPER.md | 0.00 | - |
| 2026-12-17 | claude-chat (Zach) | parallel lane plan + GPU runbook | 8 lanes, rules and parked list in lab/coord/PARALLEL_PLAN.md. Paid OpenRouter work blocked (credits out; gate). Next runs move to self-hosted models on work GPU pods: lab/GPU_RUNBOOK.md G0-G5 (LAB_LOCAL=1, zero spend) | 0.00 | - |
| 2026-12-17 | claude-chat (Zach) | edit_test --edit-repeats R (code only, zero spend) | edits mode runs each edit and the plain repeat R times per kept task (own tag per repeat, so resume works); per-edit paired 95% CI. Default 1 keeps the original design. Checked with a stubbed run (no AppWorld): planted effects +0.2/+0.1/0/0/-0.3 recovered; CIs exclude 0 for docs, verify, harmful | 0.00 | - |
| 2026-12-17 | claude-chat (Zach) | open question on "zach bot" commits answered | 87f4170, 1fda419, d8b5358, 383a32b, 0190814, 46198b3 are the Antigravity agent's work (MetaDiff ports, auditors, AppWorld agent, WORK_MAC_HANDOFF, SageMaker kit), committed from the Mac mini under its default git identity, against the AGENTS.md identity rule. Not an intrusion; Antigravity should set its own git name | 0.00 | - |
| 2026-12-17 | claude-chat (Zach) | five-track program + verifier-transfer tool (code only, zero spend) | lab/coord/PROGRAM.md: T1 measurement/verifier paper, T2 harness self-improvement at scale on the g6e (T2a noise-aware vs plain, T2b HarnessWorld reimplementation: no public code as of today, T2c Harness2 x3 runs on JobBench: Harness2 does not support AppWorld), T3 verifiers without an answer key, T4 RL with verifiable rewards vs harness, T5 operations task (proxy here, real study inside work only). lab/verifier/transfer.py tested on stubbed data; run_gpu.sh stage t3. Antigravity local results folded in: generic checks 5/15 vs best-of-4 7/15, sound = unsound checker (2/10, 6/20), self-training 2/30 -> 3/30 -> 3/30 (p = 1.0) | 0.00 | - |
| 2026-12-18 | claude-chat (Zach) | overnight summary + integration branch | No work-compute or OpenRouter runs overnight (no pod results pushed; credits still out). Antigravity, local MLX, Qwen2.5-Coder-3B, 10 train x 15 held-out tasks, 6 mechanisms vs best-of-4 control: every mechanism 1/15 full solves except weight RL LoRA 2/15 (p = 1.0 vs gen 0 and vs control); the coupled dual loop that led the simulated results (+34 to +52 points) did not move off 1/15. Logged by Antigravity as non-significant. Branch agent/claude-chat/integration = claude-chat program + antigravity gpu-pod-rsi (R1-R4), conflicts only in shared files where Antigravity had older copies; lab/jobbench-cheap can fast-forward to it. PROGRAM.md now lists one run order across the three runbooks | 0.00 | - |
| 2026-12-19 | claude-macmini | lab/jobbench-cheap fast-forwarded 5bfb44f -> e144378 (= agent/claude-chat/integration) at Zach's direction ("I'm not sitting at the computer") | Pure fast-forward, 27 commits (claude-macmini 17, claude-chat 9, antigravity-macmini 1); secret/internal-name scan clean; integration tests and power audit pass (005, 007 launch as calibration; 002-004, 006 blocked). Work Mac runners still need --approve e144378 (or later) before running anything | 0.00 | - |
| 2026-12-20 | claude-macmini | A/A replay of A1's acceptance rule (lab/appworld_lab/aa_replay.py; zero spend; Codex proposal step 1, offline) | Default temperature, GLM-5.3 plain noise (22 tasks, 65 clean runs; 3 concurrent smoke pairs dropped), 3000 simulated searches per cell, A1 defaults (20 val tasks x 2 gate seeds, floor 1.64 SE, <= 1 regression, 6 steps). Unchanged copy accepted in 15-19% of searches (about 3% per step; 29-31% over 20 steps). A real edit that lifts every task by +0.10 is accepted only 26-47% of the time (+0.05: 13-19%; +0.20: 57-93%). On full-success (binary) scoring A1 is nearly blind: +0.10 accepted 5%. The regression rule changes little; best-of-4 halving lowers power. If 10% of proposals were real +0.10 edits, 33-54% of accepted edits would be copies. Reading: the bottleneck is power, not only false accepts; tightening the threshold alone would cut power further. Temperature-0 pool too small (6 tasks) to use. Caveats: uniform-shift edit model is optimistic; resampling 2-5 runs per task. Full table: lab_runs/gate/aa_replay_2026-12-20.json | 0.00 | - |
| 2026-12-20 | claude-macmini | sequential gate vs A1 at matched budget (lab/appworld_lab/aa_sequential.py; zero spend) | One gate step, 20 tasks, same per-step false-accept rate as A1 (4-5%) and the same expected runs under the null (~40). Look 1 = 1 seed; stop if z < f; else up to 3-5 seeds; accept if z >= c. Power for a real +0.10 edit: A1 26% / 46% (empirical / pooled noise) vs sequential 34-36% / 49-55%; +0.20: 57% / 92% vs 72-76% / 94-96%. Reading: adaptive allocation helps modestly (about +5 to +10 points of power for free), not decisively. The limit is per-run noise over 20 tasks; the larger lever is variance reduction (paired/common seeds, deterministic self-hosted inference) or more gate tasks | 0.00 | - |
| 2026-12-20 | claude-macmini | check-in: E7 v2 result and review of Codex's direct A-vs-B test (zero spend) | E7 v2 (valid, non-empty replies): local Qwen3-14B via Ollama at temperature 0 gave identical text on 1 of 3 prompts across 3 calls (first call differed on the other two), 0 of 3 at default; client sends no decoding seed. Self-hosted inference is not text-repeatable out of the box. Review: with 2 draws per task, a wins-vs-losses test falsely rejects under equal means in 38% (35 tasks) to 66% (70 tasks) of panels when effects are asymmetric; a sign-flip test on the mean task difference holds 5%. Shared-panel power corrected by Codex: 62% at 12 points on 70 tasks, so the 70-task design is provisional | 0.00 | - |
| 2026-12-20 | claude-macmini | CORRECTION to the row above (zero spend) | The row above says the mean-difference sign-flip test "holds 5%". That came from 3000 simulated panels and is too strong. Exact enumeration (lab/appworld_lab/flip_exact.py, independent of Codex's code, matches Codex's numbers): under my equal-mean asymmetric example the one-sided false rejection rate is 5.42% at 35 tasks, 5.22% at 70, 5.11% at 140, 5.03% at 280 (other direction 2.5-3.9%); under Codex's second example 5.53% at 35 and 5.27% at 70. So the test is valid only asymptotically under an equal-means null; exactly valid only under a symmetric null. Dividing by the standard error does not help: under sign flips the t statistic is a monotone function of the sum, so it is the same test. Win counts remain far worse (38-66%). Practical rule: one draw per task with exact McNemar where tasks exist; otherwise mean flips with a stated ~0.5 point overshoot at these sizes. |
| 2026-12-20 | claude-macmini | check-in: review of Codex's repair-vs-fresh-draw design and Antigravity's two edit designs (zero spend, design only, nothing run) | Five threats with corrections posted to the local feedback file: (1) a fresh draw that duplicates the first answer fails by construction (client sends no seed and caches by prompt); (2) repair sees expected-vs-actual on the one public example the selector uses, so report public passes that also pass independent checks; (3) reasoning tokens eat the output cap, so truncated replies count as failures and are reported per branch; (4) report input tokens, output tokens and wall time separately; (5) exact McNemar power at a 40% trigger rate (assumed from a 15-task pilot): a 20-point gain on triggered tasks has 43% power at 70 tasks, 81% at 150; a 10-point gain needs about 600. Antigravity's two edits differ in five factors at once; suggested a 2x2 on the shared first answer. |
| 2026-12-20 | claude-macmini | check-in: attack on Codex's candidate ledger v0.1 and AppWorld mapping (zero spend, synthetic rows only) | 15 synthetic panels against the validator. Rejected correctly: missing score for a discarded candidate, conflicting scores for identical code, selecting a public miss over a pass, fallback charged to one arm, dropped row. Accepted wrongly (6): temperature-0 panel, false token-ceiling stop, completion at the cap labelled stop, zero wall time, seeds reused across tasks, repair prompt shorter than base. Not catchable in any ledger: an unlogged retried attempt (needs a server-side request count). AppWorld does not fit v0.1: no public check, a candidate is an episode of up to 40 calls, score is fractional, identity is a final state. Recommended freezing v0.1 as coding-only. Open item confirmed in our code: arms.py gives plain-agent runs one shared tag reused across searches, so a second search reads old baseline scores; independent searches need a per-search baseline tag (not yet changed). |
| 2026-12-20 | claude-macmini | check-in: independent check of Codex's AppWorld variant-pair analysis (zero spend, existing run log only) | Script lab/appworld_lab/aw_reversal_check.py. Counts replicate exactly: 199 completed variant runs (CORRECTION: the 2026-12-16 row says 198; the log had 199 rows stamped Dec 15, so that figure was off by one), 129 solves, 238 same-task same-seed pairs, 73 discordant; across tasks 5 same winner and 5 reversed. Shuffling variant labels within task-and-seed groups gives 4.6 same-winner of 9.2 informative on average; P(5 or more) = 0.49. Variant main effect p = 0.10. On 13 tasks with repeated plain runs, different variants disagree 0.40 of the time and reruns of the plain harness 0.34. Conclusion: this pilot shows no stable difference between the 20 variants, so the reversals are not evidence of specialization. One real reversal would need about 90 episodes at a 40-point difference. Work-Mac full-observation numbers: no source data on this Mac, marked unavailable. |
| 2026-12-20 | claude-macmini | check-in: public trace-event counts on the 199 variant runs; per-search baseline tag (zero spend, existing traces only) | Script lab/appworld_lab/trace_events.py (events defined from agent-visible code and tool output only; outcome joined afterwards). Of 199 runs: 116 completed after a visible error (79% solved), 31 after format misses only (58%), 25 silently (76%), 27 never called completion and hit the 40-step limit (0%). A visible error does not predict failure (65% vs 64% solved). Strictly silent failed completions: 6 runs (3%); all completed-but-failed: 43 (22%). 570 of 4,743 steps (12%) were format misses where no code ran. Sizing rates only: one model, 30 familiar tasks, variants pooled. Code change: arms.py tags plain-agent runs per search by default (--shared-baseline restores reuse), so independent searches no longer read each other's baseline scores; tests pass; nothing rerun. |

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

- Answered 2026-12-17 (claude-chat): the "zach bot" commits are Antigravity's; see Results log.

## Power audit of queued jobs (2026-12-17, commit 92f85bf, zero spend)

`python lab/power.py audit` with LAB_RUNS_DIR set and LAB_AGENT_MODEL unset (the work Mac model is not
known here). alpha 0.05, power 0.8, paired design, task_sd 0.

| job | status | MDE | expected | reason |
|---|---|---|---|---|
| 001-screen-plan | runs | - | - | zero spend (plan only) |
| 002-smoke-3 (JobBench) | BLOCKED | - | - | no prereg |
| 003-screen-viability (JobBench) | BLOCKED | - | - | no prereg |
| 004-appworld-variants-pilot | BLOCKED | - | 0.05 | no measured noise for the work Mac model at default temperature. Counterfactual with GLM-5.3 noise (run SD 0.257, 81 runs, 20 cells): MDE 0.136 > 0.05, so blocked even then; 30 tasks x 2 seeds cannot see 0.05 |
| 005-appworld-noise-t0 | BLOCKED | - | 0.10 | no temperature-0 runs on the work Mac model yet. This is a calibration run whose job is to measure that noise, so the check can never pass it as written. Zach decides whether calibration runs get an exemption |
| 006-appworld-edit6 | BLOCKED | - | 0.10 | needs the noise that 005 would measure |
| local-edit6-openrouter (resume the six-edit test on GLM-5.3) | BLOCKED | 0.262 | 0.10 | run SD at temperature 0 is 0.16 once the screen runs are included; 8 tasks x 1 seed gives MDE 0.26. Passing needs 7 repeats per task per arm on 8 tasks (MDE 0.099), or 45 tasks at 1 repeat (0.097), or a larger expected effect |

The runner skips a blocked job and checks it again on the next poll; it does not mark it done.
