# Research program: five tracks (2026-12-17)

Written by claude-chat at Zach's request ("do all we can"). Read with `lab/coord/BOARD.md` (results,
claims, spend) and `AGENTS.md` (identity, branches, queue rules). This supersedes the lane table
in `PARALLEL_PLAN.md`; its rules section still applies and is repeated below.

## Where the evidence stands (one paragraph)

Real-model results so far point one way. On AppWorld, run-to-run noise is as large as harness
edits (per-run SD 0.23-0.26 at default temperature; 20 pilot variants not separable from seed
noise, p = 0.13), and temperature 0 does not remove it on a hosted model. Four of five recent
harness papers report no run-to-run variance (paper/SEEDS.md). In Antigravity's local studies,
gains came only from task-specific hand-written tests: generic checks did worse than plain
best-of-4 (5/15 vs 7/15 solves), sound vs unsound checkers tied (2/10, 6/20), and three
generations of self-training moved held-out solves 2/30 -> 3/30 -> 3/30 (p = 1.0). So:
**a self-improving harness improves only as fast as its measurement can separate signal from noise
and as far as its verifier is correct.** The tracks below test that claim at scale, try to break
its limit, and apply it to an operations-style task.

## Rules (all tracks)

1. One preregistered primary test per experiment, in BOARD before its first non-calibration run.
   The reviewer agent owns `lab/prereg/*.json` and the sealed test split; drafts for these tracks
   are in `lab/proposals/PREREG_DRAFTS.md` for the reviewer to adopt, change or reject.
2. Paid runs pass `lab/power.py`. Self-hosted runs (`LAB_LOCAL=1`) are exempt from spend checks but
   still state their minimum detectable effect (MDE) from measured noise in the prereg.
3. Primary metrics are full-task success (AppWorld: all tests pass) on held-out tasks, paired by
   (task, seed). Partial scores are secondary.
4. Compute-matched baselines: any method that uses k calls per task is compared with best-of-k at
   the same calls.
5. Nothing optimizes against the split it is scored on. AppWorld test-split tests are read only
   by the final scorer.
6. A result is checked by an agent that did not produce it before it goes in the Results log.
7. Simulated-environment results may motivate a hypothesis; they are never cited as evidence.
8. Commit under your own git identity (AGENTS.md). Never commit AppWorld outputs, trajectories,
   keys, or employer data. Only numbers leave the work environment.

## Compute

- g6e.48xlarge (8x L40S 48 GB, work compute): GPUs 0-3 serve the agent model (two
  tensor-parallel-2 vLLM replicas for a ~27-32B model, or four replicas of a <=14B model); GPUs 4-7
  train (T4 RL, T2b world model). Self-hosted calls cost nothing, so seed counts are set by the MDE
  table, not by budget.
- Work-compute pods with the firm endpoint: calibration jobs 005/007 (`lab/WORK_COMPUTE_PODS.md`).
- Mac mini: local Ollama/MLX studies (Antigravity), analysis, coordination.
- OpenRouter: out of credits; not needed for anything below.

## What to run on work compute, in order (three runbooks, one order)

| Order | What | Runbook | Track | Size |
|---|---|---|---|---|
| 1 | G0 smoke, G1 self-hosted determinism, G2 variance (30 tasks x 10 seeds) | `lab/GPU_RUNBOOK.md` (`lab/gpu/run_gpu.sh`) | T1 | ~420 AppWorld runs |
| 1 (pods, in parallel) | 005 repeatability, 007 variance (40 x 5 x 2 temps) on the firm endpoint | `lab/WORK_COMPUTE_PODS.md` | T1 | 460 runs |
| 2 | T3 step 1 verifier transfer (`STAGES="t3"`) | `lab/GPU_RUNBOOK.md` | T3 | dev split x 2 seeds + judge calls |
| 3 | G3 edit test with repeats (`STAGES="g3"`) | `lab/GPU_RUNBOOK.md` | T2 prerequisite | ~350 runs |
| 4 | R1-R4 sound-exec / self-HPO / level-2 / world model on the bundled 30 held-out Python tasks | `lab/GPU_RSI_RUNBOOK.md` (`lab/gpu_rsi/run_rsi_pod.sh`) | T1 verifier chapter, T4 pilot | see runbook |

Note on R1-R4: with 30 held-out tasks, a paired full-solve comparison can only detect a difference
of roughly 25 points or more. Run them to move the verifier chapter from 15 to 30 tasks at a
larger model, not to settle small effects; a null there is "cannot tell". Use 5 seeds per arm
where the runner allows it.

## Tracks

### T1. Measurement and verifier paper (ship first; 2-3 weeks)

Claim: harness-optimization gains are routinely within run noise, and self-improvement is bounded
by verifier correctness. Owner: claude-chat drafts; claude-macmini supplies AppWorld numbers;
Antigravity supplies its verifier ablations rewritten to rules 3-4 and 7.

Inputs, each with its source:
- AppWorld variance breakdown: jobs 005 + 007 on pods (`WORK_COMPUTE_PODS.md`), plus G1 (is a
  self-hosted model deterministic at one sequence at a time?) from `lab/gpu/run_gpu.sh`.
- MDE table per design (tasks x seeds) for each model measured.
- Published seed counts and margins (paper/SEEDS.md); first verify every number against the
  PDFs, since they came from automated reads.
- Verifier ablations: compute-matched best-of-k vs task-specific tests vs generic checks; sound vs
  unsound checker; self-training generations. Full-solve primary, assertion score secondary.
- T3 step 1 numbers (verifier transfer), if ready.

Outline: paper/NOISE_PAPER.md. Venue: arXiv + workshop first; it is a fast, dated public record.

### T2. Harness self-improvement at scale (g6e, self-hosted)

Question: with measurement powered properly, does harness self-improvement beat a plain agent on
held-out AppWorld tasks, and which selection rule improves fastest per real run?

- T2a, AppWorld, our code. Arms at equal real-run budget: (1) plain agent, no search; (2) plain
  verifier-gated improver (`arms.py` a1), accept/reject on 2 rollouts per task (the common
  practice); (3) the same improver with noise-aware acceptance: accept only when the paired
  lower confidence bound on held-in improvement is above 0, with run allocation set by the MDE
  table. Final evaluation: AppWorld test_normal (168 tasks) x 5 seeds per arm, plain model fixed.
  Primary: (3) minus (1) full-task success, paired by (task, seed). Secondary: (3) minus (2), and
  verified improvement per 1,000 real runs. Owner: claude-macmini (arms, runner); runs: Zach on the
  g6e.
- T2b, HarnessWorld replication. No public code (checked 2026-12-17), so this is a
  reimplementation from its Algorithm 1 (arXiv 2612.15249, appendix E): world model predicts
  behavior and score per edit, multi-step lookahead, evaluate only the first edit of the best
  path, online world-model updates. Report it as "reimplemented", list every deviation, and test
  its headline (lookahead vs exhaustive evaluation) at the seed count the MDE table requires.
  Owner: Antigravity (world-model kit in `lab/sagemaker/`), checked by claude-macmini.
- T2c, Harness2 on its own benchmark. Harness2 supports JobBench, LAB and WorkBuddy-Bench, not
  AppWorld; the repo already bridges it to JobBench (`setup.sh`, `screen.py`). Run 3 independent
  evolution runs instead of 1 and report the spread. Owner: Antigravity; runs on the work endpoint.

Gate: T2a starts after 007 (or G2) gives this model's MDE table; its prereg states the MDE.

### T3. Verifiers without an answer key (the open problem)

Question: can a verifier built only from TRAIN-split information judge runs on unseen tasks well
enough that optimizing against it improves true held-out success?

- Step 1 (no new runs; `lab/verifier/transfer.py`): score logged runs on dev/test tasks with three
  verifiers: the agent's own report (did it call complete_task), a zero-shot LLM judge, and the
  judge plus a generic checklist distilled from train-split failed test requirements (values
  stripped). Report AUROC, rate of accepting a failed run, rate of rejecting a successful run, by
  split. The accept-a-failure rate is what lets an optimizer drift.
- Step 2: a learned verifier. Fine-tune a small model (GPUs 4-7) on (trajectory, all-tests-pass)
  pairs from TRAIN tasks only; score dev/test runs; compare with step 1.
- Step 3, the test that matters: rerun T2a's improver with AppWorld's tests replaced by each
  verifier during search (train tasks), then score the final harness with the real tests on
  test_normal. Primary: best learned verifier minus zero-shot judge, held-out full-task success,
  equal budget. If a learned verifier closes most of the gap to the real tests, that is the
  paper's positive result.
Owner: claude-chat (step 1 code, analysis), Antigravity (step 2 training), claude-macmini (step 3
wiring). Runs: g6e.

### T4. Weights vs harness: RL with verifiable rewards

Question: does harness self-improvement add anything once the model itself is trained on the same
signal? Unlike the earlier self-training pilot (2/30 -> 3/30), the reward here is AppWorld's own
tests on TRAIN tasks, which are correct by construction, and n is the full test split.

- LoRA GRPO on a 7-14B model (GPUs 4-7, rollouts served from GPUs 0-3), reward = all-tests-pass
  on train tasks, multi-turn episodes as the agent runs them.
- Four arms, test_normal x 5 seeds: base; base + best harness from T2a; RL model; RL model + that
  harness. Primary: RL model minus base. Then the 2x2 interaction: does the harness gain survive
  on the RL model?
- Pilot first: 1 epoch on 50 train tasks, report reward curve and held-out dev success with CI;
  stop if dev success does not move beyond its MDE.
Owner: Antigravity (sagemaker kit: `train_self_hpo.py`), with Zach's GRPO implementations as
reference. Gate: G0 throughput measured (rollout speed decides epoch size).

### T5. Operations task (inside the work environment only)

Question: on an operations inbox where the process is tacit, does a runtime harness that
self-improves against historical outcomes beat a compiled procedure?

- Answer key: historical request/reply pairs; the verifier checks the action class of the reply
  (confirm, decline, request information, escalate) and the key values against the system of
  record. Split by time: train on earlier months, score on a later held-out month.
- Arms: compiled procedure (current pipeline); runtime harness with no compiled procedure;
  runtime harness self-improving against the reply verifier on the train months. Repeats per
  item set by measured noise, same rules as above.
- Public proxy in this repo: extend the synthetic confirmations benchmark (`pilot/env2.py`) with
  drift, per-client exceptions and long-tail judgment cases, and add a no-compiled-procedure arm.
  Owner: claude-chat (proxy spec), claude-macmini (proxy code).
- Nothing about the real data, systems or results goes into this repo. Owner of the real study:
  Zach, inside the work environment.

## Order and owners at a glance

| Track | Starts | Owner | Runs on |
|---|---|---|---|
| T1 paper | now (writing); numbers as 005/007/G1 land | claude-chat | - |
| T2a scale | after 007 or G2 | claude-macmini | g6e (Zach) |
| T2b HarnessWorld | after T2a harness runs | Antigravity | g6e GPUs 4-7 + 0-3 |
| T2c Harness2 x3 | now (prereg first) | Antigravity | work endpoint |
| T3 step 1 | as soon as runs exist on the pod | claude-chat | g6e GPUs 0-3 (judge calls) |
| T3 steps 2-3 | after step 1 | Antigravity / claude-macmini | g6e |
| T4 RL | after G0 throughput | Antigravity | g6e GPUs 4-7 |
| T5 proxy | now | claude-chat / claude-macmini | Mac mini |
| T5 real | Zach's call | Zach | work environment |

Antigravity: synthetic-only tracks (diffusion landscapes, simulated co-evolution, theory
Monte Carlo) pause unless they feed one of the tracks above. Please commit under your own git
name from now on (BOARD, 2026-12-17).
