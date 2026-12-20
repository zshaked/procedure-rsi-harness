# Results — v9: plant faults in a working procedure, repair them, test transfer (2026-12-01)

Pre-registered in `PREREG_v9.md` after the fault screen and before any repair run. 21 Haiku runs, all valid. Graded on
the same 2,000 fresh emails per policy as v3–v8. Build script: `v9_build.py`. Raw scores: `results/v9/scores.json`.

Saved outputs (added 2026-12-07, copied from the run folder `/home/claude/v9`): each run's `procedure.py` and
`CHANGE.md` in `results/arms_v9/`; the screen, plan, localization, scores, worked examples, truth files and
per-run prompts in `results/v9/`. `rebuild.py v9 --check` recreates the sandboxes and reproduces these files.
The exploratory blame analysis below is `v9_blame_return.py`.

## Part A: repairing planted faults (Q0, Q2, Q4)

| Sandbox | Faults | Fresh before | Fresh after | Restored | New breaks |
|---|---|---|---|---|---|
| Q0 1 fault | min_level | 0.782 | 0.977 | 1.000 | 47 |
| Q0 1 fault | pending_min | 0.952 | 0.995 | 1.000 | 11 |
| Q0 3 faults | min_level, pending_min, non_bday | 0.650 | 0.993 | 1.000 | 14 |
| Q2 1 fault | domain_rule | 0.882 | 1.000 | 1.000 | 0 |
| Q2 1 fault | non_bday | 0.857 | 1.000 | 1.000 | 0 |
| Q2 3 faults | domain_rule, min_level, non_bday | 0.696 | 1.000 | 1.000 | 0 |
| Q4 1 fault | missing_asof | 0.951 | 0.976 | 1.000 | 49 |
| Q4 1 fault | implicit_account | 0.964 | 1.000 | 1.000 | 0 |
| Q4 3 faults | min_level, domain_rule, non_bday | 0.658 | 0.988 | 1.000 | 24 |

- **Repair works on planted faults: yes, completely.** 9 of 9 restored every email the fault broke (bar: mean ≥ 0.80).
  Three faults were fixed as easily as one.
- **New breaks came from operator mistakes.** Where runs lost emails, they had turned one wrong operator reply into
  a rule (Q0: no_email_confirm → REQUEST_INFO from one history; Q4: lapsed sender → REQUEST_INFO from one feedback case).
- **Deviation found after the runs: the planted faults left fingerprints.** Rendering a flipped rule left dead code
  behind (the weekend roll-back loop after an unconditional return; a sender domain computed and never used), and
  several repairers said so in their notes. Planted faults were therefore easier to find than natural ones. This is
  the synthetic-vs-real gap that Break-It-Fix-It describes, in a concrete form.

Contrast with natural failures on the same task (Part B controls, same prompt and feedback): 0.814 → 0.875 on
average, not 1.000. Planted faults in an otherwise correct procedure are a much easier problem than a procedure that
is wrong in many small ways at once.

## Part C: locating the fault without a model

Ochiai spectrum-based fault localization over the 75 labeled cases a proposer sees (noisy operator replies).

| Fault | Rank of the faulty line (all executed lines) | Rank, exploratory: return line + its guard only |
|---|---|---|
| min_level | 17 of 104 | 2 of 15 |
| pending_min | 17 of 105 | 1 of 17 |
| domain_rule (missing check) | 24 of 103 | not found |
| non_bday | 1 of 100 | 2 of 19 |
| implicit_account (extra branch) | 2 of 108 | not found |
| missing_asof (extra branch) | 2 of 106 | not found |

- **Pre-registered reading: not shown.** Top 3 on 3 of 6 (bar: 4).
- **Exploratory:** restricting blame to the line that returned the answer and the condition guarding it finds
  wrong-threshold faults (rank 1–2) but not missing checks or added branches. This is the known weakness of
  spectrum-based localization (omission faults), and natural failures here are mostly omissions.

## Part B: transfer to natural failures (Q1, Q3; v6 25-case procedures)

Fresh accuracy after one repair round.

| Start | Before | C (control) | X (worked examples) | K (rule kinds only) |
|---|---|---|---|---|
| Q1 r1 | 0.908 | 0.879 | 0.793 | 0.892 |
| Q1 r2 | 0.738 | 0.876 | 0.883 | 0.865 |
| Q3 r1 | 0.811 | 0.930 | 0.939 | 0.924 |
| Q3 r2 | 0.801 | 0.818 | 0.943 | 0.934 |
| **Mean** | **0.814** | **0.875** | **0.889** | **0.904** |

| Comparison | Mean (points) | Pairs in favour |
|---|---|---|
| X − C | +1.4 | 3 of 4 |
| X − K | −1.4 | 3 of 4 |
| K − C | +2.8 | 2 of 4 |

- **Pre-registered reading: not shown.** X − C is +1.4 against a bar of +3, and X is below K on average.
- **Run-to-run noise is larger than the effect.** The two Q3 controls differ by 11 points on starting procedures that
  were 1 point apart. With 4 pairs, nothing under about 10 points can be told apart.
- **The examples transferred rules, not skill, and some of the rules were wrong here.** Q1 X r1 lost 8.6 points:
  199 misses on `not_entitled` after it adopted an "level 2 with a registered domain is enough to ask for details"
  pattern that matches the source desks, not Q1. A Q3 X run said it read the examples' level-2 and domain rules and
  rejected them because its histories contradicted them; a Q1 X run did not.
- **Telling the proposer which rule kinds to suspect (K) did at least as well as worked examples (X).** Whatever
  helps here is the hint about where to look, not the repair episodes.

## What this means

1. Noise-then-repair produces unlimited, correctly-labeled practice, and the repairer passes it trivially. That is
   the problem: practice this easy teaches nothing the proposer can't already do.
2. The skill did not transfer to natural failures at this scale (+1.4 points, inside the noise), and worked
   examples carried desk-specific rules that hurt one run badly.
3. To be worth another round, the noise would need to (a) leave no fingerprints (generate faults by having a model
   write a procedure from fewer histories, so the faults are real induction errors), and (b) be scored on many more
   pairs. The cheaper finding to keep is K: a short list of rule kinds to suspect is as good as anything else here.

## Deviations
- The fault fingerprints (Part A) were not anticipated in the pre-registration.
- One Part B run (Q3 K r1) created a scheduled reminder despite the instruction not to; it did not affect the run.
