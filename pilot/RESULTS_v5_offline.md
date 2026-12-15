# Results — offline tests on the saved runs (v5, 2026-11-22)

*Sections 1–4 and 7–9 were written first; sections 5–6 were added later the same day.*

**No new model calls.** Every number below comes from re-running the 96 saved procedures from v3 and v4 on more
emails, or from small models trained in scikit-learn. Not pre-registered: this is exploration, so treat it as
where to look next, not as a confirmed result. Reproduction check: recomputed fresh accuracy matches the recorded
value for all runs (worst gap 0.0005).

Question behind the tests: a "reviewer" in front of the proposer has one job, which is to say where the procedure
is probably wrong. Which kind of reviewer does that job, and what does it need?

## 1. Agreement between independent runs (no training)

Runs are the v4 "default" arm (Sonnet, 25 histories, 15 operator questions each). Mean over Q2–Q4, all subsets;
vote ties broken at random.

| Runs | Vote accuracy | Mail where all agree | Accuracy there | One run's mistakes that land on split mail |
|---|---|---|---|---|
| 1 | 0.966 | 100% | 0.966 | — |
| 2 | 0.966 | 96.5% | 0.984 | 54% |
| 3 | 0.978 | 94.7% | 0.987 | 63% |
| 6 | 0.980 | 91.2% | 0.989 | 69% |

- **Voting is a weak fix.** About +1 point for three runs on Q2–Q4. No gain for random-question runs (0.934 → 0.933).
  On Q1 it is worse than a single run (default 0.933 → 0.921; disciplined 0.850 → 0.816), because most runs
  learned the same wrong rule and outvote the one that didn't.
- **Disagreement is a useful flag.** Two runs disagree on 3.5% of mail, and that 3.5% holds 54% of the mistakes.
- **It only works when runs asked the operator things.** History-only runs (v3, no questions) make the same
  mistakes: three of them agree on 91% of mail and are right on only 90% of it; disagreement finds 24% of mistakes.
- **It cannot see mistakes every run shares.** Six default runs on Q2 all miss the same 48 of 2,000 emails. Mixing
  recipes helps: across all 18 v4 runs per policy, shared mistakes drop to 0–5 of 2,000 on Q2–Q4. On Q1, 80 remain.

Known result, not ours: answering only when several agent runs agree, and the limit set by cases all runs get
wrong, are in Mehta, "When Agents Disagree With Themselves" (arXiv 2602.11619). Same idea for generated programs:
arXiv 2506.11021. A harness built around pool disagreement: VeriHarness (arXiv 2610.00972).

## 2. Promotion gate: pick one run without labels?

Pick one run out of a pool. "Agreement" picks the run that agrees most with the others on 2,000 unlabeled emails.
"Validation" picks the run with the best score on the 100 labeled validation cases. Fresh accuracy of the pick:

| Pool | Random pick | Agreement (no labels) | Validation (100 labels) | Best in pool |
|---|---|---|---|---|
| default, 3 runs, Q2–Q4 | 0.966 | 0.975 | 0.975 | 0.979 |
| default, 6 runs, Q2–Q4 | 0.966 | 0.985 | 0.975 | 0.985 |
| all v4 arms, 3 of 18 | 0.956 | 0.963 | 0.968 | 0.972 |
| all v4 arms, 6 of 18 | 0.956 | 0.966 | 0.972 | 0.978 |
| v3 Opus oracle arms, 3 of 9 | 0.960 | 0.967 | 0.972 | 0.979 |
| Q1 default, 3 runs | 0.933 | 0.921 | 0.950 | 0.950 |
| Q1 disciplined, 3 runs | 0.850 | 0.817 | 0.923 | 0.923 |

*(Updated the same day: section 5.1 tests a third gate, the archive model, which matches or beats both.)*

**Between these two, keep the labeled validation set.** A label-free gate ties it when all runs come from one recipe, loses a little
when recipes are mixed, and picks one of the bad runs on Q1, where the majority is wrong. Either gate is worth about
one point over taking a run at random.

## 3. The operator questions already asked

- Questions the model chose exposed a mistake 23–50% of the time (random questions: 11–13%).
- Independent runs ask about the same cases. Six default runs asked 90 questions about 34–41 distinct cases per
  policy. With six runs, storing the operator's answer per case would cut operator load by more than half.

## 4. A trained reviewer

Two trained reviewers, scored on how well they rank a run's answers by "this is wrong" (18 default runs, Q2–Q4,
2,000 fresh emails each; a run is wrong on 3.4% of mail).

- **Archive model:** a random forest trained on n archived operator replies (6.7% of them wrong, as in the
  benchmark). It flags answers whose decision it finds unlikely. Costs no operator time.
- **Error model:** a random forest trained on n of this procedure's own answers that an operator marked right or wrong.

Inputs for both: 38 facts built from the email and the tools only (who sent it, entitlements, client profile
flags, positions, pending instructions, parsed date and quantity). No hidden fields.

| Reviewer | AUROC | Mistakes found in the 5% flagged | in the 10% flagged |
|---|---|---|---|
| Agreement with 1 other run | 0.761 | 52% | 57% |
| Agreement with 2 other runs | 0.806 | 60% | 65% |
| Agreement with 5 other runs | 0.831 | 65% | 69% |
| Archive model, 25 replies | 0.718 | 21% | 32% |
| Archive model, 100 | 0.835 | 37% | 54% |
| Archive model, 200 | 0.919 | 51% | 67% |
| Archive model, 400 | 0.964 | 70% | 88% |
| Archive model, 800 | 0.984 | 81% | 94% |
| Archive model, 1,600 | 0.993 | 87% | 97% |
| Archive model, 4,000 | 0.997 | 90% | 99.5% |
| Error model, 100 checked answers (3 mistakes among them) | 0.768 | 41% | 52% |
| Error model, 200 (7) | 0.895 | 60% | 73% |
| Error model, 400 (14) | 0.965 | 79% | 90% |
| Error model, 800 (27) | 0.983 | 86% | 95% |

- **With 25–50 examples a trained reviewer is worse than running the induction a second time.** It passes
  agreement somewhere between 100 and 400 archived replies, depending on the measure, and is far ahead by 800.
- **It finds the shared mistakes agreement cannot.** On Q1: agreement AUROC 0.58–0.66; archive model 0.972 at 400
  replies and 0.993 at 800.
- **Train it on the archive, not on operator reviews.** The error model needs about 400 operator-checked answers
  to match what 400 archived replies give for free.
- **The archive model alone nearly matches the LLM-written procedure on the decision.** Decision-only accuracy:
  0.650 at 25 replies, 0.925 at 200, 0.951 at 400, 0.972 at 800, 0.979 at 1,600, 0.991 at 4,000. LLM-written
  procedures: 0.906 from 25 histories alone (v3), 0.977 from 25 histories plus 15 questions (v4 default). So the
  LLM with 25 histories sits where the plain model sits with about 150 replies, and the LLM with 15 operator
  questions sits where the plain model sits with about 1,600.

What that does for automation (procedure answers; flagged mail goes to a person):

| Setup | Mail sent to a person | Accuracy on the rest |
|---|---|---|
| One procedure, nothing flagged | 0% | 0.966 |
| Flag when a second run disagrees | 3.5% | 0.984 |
| Flag when the archive model (400) disagrees | 7.4% | 0.994 |
| Flag when the archive model (1,600) disagrees | 5.0% | 0.997 |
| Flag when either disagrees (1,600) | 6.7% | 0.998 |
| Flag when either disagrees (4,000) | 5.8% | 0.999 |

Gradient boosting gives the same picture (in `results/reviewer_summary_real.json`). With the benchmark's
perfect-parse features the archive model is slightly better still (AUROC 0.975 at 400).

Known design, not ours: a policy plus a critic trained on operator feedback that decides when to abstain is
deployed in Borovkov et al. (arXiv 2604.23855).

## 5. Part 2: the archive model as a stand-in for the operator ("world model" tests)

Same day, still no model calls (`worldmodel_tests.py`). In world-model terms the archive model is a learned
simulator of the operator: it can be asked about any email at no cost. Four uses were tested.

**5.1 Gate: score a procedure by how often it agrees with the archive model on 2,000 unlabeled emails.**
Fresh accuracy of the run each gate picks:

| Pool | Random | Agreement | Validation (100 labels) | Archive model, 400 replies | Archive model, 1,600 | Best |
|---|---|---|---|---|---|---|
| default, 3 runs, Q2–Q4 | 0.966 | 0.975 | 0.975 | 0.977 | 0.979 | 0.979 |
| default, 6 runs, Q2–Q4 | 0.966 | 0.985 | 0.975 | 0.979 | 0.985 | 0.985 |
| all v4 arms, 3 of 18 | 0.956 | 0.963 | 0.968 | 0.968 | 0.971 | 0.972 |
| all v4 arms, 6 of 18 | 0.956 | 0.967 | 0.972 | 0.972 | 0.976 | 0.978 |
| Q1 default, 3 runs | 0.933 | 0.921 | 0.950 | 0.950 | 0.950 | 0.950 |
| Q1 disciplined, 3 runs | 0.850 | 0.817 | 0.923 | 0.923 | 0.923 | 0.923 |

With 400 archived replies the model gate equals the 100-label validation gate; with 1,600 it beats it and picks
the best or nearly the best run every time, including on Q1 where the agreement gate fails. Its ranking of the
18 runs correlates with their true accuracy at 0.85–1.00 (1,600 replies) and 0.77–0.96 (400). As an accuracy
estimate it reads low, by 1–3 points at 1,600 and 2–5 points at 400, because the model's own mistakes count
against the procedure. Good for ranking, not for reporting a number.

**5.2 When the model and a procedure disagree, who is right?** (default runs, 1,600 replies)

| Model's confidence | Share of flags | Procedure is the one that is wrong |
|---|---|---|
| 0.9 or more | 7–37% | 84–100% |
| 0.7 to 0.9 | 25–44% | 72–95% |
| under 0.7 | 38–56% | 21–75% |

Confident flags can be acted on. Low-confidence flags are mostly the model's own mistakes, so a proposer that
"fixes" the procedure toward every flag would make it worse. With 400 replies only 3–20% of flags are confident.

**5.3 Stress.** Archive model as reviewer, 1,600 replies (400 in brackets), Q2–Q4:

| Condition | AUROC | Mistakes found in the 5% flagged | Model's own decision accuracy |
|---|---|---|---|
| As before (6.7% of archived replies wrong) | 0.993 (0.965) | 87% (70%) | 0.980 (0.952) |
| 15% of archived replies wrong | 0.982 (0.935) | 85% (62%) | 0.963 (0.920) |
| 30% wrong | 0.946 (0.853) | 70% (43%) | 0.873 (0.823) |
| Oldest half of the archive follows different rules | 0.919 (0.873) | 56% (42%) | 0.802 (0.788) |
| Oldest 80% follows different rules | 0.816 (0.791) | 36% (31%) | 0.698 (0.694) |
| Four deciding facts hidden from the model | 0.896 (0.850) | 52% (39%) | 0.880 (0.853) |
| Extraction fails on 20% of emails | 0.916 (0.878) | 35% (25%) | 0.864 (0.833) |

For reference, agreement with two other runs finds 60% in the 5% flagged. The archive reviewer tolerates
operator mistakes up to about 15%. A rule change inside the archive, a deciding fact that is in no system, or
failed extraction each pull it down to the level of plain agreement or below. (The "different rules" here are
another policy that decides 15–41% of mail differently, which is a large change.)

**5.4 Operator questions where the model is least sure.** Start from a small archive, add operator answers
(5% wrong) ten at a time, either at random or on the emails the current model is least sure about. Decision
accuracy of the model, mean over Q1–Q4:

| Start | Questions | Random | Least sure |
|---|---|---|---|
| 100 replies (0.867) | +20 | 0.878 | 0.906 |
| | +50 | 0.898 | 0.939 |
| | +100 | 0.928 | 0.965 |
| 200 replies (0.930) | +20 | 0.935 | 0.948 |
| | +50 | 0.941 | 0.961 |
| | +100 | 0.949 | 0.978 |

A targeted question is worth about three random ones. 200 archived replies plus 100 targeted answers reach
0.978, the level of 1,600 passively collected replies. A thin archive can be repaired with a short burst of
operator time.

## 6. Is the benchmark too easy?

On average, yes; in the tail, no. Default Sonnet runs, fresh emails:

| Policy | Overall | Mean over hidden rules | Hardest rules (share of mail, accuracy) |
|---|---|---|---|
| Q1 | 0.933 | 0.852 | large_position (0.5%, 0.00), qty_mismatch (3.1%, 0.32), no_entitlement (2.6%, 0.73), domain (13.1%, 0.82) |
| Q2 | 0.947 | 0.912 | opt_out (1.4%, 0.50), asof_future (0.6%, 0.67), confirm (22.4%, 0.88) |
| Q3 | 0.969 | 0.911 | confirm_with_pending (1.6%, 0.69), account_missing (0.7%, 0.72), legal_hold (0.4%, 0.81) |
| Q4 | 0.983 | 0.977 | no_entitlement (2.5%, 0.88) |

69–94% of mail falls under rules every run gets right at least 95% of the time. The errors sit in a few rare
rules. The overall score hides them, so v6 also reports accuracy averaged by rule, and uses a smaller model.

Public benchmarks, checked 2026-11-22: tau2-bench telecom is at 98–99% for current models, retail and airline
at roughly 76–84% on the official board. Two newer ones are not saturated: tau3-bench's banking knowledge
domain (top public score 59.8% on 97 tasks) and tau-tau-bench / "hyper-tau-bench" (Shi et al., arXiv 2609.04611),
where a coding agent must build the customer-service agent from a business's records and a client it can
question: best automated result 23.9% against an 82.2% expert reference. The second is the public version of
this project's problem. Lin et al. (arXiv 2605.30621) report that harness gains are largest for mid-tier models.

## 7. Not tested

- **A diffusion model as the reviewer.** No diffusion language model or GPU here. Nothing above depends on the
  reviewer's architecture; a random forest was enough once the facts were extracted.
- **Whether the reviewer's flags make the proposer write a better procedure.** Run the same day as v6: see
  `RESULTS_v6.md`. They do not; the archive itself does.
- **One run with 45 questions against three runs with 15 each.** The saved runs all used 15.

## 8. Limits

- Synthetic benchmark. The desk's rules are crisp thresholds on system-of-record attributes, which is the easiest
  case there is for a tree model. Real rules may depend on things that are not in any system.
- The benchmark hands the reviewer three things a real mailbox may not: the account and instrument mentions, each
  archived reply already reduced to a decision label, and the system state as it was when the reply was sent.
  Whether those can be recovered from the real archive is the first thing to measure (gate E1 in `STATUS.md`).
- No drift: archive and fresh mail follow the same rules. A rule that changed mid-archive would hurt.
- The reviewer features were written by someone who has read the benchmark's rules. They are generic
  system-of-record attributes, but this is a best case.
- The archive model reviews the decision and whether pending is reported, not every field.
- The error model's training labels have no operator noise.

## 9. What it points to

1. The pilot gave each run 25 past cases. Under that limit, operator questions looked essential (+9.5 points).
   But a plain model with 800 archived replies gets within half a point of the LLM-plus-questions procedure on
   the decision. What the questions supply is also in the archive. **Archive depth is the lever the pilot never
   varied.**
2. A reviewer is worth having, and it should be a small model trained on the archive, sitting next to the
   LLM-written procedure. Automate where they agree; send the rest to a person.
3. Voting, a label-free gate and a reviewer trained on operator reviews are not worth building.

*(This test was run the same day on Haiku, as v6. Result in `RESULTS_v6.md`.)*

**Next test as first proposed (about 15 Sonnet runs):** does the proposer use the reviewer?
(A) 1,600 archived replies in the sandbox, no operator questions. (B) the same plus a tool listing where the
archive model disagrees with the current procedure. (C) control: 25 histories + 15 questions, re-run to check the
model has not shifted since October. Policies Q1–Q3. A against C says whether the archive replaces operator
questions. B against A says whether a reviewer adds anything beyond the raw archive; with two runs per cell that
comparison only resolves a gap of several points.

## Files

`committee_cache.py` (re-runs saved procedures, writes a cache), `analyze_committee.py` (sections 1–3),
`reviewer_experiment.py` and `reviewer_report.py` (section 4), `worldmodel_tests.py` (sections 5–6),
`results/worldmodel_Q*.json`, `results/committee_analysis.json`,
`results/reviewer_Q*_real.json`, `results/reviewer_summary_real.json` (and the same without `_real` for the
perfect-parse features).
