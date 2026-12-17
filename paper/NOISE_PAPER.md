# Paper plan: "Better or just luckier? Measuring gains in agent-harness optimization"

Status: plan, 2026-12-16 (written by a claude.ai chat session with Zach; zero spend). Builds on the
Mac mini agent's BOARD results and power gate (lab/power.py); does not replace its preregistrations.

## Claim

At the sampling settings harness papers typically use (1-3 seeds, provider-default temperature),
run-to-run variance is as large as or larger than the harness gains being reported. We give the
variance decomposition, the minimum detectable effect (MDE) per benchmark and design, a cheaper
allocation method, and one properly powered replication of a published harness gain.

## Evidence already in hand (zero spend, logged data)

- AppWorld variant pilot: 20 variants x 30 tasks, variant spread / shuffled null = 1.37, p = 0.13;
  per-run seed SD 0.25 (BOARD, 2026-12-16).
- Plain GLM-5.3 agent at default temperature, re-analysed from lab_runs/appworld/runs.jsonl
  (24 tasks with repeats, 79 runs, temp0_* tags excluded): per-run SD 0.234; 14 of 24 tasks flip
  success across seeds. Paired MDE (80% power, 5% two-sided, task-effect SD assumed 0, so optimistic):

  | tasks | 1 seed/arm | 3 | 5 | 10 |
  |---|---|---|---|---|
  | 30 | 0.169 | 0.098 | 0.076 | 0.054 |
  | 60 | 0.120 | 0.069 | 0.054 | 0.038 |

  So a typical 1-3 seed comparison on 30 tasks cannot see anything smaller than ~10-17 points.
- Temperature 0: mean |repeat diff| 0.033 vs 0.413 at default on the same tasks (n = 5 tasks with
  repeats; mean score also rises 0.72 -> 0.96, so fewer failures remain for edits to fix).
- JobBench archive: 4/13 paired tasks (31%) have zero score variance and take ~24% of paired spend;
  empirical-Bayes allocation cut estimator MSE 14-19% in offline simulation (meta-rsi reports).

## Contributions and experiments

1. Variance decomposition (task / seed / judge where applicable) on AppWorld, tau2-bench and
   JobBench, two models, default temperature and temperature 0.
   Phase 1 = BOARD jobs 005 + 006 (second model, already preregistered). Do not duplicate.
2. MDE table per benchmark x design, set against effect sizes and seed counts in published harness
   papers (ACE, Meta-Harness, Harness2, HarnessWorld, RRSI). First task, zero spend: extract
   reported seeds and gains from each paper into paper/published_effects.csv.
3. Allocation: drop zero-variance tasks, paired designs, empirical-Bayes seed allocation.
   Offline on logged data first, then one live check reusing Phase 1 runs.
4. Replication: one published gain (candidate: Harness2 from external/harness2, its own code, not a
   reimplementation) re-run at the design the MDE table says is needed. This is the payoff result.

## Rules for running many agents in parallel

- Every paid run goes through lab/power.py: MDE from measured noise must be <= expected effect.
- One frozen evaluation harness and a sealed test split no optimizing agent can read.
- Results are checked by an agent that did not produce them.
- Count the comparisons: when k directions are tested at once, the threshold is alpha / k (or a
  preregistered single primary test per direction), so one lucky arm is not reported as a finding.

## Kill criterion

If on the second model 3 seeds on 30 tasks already detect a 5-point gain (MDE <= 0.05), the premise
fails: write up the measurement and stop.

## Blockers (as of 2026-12-16)

- OpenRouter credits exhausted ($50 total); jobs 005/006 and the six-edit test are waiting on them.
- BOARD open question: unknown pushes as "zach bot" - resolve before approving anything on the work Mac.
- Employer publication pre-clearance: start now (unknown duration).
