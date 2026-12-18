# Preregistration drafts for PROGRAM.md tracks (for the reviewer agent)

Drafted 2026-12-17 by claude-chat. The reviewer agent owns `lab/prereg/*.json`; these are
proposals to adopt, change or reject. MDE values are left as formulas until 007/G2 measure noise
for the model actually used. Shared defaults: alpha 0.05 two-sided, power 0.8, paired by
(task, seed), 95% bootstrap CI over tasks (10,000 resamples), primary metric full-task success.

## T2a: noise-aware vs plain harness improvement (AppWorld)

- Model: the self-hosted model named in BOARD for the g6e, fixed for all arms and the final eval.
- Arms: plain (no search); improver a1 with 2-rollout accept rule; improver a1 with paired-LCB
  accept rule and MDE-based run allocation. Equal real-run budget R per search arm (search and
  acceptance runs count; final evaluation does not). R set after G0 throughput.
- Search on train tasks only. Final: test_normal x 5 seeds per arm with each arm's final harness.
- Primary (one test): noise-aware minus plain, full-task success. Success = CI lower bound > 0.
- Secondary: noise-aware minus 2-rollout improver; verified gain per 1,000 real runs; number of
  accepted edits that hurt on test (accepted-edit regret).
- Stop rule: if the 2-rollout improver accepts edits whose held-in gain is within the MDE more
  than half the time, report that as a finding before the final evaluation.
- MDE at 168 tasks x 5 seeds: (t_.975 + t_.8) * sqrt(2 sigma^2 / 5 / 168), sigma from 007/G2.

## T3 step 1: verifier transfer on logged runs (descriptive, no arm comparison)

- Data: all completed non-dry runs with trajectories; verifiers built from train-split
  information only; scored on dev and test_normal runs.
- Verifiers: self_report, judge (zero-shot), checklist (judge + train-derived generic checklist).
- Readouts: AUROC; accepts-failure rate and rejects-success rate at p >= 0.5; per split.
- Decision for step 3: carry forward any verifier with dev AUROC >= 0.75 and accepts-failure
  rate <= 0.25; if none qualify, step 2 (learned verifier) is required before step 3.

## T3 step 3: optimizing against a non-oracle verifier

- Arms (equal budget, same improver as T2a's noise-aware arm): search scored by (a) real AppWorld
  train tests (oracle upper bound), (b) zero-shot judge, (c) best learned or checklist verifier.
- Final: real tests on test_normal x 5 seeds.
- Primary: (c) minus (b), full-task success. Report (a) minus (c) as the remaining gap.

## T4: RL with verifiable rewards vs harness

- LoRA GRPO, reward = all tests pass on train tasks; pilot 1 epoch on 50 train tasks.
- Pilot gate: dev success (all dev tasks x 3 seeds) moves beyond its MDE; otherwise stop and
  report.
- Main: 2x2 {base, RL} x {no harness, best T2a harness}, test_normal x 5 seeds.
- Primary: RL minus base (no harness). Secondary: interaction (harness gain on RL model minus
  harness gain on base).

## T2c: Harness2 on JobBench, three independent runs

- Same benchmark, executor, subset, k, mode as the Harness2 paper's JobBench setting that fits the
  work endpoint; 3 independent evolution runs (different seeds), each judged by the same judge.
- Readout: mean and SD across runs of the final-vs-initial gain; compare with the single-run gain
  the paper reports. No new method; this measures run-to-run spread of a published method.
