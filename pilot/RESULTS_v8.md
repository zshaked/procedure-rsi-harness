# Results — v8: the improvement loop, a scoreboard of every approach, and where each one fails (2026-11-22)

Not pre-registered (exploratory, designed the same afternoon). Haiku throughout. Graded on the same 2,000 fresh
emails per policy as v3–v7.

## 1. The improvement loop vs giving the same labels up front

The loop is the method this project started from, and the core of GEPA / harness-evolution systems: propose a
change, check it on held-out labeled cases, keep it only if the score does not drop.

- **Loop (L):** start from the v6 25-case procedure of the same policy and replicate. Two rounds. Each round a fresh
  run sees the current procedure, the 25 histories and the cases among 50 labeled "feedback" cases where the
  procedure disagrees with the operator. The result is kept only if agreement on 50 other labeled "gate" cases does
  not drop.
- **One shot (H125):** the same 25 histories plus the same 100 labeled cases, given as histories. One run.

| Policy | Start (25 cases) | Loop, final (gated) | Loop, last round (no gate) | One shot with the same labels |
|---|---|---|---|---|
| Q1 | 0.823 | 0.823 | 0.882 | **0.960** |
| Q2 | 0.908 | 0.906 | 0.906 | **0.925** |
| Q3 | 0.806 | 0.935 | 0.935 | **0.944** |
| Mean | 0.846 | 0.888 | 0.908 | **0.943** |
| By hidden rule | 0.759 | 0.798 | 0.820 | 0.872 |
| Haiku tokens per procedure | ~156k | ~410k (incl. start) | ~410k | ~208k |

- **The loop helped (+4.2) but the same labels given as plain data helped more than twice as much (+9.7), at half
  the cost.** On every policy one shot beat the loop.
- **The gate threw away the best changes.** It made 12 keep/reject decisions. It was wrong twice, both on Q1 r2,
  where it rejected rounds that raised fresh accuracy by 8 and 14 points because gate agreement fell by one or
  two cases out of 50. Fifty labeled cases with about 7% operator mistakes cannot tell a 2-point change from noise
  (power table in `STATUS.md`). This is the failure the harness-evolution literature reports (REUSE, RRSI): the
  selection step, not the proposer, is what limits the loop.
- **Per-round feedback is narrow.** Q2's starting procedure already agreed on 48 of 50 feedback cases, so the
  loop had two examples to learn from. The one-shot run saw all 125 and inferred rules (pending threshold, split
  basis) that the loop never saw evidence for.

## 2. Scoreboard: every approach on Q1–Q3

Mean of policy means, fresh accuracy (the share of emails answered exactly as the desk would). "By rule" counts
each hidden rule equally, so rare rules weigh as much as common ones.

| Approach | Model | Data given | Operator questions | Fresh | By rule |
|---|---|---|---|---|---|
| 25 cases | Haiku | 25 | 0 | 0.846 | 0.759 |
| 25 cases + improvement loop on 100 labeled | Haiku | 25 + 100 | 0 | 0.888 | 0.798 |
| 25 cases + 15 planned questions | Sonnet | 25 | 15 | 0.917 | — |
| 25 cases + 15 questions | Haiku | 25 | 15 | 0.927 | 0.824 |
| 125 cases, one shot | Haiku | 125 | 0 | 0.943 | 0.872 |
| 25 cases + 15 questions | Sonnet | 25 | 15 | 0.950 | — |
| 1,600 archive + 15 questions + uncertainty list | Haiku | 1,600 | 15 | 0.976 | 0.932 |
| 1,600 archive + 15 questions | Haiku | 1,600 | 15 | 0.978 | **0.941** |
| 1,600 archive | Haiku | 1,600 | 0 | **0.979** | 0.914 |
| 1,600 archive + reviewer tool | Haiku | 1,600 | 0 | **0.979** | 0.906 |
| **1,600 archive + route disagreements to a person** (v7, section 2) | Haiku + RF | 1,600 | 0 | 0.999 on the 88% automated | — |

Non-LLM reference: a random forest on derived facts, trained on archived replies, gets the *decision* right 0.865
(100 replies), 0.951 (400), 0.979 (1,600), 0.991 (4,000) (v5, section 4; decision only, not every field).
Opus (v3) ran on Q2–Q4 only and is in the failure table below, not here.

Other selection methods tested on the saved runs (v5, sections 1, 2, 5.1): picking the best of 3 independent runs
by 100 labeled cases adds about 1 point over a random run; majority voting about 1 point on Q2–Q4 and minus 1 on Q1;
picking by agreement with an archive model trained on 1,600 replies matches or beats labeled selection.

## 3. Where each approach fails

`failure_map.py`. Errors per 1,000 fresh emails by rule family, policies Q2 and Q3 (the two every experiment ran).
Share of mail: who may ask 42%, missing details 27%, the figure 23%, escalation triggers 9%.

| Approach | Accuracy | Who may ask | Missing or unclear details | Escalation triggers | The figure (confirm / pending / not held) |
|---|---|---|---|---|---|
| Opus, 25 cases | 0.856 | 26 | **58** | 10 | **50** |
| Haiku, 25 cases | 0.857 | 23 | **63** | 9 | **47** |
| Haiku, 25 cases + loop | 0.921 | 17 | 6 | 9 | **47** |
| Haiku, 125 cases | 0.935 | 19 | 11 | 13 | 23 |
| Haiku, 25 cases + 15 Qs | 0.923 | 14 | 11 | 2 | **49** |
| Sonnet, 25 cases + 15 random Qs | 0.927 | 20 | 2 | 8 | **44** |
| Sonnet, 25 cases + 15 Qs | 0.958 | 14 | 3 | 3 | 22 |
| Opus, 25 cases + 15 Qs (verifier first) | 0.954 | 10 | 1 | 2 | 33 |
| Haiku, 1,600 archive | 0.981 | 1 | 3 | 6 | 9 |
| Haiku, 1,600 archive + reviewer | 0.975 | 4 | 2 | 10 | 10 |
| Haiku, 1,600 archive + 15 Qs | 0.984 | 1 | 3 | 8 | 4 |

What the table and the runs' own notes say about each approach:

- **25 cases, no help (any model).** Fails on missing or unclear details (weekend dates, future dates, ambiguous
  names) and on the figure (when to report pending, which ledger rows count). 25 emails contain almost no
  examples of these. Model size does not help: Opus and Haiku make the same errors at the same rate.
- **Operator questions (15).** Fixes missing details almost completely and escalation triggers mostly. Leaves the
  figure family nearly untouched with Haiku, because questions about one case rarely reveal a quantity threshold.
  Random questions are worse than chosen ones on escalations (8 vs 3).
- **Improvement loop.** Fixes the same thing questions fix (missing details), because that is what the feedback
  cases show, and nothing else. Its failures: the gate rejects real improvements (section 1); each round sees
  only the procedure's current mistakes, so it never sees evidence for rules the start got right by luck; and it
  over-fits single feedback cases (Q3 runs added pending windows of 30, 60 and 90 days from one or two examples).
- **More cases in one shot (125).** Balanced but not complete: every family improves, none disappears.
- **Archive (1,600).** Best overall. What is left: escalation triggers (large positions, legal hold) and the
  pending-reporting threshold. These rules fire on 0.5–2% of mail, so even 1,600 replies hold only 8–30 examples,
  some of them operator mistakes. A further failure, which the table does not show: runs disagree on the order of
  checks (authorization before or after "which account?") where the archive is ambiguous, and that is where Q1's
  48-email domain error came from.
- **Archive + reviewer.** Adds nothing. The reviewer's confident disagreements are mostly cases the archive
  already shows; its unconfident ones are noise the runs correctly ignored.
- **Archive + questions.** The best by-rule score, but the questions move errors between families (v7: pending
  fixed, sender domain broken by one over-generalised answer).
- **Archive + routing to a person.** The only approach that gets the tail: the archive model flags 12% of mail,
  95% of the procedure's mistakes are in it, and the automated remainder is 99.9% right.

## 4. Comparison with published approaches: what this is and is not

No published method has yet been run on this benchmark with its own code. The comparisons above are
re-implementations of their core mechanisms, run with the same model, data and grader:

| Published approach | Core mechanism | Our closest arm | What is missing for a paper |
|---|---|---|---|
| GEPA (ICLR 2026) | Reflective mutation on failures, Pareto selection on a validation set | Improvement loop (L) | Pareto front, merges, its own reflection prompt, budget of hundreds of metric calls. Adapter written: `compare/gepa_adapter.py` |
| Harness² (Google, arXiv 2610.14224) | Propose–probe–compose edits to the builder's harness, plus a library carried across tasks | Arms that change the builder's instructions (C, A, B, AQ) | Its editor and composer. Adapter not written (design below) |
| Harness evolution / Meta-Harness / AHE | Iterate harness edits against a score | Loop (L) | Their search budgets and proposers |
| "Parallel sampling" baseline (Rethinking, arXiv 2607.12227) | Independent runs, pick the best | Best-of-3 selection on saved runs (v5) | Nothing: same mechanism |
| Copilot critic + selective automation (arXiv 2604.23855) | Policy plus a critic deciding when to defer | Archive + routing (v7) | Nothing: same mechanism |
| ACE (playbook / knowledge reservoir) | Accumulate lessons across runs | Not tested | Everything |

Next to do this properly:

1. **GEPA, real code.** `python3 compare/gepa_adapter.py Q1 1 --reflection-lm <model> --budget 1500`, policies
   Q1–Q3, two seeds, same 125 labels. Dry run checked here: on the seed procedures it reproduces the loop's gate
   scores exactly (40/50, 45/50, 36/50). Needs `pip install gepa` and an API key. Neither is available in this
   workspace (installing packages from a downloaded repository was refused here), so it has to run on your side.
2. **Harness², real code.** It fits this problem better than it looks: one Harness² "task" = one induction sandbox,
   the executor is the builder agent (OpenCode), the deliverable is `procedure.py`, the score is fresh accuracy, and
   Harness² evolves the builder's AGENTS.md and skills. That needs a `BenchmarkAdapter` (`harness2/core/spec.py`:
   `tasks`, `execute`, `trajectory`, `score`, ...), about 200 lines, and Vertex credentials to run.
3. **A public benchmark where published numbers already exist.** Our benchmark is synthetic and not public, so a
   paper also needs the same comparison on public ground. Hyper-tau-bench is the closest public version of this
   problem (v7, section 4); tau3 banking is the cheaper option.

## Deviations

Four runs called a scheduling tool against the run rules and left one-off reminders; all have fired and are spent.
One procedure uses a variable named `min_level`, which matched the forbidden-string check; it is an ordinary
variable name, not read from hidden files. 18 runs, about 2.8 million Haiku tokens.

## Files

`v8_build.py`, `prompts/v8_*.txt`, `results/v8_runs.json`, `failure_map.py`, `results/failure_map.json`,
`compare/gepa_adapter.py`; each run and the loop logs (`*.state.json`) in `results/arms_v8/`.
