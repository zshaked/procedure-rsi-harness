# Retro log

One entry per trial, written before the next trial's pre-registration. Fields: what we bet on, the bar, the result,
why, the decision, and what the next trial changes because of it. The **Carried forward?** line checks whether
the lesson actually shaped the next trial. Entries for v3–v8 were backfilled on 2026-11-29 from `STATUS.md` and
`pilot/RESULTS_v*.md`; read those files for the numbers' full context.

---

## v3–v4: operator questions vs machinery (by 2026-11-20)
- **Bet:** a checker built first, with search against it, beats simpler uses of the same 15 operator questions.
- **Bar:** pre-registered (`pilot/PREREG_v4.md`).
- **Result:** the questions were worth +9.5 points over histories alone (0.870 → 0.965). The machinery added +0.6 (CI −1.4 to +2.7). A hand-designed question-choice rule scored −1.0 against the model's own choices.
- **Why:** the signal is in the operator answers. A checker that the procedure is searched against agrees with it by construction (200/200), so it is not evidence.
- **Decision:** park the self-improving loop. Withdraw the audit study, which had no literature search behind it.
- **Next changes:** run offline tests on saved runs before any new model calls (v5).
- **Carried forward?** Yes.

## v5 (offline): what can flag a procedure's mistakes without labels? (2026-11-22)
- **Bet:** run disagreement or a model trained on the archive can tell the proposer where it is wrong.
- **Bar:** none (exploratory).
- **Result:**
  - Voting across runs: about +1 point; worse on Q1.
  - Disagreement flags: 3.5% of mail holds 54% of the mistakes, but only when the runs asked operators questions.
  - Mistakes every run shares are invisible to disagreement.
- **Why:** runs built from the same data make the same mistakes.
- **Decision:** test the archive and an archive-trained reviewer live.
- **Next changes:** v6 arms A (archive) and B (archive plus reviewer).
- **Carried forward?** Yes.

## v6: archive depth, questions, reviewer (2026-11-22)
- **Bet:** a 1,600-case archive helps the proposer (bar +5), and a reviewer tool adds to it.
- **Bar:** pre-registered.
- **Result:**
  - Archive vs 25 cases: +13.3 (A − H25).
  - Archive vs 25 cases + 15 questions: +5.2 (A − C).
  - Reviewer on top of the archive: +0.1 (B − A).
  - By-rule accuracy stuck around 0.91.
- **Why:** every archive run built its own check against the archive, so the reviewer had nothing left to add. The remaining errors are rare rules.
- **Decision:** test whether operator questions fix the rare-rule tail.
- **Next changes:** v7 AQ and AQT.
- **Carried forward?** Yes.

## v7: questions on top of the archive (2026-11-22)
- **Bet:** questions fix the tail (bar +3 by rule); an uncertainty list aims them better.
- **Bar:** pre-registered.
- **Result:**
  - AQ − A: +2.7 (CI −2.2 to +7.6). Under the bar.
  - AQT − AQ: −0.9.
  - Side checks: routing 11.7% of mail to a person catches 95% of mistakes (0.999 on the rest). Latent features lose to derived facts (0.72–0.80 vs 0.976).
- **Why:** questions moved errors between rules rather than removing them. Runs used 5–11 of their 15 questions and stopped early. The uncertainty list pointed at what the archive model was unsure about, not where the procedure was wrong.
- **Decision:** go back to the loop the project started from, now that the gains are understood.
- **Next changes:** v8 propose-and-gate loop vs one shot.
- **Carried forward?** Partly. v7 showed that 50-case decisions are noisy. v8 still gated on 50 cases with no noise allowance.

## v8: the improvement loop vs one shot (2026-11-22)
- **Bet:** propose → gate on 50 labeled cases → keep beats giving the same labels up front.
- **Bar:** none (exploratory).
- **Result:** loop 0.888 vs one shot 0.943. One shot was better on every policy, at about half the tokens.
- **Why:**
  - The gate wrongly rejected two Q1 rounds worth +8 and +14 on fresh mail, because gate agreement fell by 1–2 of 50.
  - Per-round feedback was narrow (Q2 had 2 failures to learn from).
  - **(Added in this retro)** Each round saw only the current procedure and its failures, never the earlier attempts. After a rejection, the next round restarted blind. Harness² and Meta-Harness both carry history; ours did not.
- **Decision:** move to a harder benchmark; the env2 tasks are near their ceiling.
- **Next changes:** SOP-Bench headroom check, then AutomationBench, then Phase 1 on WorkBuddy.
- **Carried forward?** The noisy-gate lesson: partly (Phase 1 uses paired bootstrap and a noise floor). The history lesson: not until now. See v8.1.

## SOP-Bench headroom check (after v8)
- **Bet:** SOP-Bench is hard enough to separate harnesses.
- **Bar:** none (headroom check).
- **Result:**
  - Dangerous goods 30/30, referral abuse 30/30, traffic spoofing 22/30.
  - Every miss was Warning vs Suspension, where the SOP gives no threshold.
- **Why:** the tasks are near ceiling, and the misses come from the benchmark's own ambiguity.
- **Decision:** drop SOP-Bench.
- **Next changes:** move to AutomationBench, which has measurable failure rates.
- **Carried forward?** Yes.

## AutomationBench plan (after SOP-Bench, not run)
- **Bet:** compile-once vs best-of-k vs loop, compute-matched, on about 240 test tasks.
- **Bar:** not run.
- **Result:** cost estimate of $1,000–1,600 on Sonnet 5.5, or about $75 on DeepSeek V4 Flash for a pilot. With 240 test tasks, one seed detects differences of about 5.5–8 points (power table in `STATUS.md`, scaled from n = 200), and two seeds about 5 (`automationbench_kit/HANDOFF.md`). (Corrected 2026-12-05: this line first quoted the 100-task row, 8.5–12.)
- **Why:** cost and statistical power, not the method, set what can be learned.
- **Decision:** validate cheaply first. Cheap idea checks of about $4–24 each.
- **Next changes:** Phase 1 pre-registration comparing against published methods.
- **Carried forward?** Yes.

## Phase 1 v2 review (2026-11-29, before any run)
- **Bet:** a compute-matched audit of Harness² and Meta-Harness on WorkBuddy-Bench.
- **Bar:** pre-registered.
- **Result (code review):**
  - Two arms had no working runner.
  - Seeds were never passed to Harness².
  - Gate 2 passed on almost any data.
  - Fixed in v2.1 on branch `phase1-harness-eval`.
- **Why:** the plan was written before checking the upstream code.
- **Decision:** best-of-4 and Meta-Harness runners must exist before any paid sweep.
- **Next changes:** see `CHANGES_v2.1.md` on that branch.
- **Carried forward?** Pending.

## v9: plant faults, repair, transfer (2026-12-01)
- **Bet:** breaking a working procedure and having the proposer repair it teaches a repair skill that transfers to natural failures.
- **Bar:** pre-registered: X − C ≥ +3 points, 3 of 4 pairs, and X − K ≥ +2.
- **Result:**
  - Planted faults: 9 of 9 fully repaired.
  - Transfer: X − C +1.4 and X − K −1.4. Not shown.
  - Model-free localization: 3 of 6 in the top 3.
- **Why:**
  - Planted faults were easy and left fingerprints (dead code, unused values).
  - The worked examples carried other desks' rules, which cost one run 8.6 points.
  - Run-to-run noise (11 points) exceeded the effect.
- **Decision:** don't pursue noise-then-repair as a training signal at this scale.
- **Next changes:** if revisited, generate faults from real induction errors (a model writing from fewer histories) and use far more pairs. Keep the K finding: a short list of rule kinds to suspect did as well as anything else.
- **Carried forward?** Pending.

## v8.1: does the loop need its history? (set up 2026-11-29, not yet run)
- **Bet:** a loop whose proposer reads an edit log beats the same loop without one, on the same seeds. Each log entry has the target, the diff, the gate score before and after, kept or rejected, and why.
- **Bar:** to be pre-registered before running. Planned: the v8 setup, L vs LH, Q1–Q3 × 2 replicates × 2 rounds.
- **Code:**
  - env2: `pilot/v8_build.py round|gate <policy> <rep> <k> LH` with prompt `pilot/prompts/v8_LH.txt`.
  - AutomationBench: arm `loophist` (`LOOP_HISTORY=1`, on by default), using `edit_log.py` and `propose.py --history`.
- **Watch for:** the log shows aggregate gate scores. That is the standard GEPA-style signal, but it can let the proposer fit the gate. The gate set is only 50 cases, so read the fresh-mail score, not the gate score.

## Handoff and reproducibility check (2026-12-07, no model calls)
- **Bet:** another agent can reproduce every saved number from the repository alone.
- **Result:** not at first.
  - The v9 run outputs existed only in the run folder, never in the repository.
  - Fourteen scripts (eleven in `pilot/`, three in `sopbench/`) had absolute paths of the run machine written into them.
  - After fixing both: in a fresh clone with a different run folder, all 61 graded runs of v6 to v8, the v8 gate counts, the six v9 outputs and the routing result reproduce exactly.
- **Why:** sandboxes live outside the repository so that runs cannot read the grading data. Saving their outputs back was a manual step, and v9 skipped it.
- **Decision:** `pilot/paths.py` (`PILOT_RUNS`) replaces the hardcoded paths. `pilot/rebuild.py --check` is the test, and it runs before any handoff or new trial.
- **Carried forward?** Yes: `HANDOFF.md`, section 4.

## v10: gate size and a routing threshold with a guarantee (pre-registered 2026-12-07, run 2026-12-14)
- **Bet:** the v8 gate failed because 50 noisy cases cannot judge mixed edits; a larger or sequential gate would decide correctly; a calibrated routing threshold can certify a risk budget.
- **Bar:** `pilot/PREREG_v10.md`, P1–P5, D1–D3.
- **Result** (`pilot/RESULTS_v10.md`):
  - P1, P2, P3 held. The two v8 rejections (+7.9, +13.6) were bad luck on a representative split: R0 on random 50-case draws rejects them 17% and 7% of the time.
  - At n = 50, R0 accepts 31% of harmful 2–5 point swaps. Significance rules flip the error: R2 rejects 91% of helpful 2–5 point edits.
  - P4 not held by 0.09 points; the kit stays fixed-size.
  - P5 not held: the pre-registered fixed sequence certified nothing at ε ≤ 1%, because its first threshold answers too few emails to ever pass. Exploratory skip rule: 93.4% coverage at ε = 1%, 2.8% of repeats over ε.
- **Why:** gate errors are dominated by swaps, which is what real proposals are; and a fixed-sequence test is only as good as its first step.
- **Decision:** keep R0 in the kit with its 2–5 point blind spot stated; pre-register the skip rule before using it.
- **Next changes:** any accept rule in X1 or the kit reports its wrong-decision rate on swaps at the gate size used.
- **Carried forward?** Pending.
## Lab period on AppWorld and JobBench (2026-12-11 to 12-19)
- **Bet:** a harness world model or learned predictor can stand in for real evaluations, enabling a meta-improver; edits move AppWorld scores measurably.
- **Bar:** preregistered in `lab/coord/BOARD.md` (main-claim smoke test; six-edit test; world-model gate 0.22).
- **Result:**
  - Variant pilot stage 1: spread vs shuffled null 1.37, p = 0.13; paused by its stop rule.
  - World-model gate v1: pooled Spearman 0.33 but within-task -0.27; a task-difficulty-only rule scores 0.50. FAIL.
  - Main-claim smoke test and six-edit test: incomplete, OpenRouter credits ran out ($48 of $50).
  - Run noise: per-task SD ~0.23-0.26 at default temperature; temperature 0 on a hosted model is not deterministic.
  - Antigravity local (Qwen2.5-Coder-3B): every mechanism 1/15 vs best-of-4; floor effect.
- **Why:** every paid design was below the power it needed (`lab/power.py` audit), the small local model was below the task difficulty, and compute stopped mid-run.
- **Decision:** move the method bet to env2 (exact free reward) on the Mac mini as X1-R; keep the noise measurement as T1; spend only through `spend_gate.py` with caps fixed in advance.
- **Next changes:** `pilot/PREREG_X1R.md` (rep-seeded histories so restraint is measurable; reps set from measured U noise), `lab/coord/TRIP_PROGRAM.md` (no new lanes, kill rules per stage).
- **Carried forward?** Pending (checked when X1-R S4 is written up).

---

## Patterns across trials
1. **Selection noise has decided more outcomes than proposal quality** (v4 checker, v8 gate). Size every gate against the power table before trusting a keep/reject.
2. **Plain data beats machinery built on the same data** (v4, v6 reviewer, v8 loop vs one shot). New machinery has to beat "give the proposer the same information directly".
3. **Lessons were written down but not wired in.** v7's noise finding and v8's missing history both sat in prose. This file exists to stop that: fill in every new trial's entry, including "Next changes", before its pre-registration.
4. **Outputs that live outside the repository get lost.** v9's did until the handoff check. Save each run's output into `pilot/results/` when the trial ends, and run `rebuild.py --check`.
