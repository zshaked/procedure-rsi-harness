# Pre-registration — v7: does operator time fix the tail the archive leaves? (2026-11-22)

Written before any v7 run. v6 found that 1,600 archived replies take a Haiku-written procedure to 0.979 on fresh
mail with no operator, but accuracy averaged by hidden rule stays at 0.91: rules with few archived examples are
still missed. Offline, operator questions aimed where the archive model is least sure were worth about three
random ones (`RESULTS_v5_offline.md`, section 5.4). v7 tests this with the LLM that writes the procedure.

## Arms (built by `v7_build.py`, prompts in `prompts/v7_*.txt`, run rules in `prompts/v4_common.txt`)

| Arm | Past cases | Operator questions | Extra |
|---|---|---|---|
| AQ | 1,600 | 15 | the operator can be asked about any archived or unlabeled case |
| AQT | 1,600 | 15 | as AQ, plus `uncertain.py`: the unlabeled requests on which a model trained on the archive is least sure |

Controls are v6 arms A and B (1,600 past cases, no operator), run earlier the same day with the same model and
the same archive. They are not re-run. Model: Haiku. Policies Q1, Q2, Q3; two runs each: 12 new runs.
The operator is the v4/v6 one (5% wrong, same schedule); its backend is `oracle_backend3.py`.

## Outcome

Primary: accuracy averaged by hidden rule on the 2,000 fresh emails (overall accuracy is near ceiling in the
archive arms). Secondary: overall fresh accuracy. Also reported: which hidden rules the questions landed on, how
many questions exposed a mistake, and the misses by rule.

## Readings fixed in advance

- **Questions fix the tail** if AQ is at least 3 points above A on by-rule accuracy on average, above it in at
  least two of three policies, and not below it on overall accuracy.
- **The list helps aim the questions** if AQT is at least 2 points above AQ on by-rule accuracy on average and not
  below it in any policy.
- Anything less is reported as "no evidence". Six runs per arm resolve only gaps of several points, and by-rule
  accuracy varied a lot between v6 runs (0.82 to 1.00).

## Rules

As v6. Runs are launched from an empty working directory. A blocked attempt to display a forbidden file is
recorded and the run is kept (as decided in v6); a successful display invalidates the run.
