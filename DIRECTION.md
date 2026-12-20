# Direction (2026-12-14)

This file outranks every other document in the repository, including `HANDOFF.md`, `STATUS.md`,
`RESEARCH_STREAMS.md`, `PROMPT.md` and any prompt you were given that conflicts with it. If you are a coding or
research agent, read it in full before planning anything.

## 1. The goal

Find an improvement method that beats Harness² under matched compute **and whose gain carries to tasks and
benchmarks it was not tuned on.** Transfer is the target because it is where published harness optimizers fail:
re-runs find about +2 points on held-out tasks of the same benchmark and between −1.7 and +0.9 on unseen
benchmarks (`STATUS.md`, RRSI). A method that transfers is the breakthrough. A method that gains on its own
tuning tasks is not.

## 2. Why this file exists

Agents working on this project have repeatedly been asked for new directions (latent space, embeddings, sample
efficiency, world models, diffusion, new math, analogies from other fields, improving the improver with better
data) and have repeatedly delivered the same thing under a new name: a frontier LLM reads traces and scores and
rewrites harness text. That is GEPA / ACE / Harness² / Meta-Harness. Example: `lab/diffusion_proposer.py` picks two
of seven harness files using hand-set weights and writes a brief for an LLM to edit them. The word "diffusion"
changes nothing about the mechanism.

Two causes, both fixed here:

1. Older documents said the loop is parked, plain data beats machinery, proposing is easy, and no fine-tuning.
   Agents reconciled the owner's requests with those documents by choosing the cheapest compliant reading.
2. Without anything trained, every idea can only be implemented as "an LLM edits text". The streams that are
   actually different (A3, B2, B6, D5, E2, F1, F3) were all rated "Park: needs GPU".

## 3. Decisions (closing `RESEARCH_STREAMS.md` §7)

| Open decision | Decision |
|---|---|
| 3. Is a GPU / open-weights phase in scope? | **Yes, now.** Rented GPUs, open-weights models up to about 8B, LoRA. Budget per trial is set in its pre-registration. |
| 5. Paper framing | A method paper whose claim is transfer, with the measurement discipline of `RETRO.md` (paired tests, power, pre-registration). |
| 2. Executor | Develop on a weaker, cheaper executor where gains are larger and detectable (E3). |
| 1. Development benchmark | env2 for training signal (reward is free and exact), then AutomationBench or WorkBuddy-Bench for the claim. |

The parked loop stays parked **as a contribution**. GEPA-family loops are now required **baselines**.

## 4. The mechanism test (apply to every proposal, before writing code)

Answer three questions in writing, in the proposal or pre-registration:

1. **What object is learned or updated?** (Harness text? Model weights? An embedding? A reward model? A
   statistical rule?)
2. **What signal updates it, and how?** (LLM reflection? Gradient? Bayesian update? A proof?)
3. **What can this method do that a reflective LLM editor with the same context and compute cannot?**

If the answers are "harness text / an LLM reflecting on traces and scores / nothing", the method is GEPA-family.
It may be run as a baseline. It may not be presented as one of the directions in `STREAM_REGISTRY.md`.

## 5. Rules for agents

- **Do not substitute.** If a direction cannot be built under the stated constraints, stop and report what is
  missing (compute, data, a key). Do not build a cheaper text-only version and call it by the direction's name.
- **Do not rename.** A component may carry a borrowed name (diffusion, world model, latent, adapter) only if the
  borrowed mechanism is present: a noise process and a learned denoiser; a learned dynamics or outcome model;
  a vector space that is optimized or measured in; a trained low-rank module.
- **Every comparison has these arms:** base harness; best-of-k at matched compute; a GEPA-family loop (Harness²
  where wired); the plain-data arm (E5, same information handed over directly); and the new method.
- **Every claim states its detectable effect** from the power table in `STATUS.md` before the run.
- **Every trial gets a `RETRO.md` entry** and a row update in `STREAM_REGISTRY.md`. A direction is "tested" only
  when its registry row has a result.
- **Run the cheap kill test first.** Each registry row names one. Spend on the expensive version only after it
  passes.

## 6. The flagship bet

`STREAM_REGISTRY.md` X1 and `pilot/PREREG_X1_draft.md`: **train the improver.** A small open model is trained
with RL to edit procedures, with reward equal to the measured gain of its edits. On env2 that reward is exact
and costs no model calls, which removes the sample-efficiency wall that has blocked every weight-level idea.
The other families attach to it as parts with their own kill tests:

| Family | Role in X1 |
|---|---|
| Diffusion | Corrupt-and-repair pairs from real induction errors as pre-training data and curriculum (A1, A2) |
| World models | A learned outcome model as a cheap reward once the benchmark has no free grader (B2) |
| Sample efficiency | Reuse of logged rollouts, shrinkage, informative-task selection to cut reward cost (S1–S4) |
| Latent space | The improver's own representation of harnesses and failures, probed and steered (L1–L3) |
| New math | The accept rule and its guarantee; the prediction of when gains transfer (M1–M4) |
| Better data for the improver | The training set of the improver is the object being improved (I1–I4) |

If X1 fails its kill test, the registry says what to try next. It does not mean returning to text-only loops.
