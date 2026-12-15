# Pre-registration v9: planted faults, repair, and transfer (2026-12-01)

Written after the fault screen (no model calls) and before any repair run.

## Question
If we take a procedure that is known to work, break it on purpose, and have the proposer repair it, does the
repair skill carry over to procedures that failed naturally? This is the "add noise to a working harness and learn to
fix it" idea, tested at prompt level (no fine-tuning).

## Setup
- **Environment:** env2, as in v6–v8. Haiku as the proposer (`Agent model: haiku`), with the same common
  instructions (`prompts/v4_common.txt`). Each run gets the same 25 histories and the same 50-case feedback pool as a
  v8 loop round. Graded on the same 2,000 fresh emails per policy.
- **Known-good procedure:** `ref_procedure2.py`, rendered per policy as plain code by `v9_build.py`. It scores 1.000
  on fresh mail for Q0, Q2 and Q4.
- **Source policies:** Q0, Q2, Q4. **Target policies:** Q1, Q3, which are never used as sources.

## Part A: repair planted faults (9 runs)
- **Faults:** one policy rule replaced with a plausible wrong alternative. The screen is in `/home/claude/v9/screen.json`.
- **Selection rule (fixed in `choose()`):**
  - Eligible: fresh drop ≥ 2 points and ≥ 2 more feedback failures than the reference.
  - Single-fault sandboxes: per policy, the two eligible faults with the most extra feedback failures, restricted to rule kinds not already used by another policy.
  - Three-fault sandbox: the top three eligible faults.
- **Resulting faults:**
  - Q0: min_level, pending_min; triple = those two + non_bday.
  - Q2: domain_rule, non_bday; triple = domain_rule, min_level, non_bday.
  - Q4: missing_asof, implicit_account; triple = min_level, domain_rule, non_bday.
- **Prompt:** the v8 loop prompt, plus a request to write CHANGE.md (`prompts/v9_A.txt`).
- **Metric:** *restored* = share of the fresh emails broken by the planted fault that the repaired procedure gets right. Also *new breaks*: emails it now gets wrong that the faulty version got right.
- **Reading:** repair works if mean restored ≥ 0.80 on the six single-fault runs.

## Part C: can the fault be located without a model? (no model calls)
- **Method:** Ochiai spectrum-based fault localization over the 75 labeled cases a proposer sees (25 histories + 50 feedback, with real operator mistakes).
- **Reading:** works if the planted fault's line ranks in the top 3 on at least 4 of the 6 single-fault sandboxes.

## Part B: transfer to natural failures (12 runs)
- **Starting points:** the v6 25-case procedures for Q1 and Q3, replicates 1 and 2. These are real procedures with real mistakes.
- **Arms:** three per starting point.
  - **C** (control): the plain v8 loop round, with the same prompt and feedback as Part A.
  - **X** (worked examples): as C, plus `repair_examples.md`. It holds every Part A repair with restored ≥ 0.80: the repairer's CHANGE.md and its diff, labelled as coming from other desks with different rules.
  - **K** (rule kinds only): as C, plus `rule_kinds.md`, which lists the same rule kinds as X with no repair episodes. This separates "learned how to repair" from "was told which rules to suspect".
- **Primary metric:** fresh accuracy after the run.
- **Reading, fixed now:**
  - **Something here:** mean X − C ≥ +3 points, X > C on at least 3 of the 4 pairs, and mean X − K ≥ +2 points.
  - **Only a hint effect:** X − C ≥ +3 but X − K < +2.
  - **Not shown:** anything else.
- **Caveat:** with 4 pairs this is a screen, not a confirmation. A positive result would need a larger rerun before it goes in a paper.

## Deviations
Any deviation will be listed in RESULTS_v9.md.
