# Results v10: gate size, accept rules, routing with a guarantee (run 2026-12-14)

Pre-registered in `PREREG_v10.md` (2026-12-07). No model calls. Code: `v10_analysis.py` (pre-registered
analyses), `v10_routing_skip.py` (exploratory, §4). Outputs: `results/v10_gate.json`, `results/v10_routing.json`,
`results/v10_routing_skip.json`.

Environment check first: `rebuild.py --check` reproduced every committed result (v6 25/25, v7 12/12, v8 24/24
and gate counts, v9 6/6), and `route_tail.py --cases` left `route_tail.json` unchanged. The reference procedure
scores 1.000 on fresh mail for all five policies, as stated in the pre-registration. All twelve v8 true effects
and all twelve v8 gate counts were recomputed exactly.

## 1. Analysis 1: known-answer edits (C7)

1,050 edits (70 repairs, 70 breaks, 910 swaps) × n ∈ {50, 100, 200, 400} × 2,000 draws.

**R0 (the v8 rule, accept if not worse) acceptance rate by true effect (points):**

| n | ≤ −10 | −10..−5 | −5..−2 | −2..+2 | +2..+5 | +5..+10 | ≥ +10 |
|---|---|---|---|---|---|---|---|
| 50 | 0.02 | 0.08 | 0.29 | 0.72 | 0.91 | 0.97 | 0.99 |
| 100 | 0.00 | 0.02 | 0.15 | 0.64 | 0.94 | 0.99 | 1.00 |
| 200 | 0.00 | 0.01 | 0.06 | 0.58 | 0.96 | 1.00 | 1.00 |
| 400 | 0.00 | 0.00 | 0.02 | 0.54 | 0.98 | 1.00 | 1.00 |
| edits | 126 | 57 | 125 | 432 | 127 | 56 | 127 |

**Smallest judgeable effect** (pre-registered definition: worse of helpful and harmful wrong-decision rates,
averaged over all edits with |effect| ≥ s, at most 10%):

| n | R0 | R1 | R2 | R3 | R4 |
|---|---|---|---|---|---|
| 50 | 3 | 3 | 15 | 15 | > 15 |
| 100 | 2 | 2 | 7.5 | 7.5 | 15 |
| 200 | 2 | 2 | 3 | 3 | 5 |
| 400 | 2 | 2 | 2 | 2 | 3 |

Read this table with the band table in `v10_gate.json`. The pre-registered average over "all edits ≥ s" is
dominated by large edits and hides the 2–5 band: at n = 50, R0 wrongly accepts **31% of harmful swaps** of 2–5
points and wrongly rejects 10% of helpful ones. Swaps (edits that help some emails and hurt others, like real
proposals) are always harder to judge than pure repairs or breaks.

The significance rules (R2, R3) and the sequential rule (R4) are conservative in one direction: almost no
harmful edit is accepted, but at n = 50 R2 rejects 91% of helpful 2–5 point edits and 57% of helpful 5–10 point
edits.

## 2. Analysis 2: the twelve v8 decisions (C1)

| Policy, rep, round | True effect | v8 gate (old → new of 50) | R0 accept rate on pool draws of 50 | Actual 50: new − old | Pool draws with a diff ≤ actual |
|---|---|---|---|---|---|
| Q1 r2 k1 | **+7.9** | 38 → 36, rejected | 0.83 | −2 | 11.3% |
| Q1 r2 k2 | **+13.6** | 38 → 37, rejected | 0.93 | −1 | 7.3% |
| Q3 r1 k1 | +11.9 | 36 → 40, kept | 0.995 | +4 | — |
| Q3 r2 k1 | +12.4 | 34 → 40, kept | 0.998 | +6 | — |
| the other eight | −2.9 to +1.6 | | | | |

On the 4,000-email pool, the two wrongly rejected proposals agree with operators more than the procedure they
would have replaced (0.772 vs 0.718, and 0.809 vs 0.718). The actual 50 gate cases fell in the bottom 11% and 7%
of what 50 pool cases give. That is unlucky but within sampling: the v8 split was not unrepresentative.

On the actual 50 cases, R1, R2 and R4 would also have rejected both, and R3 (not significantly worse) is the
only rule that accepts them. R3 also accepts every harmful edit in v8 (−2.9, −1.6, −1.0), so it fixes the error
by being permissive, not by being better.

## 3. Analysis 3: routing with a guarantee (G2)

**As pre-registered, the calibrated threshold answered nothing at ε = 0.5% and 1%, at every calibration size.**
Only ε = 2% with 1,000 calibration emails certified anything (coverage 95.5%, test risk 0.67%, exceeded ε in
0.2% of repeats).

Why: the fixed sequence starts at the most cautious threshold (route if disagree or confidence < 0.99), which
answers only about 15% of mail, so about 148 of 1,000 calibration emails. Certifying 1% needs at least 230 answered
emails with no error (the pre-registration's own arithmetic). The first test cannot pass, so the sequence stops
before reaching the thresholds that could.

Fixed v7 rules on all 48,000 emails, for comparison: route if disagree, coverage 96.4%, risk 0.52%; route if
disagree or confidence < 0.7, coverage 88.3%, risk 0.13%.

## 4. Exploratory (not pre-registered): skip untestable thresholds

Same data and repeats, but a threshold whose answered calibration count is below the zero-error minimum is
skipped instead of ending the sequence. The skip depends only on which emails a threshold answers, not on
whether they are right.

| Calibration | ε | Coverage | Mean test risk | Repeats over ε |
|---|---|---|---|---|
| 300 | 1% | 73.9% | 0.20% | 1.5% |
| 1,000 | 0.5% | 71.2% | 0.11% | 4.2% |
| 1,000 | 1% | **93.4%** | 0.37% | 2.8% |
| 1,000 | 2% | 97.1% | 0.69% | 0.2% |

This needs its own pre-registration before it is used as a design.

## 5. Predictions

| | Prediction | Observed | Held? |
|---|---|---|---|
| P1 | R0 at n = 50 accepts ≥ 25% of edits between −5 and −2 | 29.1% | **Held** |
| P2 | At n = 50 and effect ≥ +5, R0 rejects helpful swaps ≥ 5× as often as helpful repairs | 1.70% vs 0.07% (26×) | **Held** |
| P3 | R0 on pool draws of 50 rejects each wrongly rejected v8 proposal in < 25% of draws | 16.9% and 7.3% | **Held**. The v8 rejections were bad luck on a representative split |
| P4 | R4 at n = 200 reads < 100 cases on |effect| ≥ 5, wrong rate within 2 pts of R2 | 84.7 cases read; wrong 3.37% vs 1.28% (2.09 pts) | **Not held**, by 0.09 points |
| P5 | Calibration 1,000, ε = 1%: coverage ≥ 85%, over-ε ≤ 15% | Coverage 0% | **Not held** (sequence design, §3) |

## 6. Decisions (as fixed in the pre-registration)

- **D1.** R0 at n = 100 on edits of 5–10 points: wrong 1.4% (helpful swaps) and 2.6% (harmful swaps), under 10%.
  The kit keeps R0. Its guide should still state that at about 90 tasks, harmful swaps of 2–5 points are
  accepted about 16% of the time at n = 100, before any run-to-run noise.
- **D2.** P4 did not hold. The kit gate stays fixed-size.
- **D3.** Coverage at ε = 1% with 1,000 calibration emails was 0%, under 80%. The fixed v7 rule stays. The
  exploratory skip rule reached 93.4% and is the candidate for a follow-up pre-registration.

## 7. Deviations

- Gate draws: one `numpy.random.default_rng(0)` generator, used in the order policy (Q0–Q4), then n (50, 100,
  200, 400), then 2,000 draws of `rng.choice(4000, n, replace=False)`. The pre-registration did not fix this
  order.
- Routing repeats: the same 200 calibration/test splits are used for all three ε values.
- Smallest judgeable effect: wrong-decision rate is the mean of per-edit rates, which the pre-registration did
  not specify. The band table is given to show what the average hides.
- §4 is exploratory and was added after the §3 result was seen.

## 8. Limits

env2 procedures are deterministic. These are lower bounds for agent benchmarks, which add run-to-run noise.
