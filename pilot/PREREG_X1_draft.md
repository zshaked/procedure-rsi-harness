# Pre-registration draft: X1, train the improver (2026-12-14)

**Status: draft. Not reviewed, not run.** Fill in every `TBD` and get an independent review before launch, as for
v4 and v10. See `DIRECTION.md` §6 and `STREAM_REGISTRY.md` X1.

## 1. Question

Can a small open-weights model, trained with RL to edit procedures under a reward equal to the measured gain of
its edit, improve procedures for policies it has never seen better than the same model untrained? And how close
does it get to a frontier model given the same information?

Mechanism test (`DIRECTION.md` §4):
1. Object learned: LoRA weights of the improver.
2. Signal: exact fresh-mail accuracy gain of each edit, used as an RL reward (GRPO-style group-relative
   advantage).
3. What a reflective frontier editor cannot do: improve itself across episodes. Its weights never change, so
   what it learns on one policy does not carry to the next unless it is restated in context.

## 2. Why env2

env2 grades a procedure exactly, in pure Python, with no model calls (`fresh_eval.py`, `bench.grade`). Reward is
free and noiseless. That removes the cost that has made every weight-level stream "Park". It also has a policy
generator (`env2.Policy2` is parameterized), so training policies can be sampled without limit while Q0–Q4 stay
held out.

Known headroom (v6, fresh 2,000, mean over Q1–Q3): a frontier model given 25 histories scores 0.846; with 25
histories plus 15 operator answers, 0.927; with the 1,600-reply archive, 0.979. A small model given 25 histories
should start well below 0.846, which leaves room to measure.

## 3. Design

| Piece | Choice |
|---|---|
| Improver | One open-weights instruct model, 1.5–8B, picked by the smoke test `pilot/run_x1_smoke.sh` (candidates: Qwen2.5-Coder 1.5B and 7B, 4-bit MLX). Usable if stage A is runnable in at least 50% of samples |
| Training | LoRA, GRPO-style: for each episode, sample G = 8 edits, reward each, group-relative advantage |
| Episode | A generated policy; the improver sees 25 histories, the tool API and the current `procedure.py`; it returns a full revised `procedure.py` |
| Reward | Accuracy on 500 fresh emails for that policy after the edit minus before. Crash or timeout = −1. Fixed seed per episode for the group |
| Rounds | Each episode allows up to 3 sequential edits (the procedure improves on its own output) |
| Training policies | Sampled from the `Policy2` parameter space, excluding the five parameter tuples of Q0–Q4. Count: `TBD` (start with 200) |
| Held-out test | Q0–Q4, fresh 2,000 emails each, new seeds, touched once after training is frozen |
| Compute | One rented GPU (`TBD` type). Budget cap `TBD` USD, logged per hour. Grading runs on CPU |

## 4. Arms (all on Q0–Q4, 25 histories, same seeds)

| Arm | Improver | Training |
|---|---|---|
| U | Same small model | None |
| T | Same small model | X1 training |
| F | Frontier model (as in v6 arm H25) | None (in-context only) |
| F-loop | Frontier model, 3 sequential edits with the gain shown each round | None. GEPA-family baseline |
| T-I1 (secondary) | Small model, warm-started on corrupt-and-repair pairs from real induction errors | I1, then X1 |

Three replicates per arm per policy.

## 5. Predictions and decision rules (fill bars before launch)

| ID | Prediction | Rule |
|---|---|---|
| P1 | T beats U on held-out policies | Primary. T − U ≥ +5 pts pooled over Q0–Q4, paired bootstrap 95% CI excluding 0, and T wins on ≥ 4 of 5 policies |
| P2 | Training reward rises and held-out accuracy rises with it | Held-out accuracy at the final checkpoint above every earlier evaluated checkpoint minus 1 pt |
| P3 | T closes part of the gap to F | Secondary. Report (T − U) / (F − U) |
| P4 | Gains are not reward hacking | Manual read of 20 random T edits: each changes rule logic, not grading-sensitive formatting |

## 6. Decisions

- **P1 YES:** X1 is the paper's spine. Next: W1 (learned outcome model as cheap reward) to move to an agent
  benchmark, and I1–I3 as ablations.
- **P1 NO, P2 YES:** training learned the training distribution, not transfer. Next: I3 (more and more varied
  policies), then rerun.
- **P1 NO, P2 NO:** the model cannot learn from this reward at this size. Next: a larger model, or I1 warm-start
  to fix the cold start. **Not** a return to text-only loops (`DIRECTION.md` §6).

## 7. Integrity

- Q0–Q4 parameter tuples and their emails are never in training. Check by hashing the five tuples and asserting
  none is sampled.
- Sandboxes outside the repository, outputs saved back, `rebuild.py --check` before handoff (`RETRO.md`,
  handoff entry).
- Write the `RETRO.md` entry before the next pre-registration.

## 8. Limits stated in advance

- env2 is a rulebook, not an agent environment. A YES here shows the improver can learn and transfer across
  policies. It does not yet show a gain over Harness² on an agent benchmark. That needs W1 or paid rollouts.
- One small model. A NO falsifies this model size and training budget, not the idea.
