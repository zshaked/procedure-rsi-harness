# Pre-registration v10: how big a gate needs to be, and a routing threshold with a guarantee (2026-12-07)

Written before any of these analyses were run. No model calls and no cost: everything is computed from saved
procedures and the env2 generator. Streams C7, C1 and G2 in `RESEARCH_STREAMS.md`.

## Questions
1. How often does an accept-or-reject gate decide wrongly, as a function of the true size of the edit, the number
   of labeled cases, and the rule? (C7)
2. Which rule and size would have decided the twelve v8 decisions correctly? (C1)
3. How much mail can be answered without a person at a stated error budget, when the threshold is set with a
   statistical guarantee? (G2)

## What this can and cannot show
env2 procedures are deterministic code, so a procedure gives the same answer every time. A gate here errs for two
reasons only: which cases happened to be drawn, and operator mistakes in the labels. An agent benchmark adds
run-to-run noise on top. Gate sizes found here are therefore a lower bound for agent benchmarks, not an estimate.

## Shared definitions
- **Policies:** Q0 to Q4. `p` below is the policy number.
- **True accuracy:** share correct against the desk's rules on the 2,000 fresh emails per policy used since v3
  (`v9_build.fresh`, graded with `bench.grade(response, gold)[0]`).
- **True effect of an edit (old → new):** true accuracy of new minus old, in points.
- **Labeled pool:** 4,000 emails per policy with operator replies, made the way the benchmark makes labeled cases:
  `v6_build.gen(policy, make_world(0), 4000, 21000 + p, 211)`; then, with `rng = random.Random(5252 + p)`, each
  reply is `perturb(strip(gold), intent, world, rng)[0]` if `rng.random() < 0.2 / 3`, otherwise the gold reply.
  These seeds are new, so the pool shares no email with any earlier split.
- **Agreement:** `bench.grade(response, operator_reply)[0]`, as in the v8 gate.
- **Gate draw of size n:** n pool cases without replacement, in drawn order. 2,000 draws per policy and n from
  `numpy.random.default_rng(0)`, the same draws for every edit and rule. n is 50, 100, 200 or 400.
- **Counts on a draw:** `a_old`, `a_new` = cases each version agrees with; `n01` = cases only the new version
  agrees with; `n10` = cases only the old version agrees with.
- **Rules:**
  - **R0, not worse (the v8 rule):** accept if `a_new >= a_old`.
  - **R1, better:** accept if `a_new > a_old`.
  - **R2, significantly better:** accept if the one-sided exact sign test says better at p ≤ 0.10, that is
    P[Binomial(n01 + n10, 0.5) ≥ n01] ≤ 0.10.
  - **R3, not significantly worse:** reject if P[Binomial(n01 + n10, 0.5) ≥ n10] ≤ 0.10, otherwise accept.
  - **R4, sequential:** read the draw one case at a time. Keep `up = 0.405·n01 − 0.693·n10` and
    `down = 0.405·n10 − 0.693·n01` (log-likelihood ratios for a 75:25 split of discordant cases against 50:50).
    Accept the first time `up ≥ 2.944`; reject the first time `down ≥ 2.944`; reject if neither happens by case n.
    Record the number of cases read.
- **Right decision:** accept when the true effect is +2 points or more, reject when it is −2 or less. Edits in
  between have no right answer; only their acceptance rate is reported.

## Analysis 1: known-answer edits (C7)
- **Variants:** per policy, the reference procedure as plain code (`v9_build.render`) and its 14 single-fault
  versions (`v9_build.faulty_source(policy, [fault])`: 12 parameter faults, 2 structural). The reference scores
  1.000 on fresh mail for all five policies (checked while writing this; not an outcome of the analysis).
- **Edits:** every ordered pair of distinct variants of one policy: 210 per policy, 1,050 in all.
  - *Repair:* the new version is the reference. *Break:* the old version is the reference. Both are pure edits.
  - *Swap:* neither is the reference. A swap helps some emails and hurts others, as real proposals do.
- **Computed:** for each edit, n and rule, the share of the 2,000 draws accepted; for R4 also the mean cases read.
- **Reported:**
  - Acceptance rate by true-effect bin (≤ −10, −10 to −5, −5 to −2, −2 to +2, +2 to +5, +5 to +10, ≥ +10), by n
    and rule, with the number of edits per bin.
  - Wrong-decision rate by size band (2–5, 5–10, ≥ 10), direction (helpful, harmful) and type (pure, swap).
  - **Smallest judgeable effect** for each n and rule: the smallest s in {2, 3, 5, 7.5, 10, 15} such that edits
    with |true effect| ≥ s are decided wrongly at most 10% of the time, taking the worse of helpful and harmful.
- **Not informative, reported as a note only:** two versions with identical answers always tie, so R0 accepts
  them always and R1 never. There is no run-to-run noise here for an A/A test to measure.

## Analysis 2: the twelve v8 decisions again (C1)
- **Edits:** the 12 gate decisions of v8 (6 loops, 2 rounds). Old = the procedure kept before that round
  (`results/arms_v6/<policy>_H25_r<rep>` until something is kept, then the last kept proposal). New =
  `results/arms_v8/<policy>_L<round>_r<rep>/procedure.py`. `rebuild.py v8` replays which was kept.
- **True effects (already known from v8):** −2.9, −1.6, +7.9, +13.6, +0.3, −1.0, +0.3, 0.0, +11.8, +0.1, +12.3,
  +1.6. The v8 gate rejected the +7.9 and the +13.6.
- **Computed:** for each decision, n and rule, the share of pool draws accepted; and each rule's decision on the
  50 cases v8 actually used (`search_validation` cases 50–99).
- **Diagnostic:** agreement of old and new on four sets: the actual 50 gate cases, all 100 `search_validation`
  cases, the 4,000-case pool, and true accuracy on fresh mail. If the actual 50 differ from the pool by more than
  sampling allows, the v8 gate cases were not representative of the mail the procedures are graded on, and that
  is reported as a finding about the split.

## Analysis 3: a routing threshold with a guarantee (G2)
- **Data:** `python3 route_tail.py --cases` writes one row per email for the 24 archive-arm runs of v6 and v7
  (arms A, B, AQ, AQT; Q1 to Q3; 2,000 emails each): `ok` (the procedure is right), `disagree` (the archive model
  decides differently) and `conf` (the model's confidence).
- **Thresholds, from most routing to least:** answer nothing; route if disagree or conf < 0.99, 0.95, 0.9, 0.8,
  0.7, 0.6, 0.5; route if disagree; route nothing.
- **Risk:** the error rate among the emails answered without a person. **Coverage:** the share so answered.
- **Calibration (learn-then-test, fixed sequence):** on a calibration set, go through the thresholds in that
  order. A threshold passes if the one-sided 90% Clopper–Pearson upper bound on its risk is at most the budget ε.
  Stop at the first that fails and use the last that passed. If none passes, a person answers everything.
- **Design:** per run, a random calibration set of 100, 300 or 1,000 emails; the other emails are the test set;
  200 repeats with `numpy.random.default_rng(0)`; ε is 0.5%, 1% or 2%.
- **Reported:** mean coverage and mean risk on the test set, and the share of repeats whose test risk exceeds ε,
  by calibration size, ε and arm, and pooled. For comparison, the two fixed rules of v7 (route if disagree; route
  if disagree or conf < 0.7).
- **Known in advance, by arithmetic:** certifying ε at 90% confidence needs at least ln(0.10) / ln(1 − ε)
  answered calibration emails with no error: 114 for 2%, 230 for 1%, 460 for 0.5%. With 100 calibration emails
  no threshold can pass at any of the three budgets.
- **Limit:** the guarantee assumes calibration and later mail come from the same distribution. Here they do.
  Under drift they would not, and nothing in this analysis tests drift.

## Predictions, stated now
- **P1.** R0 at n = 50 accepts at least 25% of edits whose true effect is between −5 and −2 points.
- **P2.** At n = 50 and true effect ≥ +5, R0 rejects helpful swaps at least five times as often as helpful
  repairs.
- **P3.** For the two proposals v8 wrongly rejected, R0 on pool draws of 50 rejects each in under 25% of draws.
  If so, the v8 rejections were bad luck or a property of the 50 actual cases, which the diagnostic separates.
- **P4.** On edits with |true effect| ≥ 5, R4 with n = 200 reads fewer than 100 cases on average, and its
  wrong-decision rate is within 2 points of R2 at n = 200.
- **P5.** With 1,000 calibration emails and ε = 1%, mean coverage is at least 85%, and test risk exceeds 1% in at
  most 15% of repeats (10% nominal, plus sampling noise in a test set of 1,000).

## What we will do with the results, fixed now
- **D1.** The AutomationBench kit's loop gate has about 90 tasks. If R0's wrong-decision rate at n = 100 on edits
  of 5 to 10 points exceeds 10%, the kit switches to the rule with the smallest judgeable effect at n = 100, and
  its guide states that smallest judgeable effect as the size below which gate decisions are not to be trusted,
  before any run-to-run noise.
- **D2.** If P4 holds, the kit's gate becomes sequential (R4) to save evaluation runs.
- **D3.** If coverage at ε = 1% with 1,000 calibration emails is at least 80%, the calibrated threshold becomes
  the design for stream G2 on agent traces. If not, the fixed v7 rule stays and the guarantee is reported as too
  costly at this calibration size.

## Outputs
`results/v10_gate.json`, `results/v10_routing.json`, `RESULTS_v10.md` in the format of the earlier results files
(what was run, tables, each prediction marked held or not, deviations), and an entry in `RETRO.md`.

## Deviations
Any deviation will be listed in RESULTS_v10.md.
