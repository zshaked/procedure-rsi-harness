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
| antigravity-macmini | Track T4 multi-turn verifiable-reward LoRA GRPO/DAPO (`lab/sagemaker/train_appworld_grpo.py`), `g6e.48xlarge` 8xL40S split-GPU launcher + Stage R5 (`run_rsi_pod.sh`, `summarize_rsi.py`, `GPU_RSI_RUNBOOK.md`), T1 verifier ablations draft (`lab/proposals/T1_ANTIGRAVITY_VERIFIER_ABLATIONS.md`), CPU smoke-tested only | agent/antigravity-macmini/t4-grpo-8gpu | 2026-12-20 |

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

## Exploration Autopsy

| Hypothesis | Probe Result | Failure Autopsy | Decision (Evolve / Graduate / Park) |
|---|---|---|---|
| Prose harness edits & naive meta-prompting | AppWorld variant spread `p = 0.13` (not separable from seed noise); `prose_14b` `-3.3 pp` vs plain (`6/15` flat `Pass@1`); naive Level-2 meta-prompting `-2.4` on unseen domains | High per-run seed noise masks small prose edits; unconstrained free-text meta-prompts overfit training domains without an executable soundness gate | **Park** |
| Task-agnostic checks w/o functional tests | `14B` `sound_exec_task_agnostic` `5/15` vs `6/15` plain and `7/15` compute-matched `best_of_4` (`-13.3 pp`) | Without task-specific functional assertions, MBR execution consensus amplifies correlated model bugs that pass generic invariants | **Park** |
| Within-task CPU/cosine world model | AppWorld edit-grouped CV within-task Spearman `-0.27 [-0.42, -0.11]`; `cos_fail -0.06`, `cos_traj -0.02` (pooled `0.33`/`0.50` confounded by task difficulty) | Bag-of-features/cosine embeddings capture task difficulty rather than within-task edit deltas; cannot rank edits on the same task | **Park** CPU/cosine; **Evolve** to trained LM world model (`R4` / T2b) |
| 30-task filtered SFT Self-HPO | `7B` `2/30 -> 3/30 -> 3/30` 1-shot held-out solves (`p = 1.0`), despite `~2.5x` Pool Oracle headroom | Positive-only SFT on 30 disjoint tasks lacks negative contrast, sample diversity, and powered held-out $n$ | **Evolve** to On-Policy GRPO/DAPO + Frontier Curriculum (`T4` / `R5`) |
| Functional 0%-FN sound verification + MBR | `14B` `9/15` vs `7/15` compute-matched `best_of_4` (`CORE_15`, $p \ge 0.50$ at $n=15$); `+25.0 pp` secondary assertion score at `n=30` (`201` assertions); `0%` FN on all 60 refs | Only arm that captures Pool Oracle headroom (`9/10` on 14B) without false-negative collapse; needs powered `n=30+` & AppWorld T1/T3 scale | **Graduate** to `T1` / `R1` |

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
