# Pre-registration: X1-R, train the improver for calibrated restraint (2026-12-20)

**Status: written before any X1-R run. Bars in §5 are fixed.** The reviewer agent may tighten them, never loosen
them. Supersedes the open `TBD`s of `PREREG_X1_draft.md` for the Mac mini run; that draft's GPU version remains
the post-trip plan. Registry rows: X1 (main), I1 (natural-error curriculum, built in), I2 (hindsight, deferred).

## 1. Question

Can a small open model, trained on generated env2 policies with an exact outcome reward, learn to edit
procedures from noisy evidence better than the same model untrained, on policies it never saw? And is the gain
carried by **restraint**: acting on evidence only when it is sufficient, instead of copying operator mistakes?

## 2. Why this bet (from `RETRO.md`)

- In-context improvers repeatedly over-react to single cases: v8 Q3 runs added 30/60/90-day pending windows from
  1-2 examples; v9 new breaks came from turning one wrong reply into a rule; v4's disciplined question protocol
  was 8 points worse on the held-out policy because it entrenched operator errors. No prompt fixed this.
- Plain data beats machinery built on the same data (pattern 2), so the method must change something that
  context cannot: the weights, through a reward that punishes copying mistakes.
- env2 gives that reward exactly and for free: every case carries the true reply and the operator reply
  (~7% of operator replies are wrong, `bench2.perturb`), grading takes ~1.5 s, and the policy space
  (`env2.Policy2`, 12 parameters) can be sampled without limit.

Mechanism test (`DIRECTION.md` §4): (1) object: LoRA weights of the editor; (2) signal: exact gain on clean fresh
emails, used by expert iteration (best-of-K edits with gain >= +2 pts become SFT targets); (3) what a reflective
frontier editor cannot do: learn across episodes how much evidence justifies a rule change, under a label-noise
rate it is never told.

## 3. Design

| Piece | Choice |
|---|---|
| Editor | Largest of Qwen2.5-Coder 1.5B / 3B / 7B (4-bit MLX) that passes S0 (trains without swap) and S1 (stage A runnable >= 50%) |
| Episode | Generated policy; the base model writes `procedure.py` from 25 histories (natural induction errors: I1); the editor sees histories, tools, its draft and `harness.py`'s report on the labeled feedback cases, and returns a full revised file |
| Reward | fresh accuracy on 500 clean emails after minus before; crash or > 5% errors = -1 |
| Training | 3 rounds of expert iteration over 200 training policies, K = 8 edits each; keep the best edit if gain >= +2 pts; LoRA SFT on kept pairs (all kept pairs so far). GRPO instead of SFT only if S0 shows it fits in memory |
| Training policies | Sampled uniformly from the Policy2 grid; the five Q0-Q4 tuples are excluded and the exclusion asserted by hash |
| Dev | 20 further generated policies; used for checkpoint choice only |
| Test | Q0-Q4, 2,000 fresh emails each (`bench2.evaluate`, same as v6-v10), touched in S1 (arm U) and once in S4 |
| Histories | Rep r sees 25 learning rows sampled with seed r from the policy's 200 (rep 0 = the first 25, as in v6). Checked 2026-12-20: the first 25 rows of Q0-Q4 hold only 10 operator mistakes in total (Q2 and Q4 none), too few for P4 if every rep reused them; seeded samples give ~1.75 per run, ~90 over 50 runs |
| Reps | 10 per policy per arm (free locally). If S1 shows the U run SD needs more for an MDE <= 5 pts (paired, alpha 0.05, power 0.8), raise reps before S3 starts and record it in BOARD |

## 4. Arms (Q0-Q4, same drafts within a rep where an arm edits)

| Arm | Editor | Training | Lane |
|---|---|---|---|
| U | small model | none | L1 S1, S4 |
| T | same small model | X1-R | L1 S4 |
| F | Gemini Flash | none, one shot from 25 histories (writes, does not edit) | L3 |
| F-loop | Gemini Flash | none; 3 sequential edits with the harness report each round (GEPA-family baseline) | L3 |

## 5. Predictions and decision rules (fixed)

| ID | Prediction | Rule |
|---|---|---|
| P1 (primary) | T beats U on held-out policies | mean(T - U) over 50 (policy, rep) pairs >= +5 pts fresh accuracy, paired bootstrap 95% CI (10,000 resamples) excludes 0, and T ahead on >= 4 of 5 policies |
| P2 | Training reward tracks held-out | dev-policy mean gain rises round over round, and P1's sign matches the dev trend |
| P3 | T closes part of the gap to frontier | report (T - U) / (F-loop - U); no bar |
| P4 (mechanism) | Gain comes with restraint | T's mistake-copy rate (share of wrong operator replies among the 25 histories that the final procedure agrees with, pooled over all 50 runs; ~90 such cases expected) <= 0.5 x U's, while its agreement on correct cases is not lower by > 2 pts |
| P5 (integrity) | Not reward hacking | manual read of 20 random kept edits: each changes rule logic; none special-cases case ids or emails |

## 6. Decisions

- **P1 YES and P4 YES:** X1-R is the paper's method spine. After the trip: GPU GRPO at 7-14B (g6e), and the
  transfer test outside env2 (§8) with the reserve budget.
- **P1 YES, P4 NO:** the editor learned something, not restraint. Write up as X1; ablate the noise rate.
- **P1 NO, P2 YES:** learned the training policies, not transfer. Next: I3 (more varied policies), then rerun.
- **P1 NO, P2 NO:** this size and budget cannot learn from this reward. Not a return to text-only loops
  (`DIRECTION.md` §6). Next: the GPU version.

## 7. Integrity

- Q0-Q4 tuples never sampled (hash assert). Fresh test emails never shown to the editor.
- Every stage commits its outputs (procedures, scores, kept pairs; no model weights) under
  `pilot/results/x1r/`. `rebuild.py --check` passes before S4.
- RETRO entry before any next pre-registration.

## 8. Limits stated in advance

env2 is a rulebook, not an agent environment. A YES shows a small editor can learn restraint and transfer it
across policies. It does not show a gain over Harness² on an agent benchmark; that needs the post-trip transfer
test (AppWorld or WorkBuddy-Bench) with the noise-aware evaluation from T1. One model family, one size.
