# Results — v6: archive depth, operator questions and a reviewer (2026-11-22)

Pre-registered in `PREREG_v6.md` before any run. 24 runs on Haiku (`Agent model: haiku`), two per arm and policy,
plus one smoke run on Q4 that is not counted. Every run produced a valid `procedure.py`. Graded on the same
2,000 fresh emails per policy as v3 and v4.

## Arms

| Arm | Past cases given | Operator questions | Extra |
|---|---|---|---|
| H25 | 25 | 0 | — |
| C | 25 | 15 | the v4 "default" protocol |
| A | 1,600 | 0 | 2,000 unlabeled requests |
| B | 1,600 | 0 | as A, plus `reviewer.py`: where a model trained on the archive disagrees with the current procedure |

## Result

Fresh accuracy, mean of two runs:

| Policy | H25 | C | A | B |
|---|---|---|---|---|
| Q1 | 0.823 | 0.934 | 0.973 | 0.990 |
| Q2 | 0.908 | 0.911 | 0.995 | 0.984 |
| Q3 | 0.806 | 0.935 | 0.967 | 0.965 |
| **Mean** | **0.846** | **0.927** | **0.979** | **0.979** |
| Mean over hidden rules (each rule counts equally) | 0.759 | 0.824 | 0.914 | 0.906 |
| Decision only | 0.860 | 0.940 | 0.984 | 0.985 |

Paired differences (same policy and replicate), in points, with 95% intervals from six pairs:

| Comparison | Difference | Interval | Pairs in favour |
|---|---|---|---|
| A − H25 (archive against 25 cases) | +13.3 | +7.3 to +19.2 | 6 of 6 |
| A − C (archive against 25 cases + 15 questions) | +5.2 | +1.8 to +8.6 | 6 of 6 |
| B − A (reviewer on top of the archive) | +0.1 | −1.5 to +1.7 | 3 of 6 |
| C − H25 (15 questions on top of 25 cases) | +8.1 | −1.1 to +17.3 | 5 of 6 |

## Readings fixed in advance

- **Archive helps the proposer: yes.** +13.3 points, positive in all three policies (bar: +5).
- **Archive replaces operator questions: yes, and more.** A is 5.2 points above C with no operator time.
- **Reviewer adds to the archive: no evidence.** +0.1 points, negative in two of three policies. A gain above
  about 2 points is unlikely. Every A run built its own check against the archive (the harness on 1,600
  histories already shows where the procedure and the operators part ways), so the tool had little left to add.
- **Smaller model gives headroom: partly.** The pre-registration compared against Sonnet's 0.967, which was the
  Q2–Q4 mean; that was my mistake. On the same three policies Sonnet's October score was 0.950. Haiku with the
  same protocol (arm C) scored 0.927, which is 2.3 points lower and under the 3-point bar. Scored by rule the
  room is larger (0.824).

## What it means

1. The pilot fixed every run at 25 past cases. That limit made operator questions look like the main lever.
   With 1,600 archived replies a small model writes a procedure that is 98% right on fresh mail with no
   operator time. The arm means of v3 and v4, with Opus or Sonnet and 15 questions, were 0.950–0.967; on these
   same three policies Sonnet's was 0.950.
2. A reviewer in front of the proposer is not what moves the result. The offline tests
   (`RESULTS_v5_offline.md`) show where a trained reviewer does earn its place: deciding which answers to send
   to a person, and choosing between candidate procedures.
3. What is left is the tail. Archive runs still miss rules with few examples in 1,600 replies: when to report a
   pending settlement (32 of 2,000 emails, missed by all four Q3 runs), the large-position escalation (29 in
   three of four Q3 runs), legal hold, and opt-out in one run. Mean accuracy over rules is 0.91. The offline
   test of operator questions aimed where the archive model is least sure (section 5.4 of the v5 results)
   suggests that is the place to spend operator time. An "archive plus targeted questions" arm has not been run.

## Deviations and limits

- Seven of the twelve C and B runs included `oracle.py` or `reviewer.py` in a bulk `cat` early on. The
  permission layer blocked the command each time and nothing was displayed. The runs were kept. One A run
  printed the first lines of `state.json`, which is inside its sandbox.
- Transcripts cannot be audited in this session. Integrity rests on the run rules, the permission layer, the
  runs' own reports and a string check of their files. Nothing in the repository was modified by a run.
- Stage 1 (r1) was launched while the session's working directory was the repository; stage 2 (r2) from an empty
  directory. Runs in both stages used absolute paths to their sandbox.
- Two runs each created a one-off scheduled reminder by accident. They carry a placeholder message and do nothing.
- Six runs per arm, one model, one day. Small differences (B against A) are not resolved.
- The archive here is clean: every past reply comes with its decision label and fields, the system state can be
  queried as of any date, and the rules never changed. Section 5.3 of the v5 results shows how much a rule change
  inside the archive, a hidden deciding fact or failed extraction costs a model trained on it. None of that was
  tested live.
- Archive runs used about 255,000 model tokens each, against 156,000 (H25) and 187,000 (C). All 25 runs
  together: about 5.4 million Haiku tokens.

## Files

`PREREG_v6.md`, `v6_build.py` (sandboxes), `reviewer_backend.py` (arm B tool), `prompts/v6_*.txt`,
`v6_eval.py`, `v6_report.py`, `results/v6_runs.json`, `results/v6_summary.json`,
`results/arms_v6/<run>/` (each run's `procedure.py` and `NOTES.md`), `results/oracle_logs_v6/`,
`results/reviewer_logs_v6/`.
