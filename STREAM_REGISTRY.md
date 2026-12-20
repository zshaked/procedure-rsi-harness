# Stream registry (2026-12-14)

Every research direction on this project, written as a testable bet. `RESEARCH_STREAMS.md` is the map and the
literature. This file is the ledger: one row per direction with its kill test, its bar and its result. A
direction counts as tested only when its **Status** cell holds a result and a pointer.

Rules (from `DIRECTION.md`):
- **Object** is what the method learns or updates. A row whose object is harness text edited by LLM reflection
  is GEPA-family and belongs under Baselines.
- **Kill test** is the cheapest experiment that can falsify the row. Run it first.
- **Bar** is set before the run. On env2, 2,000 fresh emails per policy detect about 2–3 points. On agent
  benchmarks, use the power table in `STATUS.md`. A bar below the detectable effect is not allowed.
- Update **Status** and add a `RETRO.md` entry after every run, including nulls.

Needs: env2 = free, exact grading; T = agent traces; GPU = rented GPU and open weights; R = paid rollouts.

---

## X. Flagship

| ID | Bet | Object | Not GEPA because | Kill test | Bar | Needs | Status |
|---|---|---|---|---|---|---|---|
| X1 | A small open model trained by RL to edit procedures (reward = measured gain of its edit) beats the same model untrained and transfers to held-out policies | Improver weights (LoRA) | The improver's weights change from outcome reward. A frontier reflective editor cannot learn across episodes | env2: train on generated policies, test on held-out Q0–Q4, trained vs untrained. `pilot/PREREG_X1_draft.md` | ≥ +5 pts pooled on fresh 2,000 and wins on ≥ 4 of 5 policies | env2, GPU | Draft pre-reg. **Blocked 2026-12-14** in the cloud workspace: no GPU, and huggingface.co is not reachable. Needs a GPU machine with model downloads. **2026-12-20:** unblocked on the Mac mini (MLX, model downloads work) as X1-R, expert iteration on 200 generated policies; `pilot/PREREG_X1R.md`, lane L1 of `lab/coord/TRIP_PROGRAM.md` |

## I. Better data for the improver ("improving the improver")

| ID | Bet | Object | Not GEPA because | Kill test | Bar | Needs | Status |
|---|---|---|---|---|---|---|---|
| I1 | Corrupt-and-repair pairs built from **real** induction errors (a model writing from 25 histories vs 1,600) teach repair that transfers; v9's planted faults did not | Training set of X1 | It is training data for weights. v9 tested it as prompt examples | X1 with vs without I1 warm-start | ≥ +3 pts on Q1 over X1 alone | env2, GPU | Not run (v9 prompt-level version: transfer not shown, +1.4) |
| I2 | Hindsight relabeling: a failed edit is a correct edit for the policy it actually implements | Training set of X1 | Turns every rollout into a positive example. No reflection step | Count of usable pairs per rollout, then X1 ± I2 | 2× pairs per rollout and no loss on Q1 | env2, GPU | Not run (F2) |
| I3 | More varied training policies give more transfer (a data-scaling curve for the improver) | Task distribution | Changes what the improver is trained on, not its prompt | X1 trained on 20 vs 200 generated policies, tested on Q0–Q4 | 200 ≥ 20 by +3 pts pooled | env2, GPU | Not run (F3, A2) |
| I4 | Distil the edit log (kept and rejected edits, with paired gains) into the improver | Improver weights | Learns from the loop's history. GEPA conditions on it in-context | v8.1 edit-log arm first (in-context), then a distilled version | Distilled ≥ in-context at 1/10 the tokens | env2, GPU | v8.1 built, not run |

## S. Sample efficiency

| ID | Bet | Object | Not GEPA because | Kill test | Bar | Needs | Status |
|---|---|---|---|---|---|---|---|
| S1 | Learning curve: gain per rollout and per operator label, reported for every arm | A measurement | Measurement, not a method. Required for every claim | Recompute v3–v9 gains per label and per token from saved results | Table exists | saved | Not run |
| S2 | Off-policy evaluation: score a candidate edit on logged rollouts (importance weights or replay) before running it | Evaluation estimator | Statistical reuse of data, not reflection | env2: rank v6–v9 procedures by replay estimate vs fresh accuracy | Spearman ≥ 0.8 | saved | Not run |
| S3 | Shrinkage: pool noisy gains of similar edits (hierarchical model) before accepting any one | Accept rule | A statistical model over edits | Replay v8 gate decisions with and without pooling | Fixes ≥ 1 of the 2 wrong v8 rejections, no new wrong accepts on C7 controls | saved | Not run (§4 idea) |
| S4 | Informative tasks: evaluate only tasks whose outcome can move (psychometric discrimination) | Task subset | Changes where budget goes | On 2-seed traces, power on the movable subset vs all tasks | Same power at ≤ 50% of rollouts | T | Not run (C9) |

## W. World models

| ID | Bet | Object | Not GEPA because | Kill test | Bar | Needs | Status |
|---|---|---|---|---|---|---|---|
| W1 | A learned outcome model predicts an edit's gain well enough to replace most rollouts as X1's reward | Outcome-model weights | A trained predictor, used as reward | env2: train on v6–v9 procedures × emails, predict fresh accuracy of held-out procedures | Rank correlation ≥ 0.8; error ≤ 2 pts | env2 | Not run (B2) |
| W2 | Counterfactual replay: change one action from a saved state to find the decisive step | Blame estimate | Interventional, not read off a trace by an LLM | Planted-fault traces: top-3 localization vs v9 spectrum blame (3/6) | ≥ 5 of 6 | R | Not run (B5) |
| W3 | Forecast the hidden grade before the agent finishes | Forecaster | A predictor scored on calibration | Offline on saved runs | AUROC ≥ 0.8 and it changes a decision | T | Not run (B1). Note: a 0.94-AUROC critic hurt in one paper |
| W4 | Written model of tool behavior learned from surprises | Tool model (text) | **Borderline.** Text, but learned from prediction error, not from scores | Surprise count per task before/after | −50% surprises, +pts on tool-heavy tasks | T, R | Not run (B3) |
| W5 | Archive-trained reviewer | Reviewer | — | — | — | — | **Tested v6: +0.1. Closed in text form.** |

## D. Diffusion

| ID | Bet | Object | Not GEPA because | Kill test | Bar | Needs | Status |
|---|---|---|---|---|---|---|---|
| A1 | See I1 | | | | | | |
| A2 | A noise schedule as a curriculum: train X1 on small corruptions first, then large | Curriculum | Training order for weights | X1 with vs without schedule | ≥ +2 pts on Q1 or same at half the steps | env2, GPU | Not run |
| A3 | A masked-diffusion model that edits several harness locations jointly | Denoiser weights | A trained denoiser. `lab/diffusion_proposer.py` is **not** this | After X1 passes | — | GPU | Not run. `lab/diffusion_proposer.py` is reclassified as a GEPA-family baseline |
| A4 | Guidance: a strength dial between base and edited harness at decode time | Sampling rule | Acts on token probabilities | After X1, open-weights executor | Monotone gain curve over the dial | GPU | Not run |

## L. Latent space and embeddings

| ID | Bet | Object | Not GEPA because | Kill test | Bar | Needs | Status |
|---|---|---|---|---|---|---|---|
| L1 | Probes on X1's hidden states predict whether its edit will help | Linear probe | Reads the model's internals | After X1: probe accuracy on held-out edits | ≥ 0.75 | GPU | Not run (D5) |
| L2 | Soft prompts: a differentiable harness optimized by gradient on outcome | Soft-prompt vectors | Gradient in a continuous space | env2 with a small executor: soft prompt vs best text harness | ≥ text harness on held-out policy | GPU | Not run (E2) |
| L3 | Bayesian optimization in a learned edit embedding | Surrogate over embeddings | Search in a vector space with a fitted surrogate | Only if W1 works (needs cheap, quiet evaluation) | — | GPU, N | Not run (C5) |
| L4 | Failure clustering and first-divergence on run pairs | Analysis | Measurement | On first traces | Clusters agree with 30 hand labels ≥ 0.7 | T | Partly: env2 confusion table 0.75 vs embeddings 0.33–0.49 (v7) |
| L5 | Learned latents for the procedure | — | — | — | — | — | **Tested v7: lost to derived facts (0.72–0.80 vs 0.976).** |

## M. New math

| ID | Bet | Object | Not GEPA because | Kill test | Bar | Needs | Status |
|---|---|---|---|---|---|---|---|
| M1 | An anytime-valid sequential accept rule (e-values) keeps the false-accept rate bounded at any stopping time | Accept rule | A theorem plus a test | Replay v8 decisions and C7 controls | False accepts ≤ 5% on identical procedures; fixes the v8 wrong rejections | saved | **v10:** no rule tested here fixes v8 without becoming permissive; v8's rejections were bad luck (P3 held). An e-value rule is still untested |
| M2 | Conformal risk control for routing to a person | Routing threshold | Finite-sample guarantee | v7 data | Stated risk holds on fresh mail | saved | **v10:** pre-registered sequence certified nothing at ε ≤ 1% (P5 not held). Exploratory skip rule: 93.4% coverage at ε = 1%, risk held in 97% of repeats. Needs its own pre-registration |
| M3 | Goodhart flip-point: predict the optimization step at which a learned verifier starts losing true accuracy | Prediction from `paper/MATH.md` §2 | A falsifiable prediction | Plot true vs verifier score during X1 training with W1 as reward | Predicted flip within ±20% of observed | env2, GPU | Not run |
| M4 | Harness editing as noisy zeroth-order optimization: derive the gate size and step size that make accept-if-better converge; predict when it goes downhill (`docs/descent.md`) | Theory | A derivation with a number to check | Predict v8's failure from its gate size and noise before looking | Prediction matches v8 and one new run | saved | Not run |

## C. Analogies from other fields

| ID | Bet | Object | Not GEPA because | Kill test | Bar | Needs | Status |
|---|---|---|---|---|---|---|---|
| C3 | Screening designs (fractional factorial) to find which harness parts matter | Experiment design | Design of experiments | Skill-ablation run in `automationbench_kit/` | Identifies the parts whose removal costs ≥ 3 pts | R | Built, not run |
| C7 | Known-answer controls for the gate (assay controls, mutation testing) | Gate audit | Measurement | v8 gate on planted faults and identical procedures at 50/100/200 cases | Error rates reported | saved | **Done, v10.** R0 at n = 50 accepts 31% of harmful 2–5 pt swaps; smallest judgeable effect 3 pts (n = 50), 2 (n ≥ 100) on average |
| G1 | Mistake-proofing: deterministic pre-finish checks | Checks | Code, not reflection | Share of lost points a check would catch, on traces | ≥ 30% | T | Not run |
| G5 | Compile recurring successful traces into scripts | Scripts | Program synthesis from traces | Share of tasks with a reusable sequence | ≥ 20% | T, R | Not run |
| PBT | Population-based training across harness lineages | Population | **Borderline**: becomes GEPA unless the copy rule is the contribution | Not before M1 | — | R | Not run |

## B. Baselines (GEPA family; required arms, not contributions)

| ID | Arm | Where |
|---|---|---|
| B-base | Base harness | `lab/run_base.py` |
| B-k | Best-of-k at matched compute | `automationbench_kit/`, Phase 1 (missing on `phase1-harness-eval`) |
| B-H2 | Harness² | `lab/`, `phase1-harness-eval` |
| B-MH | Meta-Harness | `lab/arm_meta_harness.py` |
| B-RSI | This repo's verifier-gated loop | `lab/arm_rsi.py` |
| B-diff | `lab/diffusion_proposer.py` (LLM edits chosen file pairs) | `lab/` |
| B-E5 | Plain data: same information handed to the proposer directly | `pilot/` v6 arm A |

---

## Results already on file

| Trial | Direction | Result |
|---|---|---|
| v3–v4 | Verifier-first; question selection | Questions +9.5; machinery +0.6; disciplined selection −1.0 |
| v5 | Label-free mistake flags | Disagreement finds 54% of mistakes in 3.5% of mail, only with questions |
| v6 | Archive depth; world-model reviewer | Archive +13.3; reviewer +0.1 |
| v7 | Questions on archive; routing; latents | +2.7 (under bar); routing 11.7% catches 95%; latents lost |
| v8 | Loop vs one shot | One shot 0.943 vs loop 0.888; gate rejected +8 and +14 rounds |
| v9 | Diffusion-style corrupt-and-repair (prompt level) | Repair 9/9; transfer +1.4 (bar +3) |
| v10 | Gate size (C7), v8 decisions (C1), routing guarantee (G2) | P1–P3 held; P4, P5 not; see `pilot/RESULTS_v10.md` |
