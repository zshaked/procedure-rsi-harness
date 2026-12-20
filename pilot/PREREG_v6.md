# Pre-registration — v6: does the proposer use the archive, and a reviewer? (2026-11-22)

Written before any v6 run. Offline tests (`RESULTS_v5_offline.md`) found that a small model trained on
archived operator replies is a good reviewer of a procedure. v6 asks whether the LLM that writes the
procedure benefits.

## Arms (built by `v6_build.py`, prompts in `prompts/v6_*.txt`, run rules in `prompts/v4_common.txt`)

| Arm | Past cases | Operator questions | Extra |
|---|---|---|---|
| H25 | 25 | 0 | — |
| C | 25 | 15 | the v4 "default" protocol |
| A | 1,600 | 0 | 2,000 unlabeled requests |
| B | 1,600 | 0 | as A, plus `reviewer.py`: where a model trained on the archive disagrees with the current procedure |

Model: Haiku (`Agent model: haiku`), chosen because the benchmark is near ceiling for Sonnet (0.967 in v4).
Policies Q1, Q2, Q3. Two runs per arm and policy (r1, r2): 24 runs, in two stages of 12. One smoke run on Q4
first (not counted).

## Outcome

Fresh accuracy on the same 2,000 emails per policy as v3/v4 (`bench2.evaluate`). Secondary: decision-only
accuracy, and accuracy averaged by hidden rule (each rule counts equally).

## Readings fixed in advance

- **Archive helps the proposer** if A − H25 is at least +5 points on average and positive in all three policies.
- **Archive replaces operator questions** if A is within 1 point of C or above it on average.
- **Reviewer adds to the archive** if B − A is at least +2 points on average and not negative in any policy.
  Anything less is reported as "no evidence": six runs per arm resolve only gaps of several points.
- **Smaller model gives headroom** if C on Haiku is at least 3 points below Sonnet's 0.967 (October; different
  date, so indicative only).

## Rules

- A run that breaks a hard rule, or leaves no importable `procedure.py`, is replaced once by a fresh replicate.
  A second failure is reported as a failure.
- Stage 2 runs only if at most 3 of 12 stage-1 runs are invalid.
- All runs are reported. No arm is added or dropped after seeing results; anything else is labelled exploratory.
