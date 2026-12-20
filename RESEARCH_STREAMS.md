# Research streams: what to borrow from diffusion, world models and other fields

> **2026-12-14: `DIRECTION.md` supersedes this file where they conflict.** Directions and their tests are tracked in `STREAM_REGISTRY.md`. The GPU / open-weights phase is now in scope.

_Working document, 2026-12-05. It records what the project has found, what the literature already covers, and
every stream worth exploring. No stream below has been run on a real agent benchmark. Quoted results come either
from our own pilot (a synthetic environment) or from published papers._

_How far to trust the literature notes: entries marked ✓ in section 8 were checked on 2026-12-05 against the
paper's abstract page or a search snippet. Unmarked entries were found earlier in the project and were not
re-checked. Almost everything was read at abstract level only, and two papers changed their numbers between
versions. Read a paper in full before citing it. Nothing here is a novelty claim._

---

## 1. Summary

### 1.1 The short version

Every harness-improvement system does five jobs: observe what happened, diagnose the cause, propose an edit,
select the edits that really helped, and deploy the result (section 2.6). Our pilot points to proposing as the
easy job and selecting as the weak one, and several papers say the same.

Each analogy we have discussed comes in two versions. One aims at proposing: train or prompt a better improver.
The other aims at the weak jobs. The second is cheaper and it is where our evidence points, so it comes first.

| Analogy | Version aimed at proposing (later) | Version aimed at the weak jobs (first) |
|---|---|---|
| Diffusion: corrupt, then repair | Train a harness editor on corruption and repair pairs (A1, F1) | Use corruptions with known effects to test the accept rule and the failure detectors (C7, G7) |
| World models | Learn latent dynamics, train in imagination (B2, B6) | Replay a run from a saved state with one action changed to find the decisive step (B5). Forecast the hidden grade before finishing (B1). Write down tool behavior that surprised the agent (B3) |
| Embeddings and latent space | Search for edits in a latent space (C5) | Group failures (D1). Find the first step where a passing and a failing run of the same task differ (D2) |
| Acquisition functions | Choose the next edit to try | Choose where evaluation budget goes: which failure cluster (C2), which tasks (C9), which close call gets another seed (C1) |
| Adapters | Train soft prompts (E2) | Small modules loaded on demand, each checked for whether it fires and earns its place (E1, C8, E4) |

Forty streams follow. That is a map, not a plan. Our budget covers three or four of them done properly.

### 1.2 Direct answers

**Should we analyze the embedding space?** Yes, in a specific order, and it costs almost nothing once traces exist.
1. Start with structured groupings, not embeddings. On our pilot a plain confusion table matched the hidden failure
   causes better than any embedding (0.75 against 0.33–0.49). See D1.
2. Then embed model-written summaries of each failure, not raw traces.
3. The most useful analysis is D2: take runs of the same task that passed on one seed and failed on another, and
   find the first step where they differ.
4. There is nothing to analyze yet. We have no agent traces, and neither AutomationBench nor the Harness² release
   ships any (checked 2026-12-05). The first baseline run produces them.

**Do ideas from harness adapters carry over?** Mostly yes (E1–E4).
- Published adapter-style work: Skill Adapter stores adjustments linked to general skills and routes them per
  subtask. Turbo Harness writes a per-task patch on top of a global harness. JIT-Agent generates a harness for
  the task at hand.
- What carries over from LoRA-style adapters: a frozen core, small swappable modules with a size cap, loading on
  demand, pruning.
- What does not: there is no gradient, module effects do not add up, and a module is tied to the model that
  executes it, as a LoRA is tied to its base model.
- One paper sometimes cited for "harness adapters" (Dual-Loop Agent Specialization) rests on a six-instance study.

**Are there diffusion analogies we could use to train a model?** Three (A1–A4, F1).
- Corrupt-and-repair pairs as free training data for a harness editor. This is published for programs. A search on
  2026-12-05 did not find it for harness editors. Our prompt-level test (v9) did not transfer, and the
  corruptions have to look like real failures. A benchmark of 200 real harness bugs now exists and is a better
  source of faults than planting them by hand.
- A noise schedule becomes a curriculum and an edit-size schedule.
- Guidance becomes a strength dial for the system prompt. This one needs no training, but it needs token scores.

All of the trained versions need open weights and GPUs.

**Which world-model techniques are worth exploring?** In order of readiness (B1–B6):
- Counterfactual replay to find the decisive step (B5). This is the best-supported "backprop equivalent".
- A written world model of the tools, learned from surprises in the traces (B3). No GPU.
- Forecasting the hidden grade before finishing (B1), tested offline first.
- Outcome predictors as a cheap stand-in for rollouts (B2). This needs far more data than we have.

**What about acquisition functions and latent space?** The literal combination exists: Bayesian optimization in
the latent space of a soft prompt. It suits short prompts with cheap, quiet evaluation. A whole harness with
expensive, noisy evaluation is a poor fit (C5). The part that transfers is the acquisition idea applied to
evaluation budget (C1, C2, C9). HARBOR is the published version for harness feature flags.

**What else, from outside the field?** Experimental design (C3), sequential statistics (C1), assay-style controls
(C7), psychometrics (C9), case-based reasoning (E5), conformal risk control (G2), compilers and library learning
(G5), mistake-proofing (G1) and chaos engineering (G7).

### 1.3 All streams at a glance

Job = which of the five jobs the stream serves.

Needs: saved = our saved pilot data, T = agent traces, R = new rollouts, N = hundreds of tasks or more,
GPU = open weights and training compute.

Rating:
- Free now: no spend, runs on saved data.
- Free with traces: an analysis on the first baseline run.
- Design change: changes an experiment we already plan, at no extra cost.
- Cheap test: a few hundred to a few thousand task episodes on a cheap executor.
- Later: worth doing once something upstream has worked.
- Park: needs GPUs, far more data, or a separate project.

| ID | Stream | Borrowed from | Job | Needs | Rating |
|---|---|---|---|---|---|
| A1 | Corrupt-and-repair as training signal | Diffusion | Propose | R | Cheap test (built) |
| A2 | Edit-size schedule and fault curriculum | Diffusion | Propose | R | Later |
| A3 | Masked-diffusion editor for multi-site edits | Diffusion | Propose | GPU | Park |
| A4 | Guidance: a strength dial for the harness | Diffusion | Deploy | T, open weights | Later |
| A5 | Denoise the trajectory, not the harness | Diffusion | Diagnose | R | Folded into B5, F2 |
| B1 | Forecast the product before finishing | World models | Observe | T | Free with traces (offline part) |
| B2 | Outcome predictor instead of rollouts | World models | Select | N | Later |
| B3 | Written world model of the tools | World models | Observe | T, R | Cheap test |
| B4 | Simulated environment for screening | World models | Select | R | Park |
| B5 | Counterfactual replay for blame | World models, causal inference | Diagnose | R | Cheap test |
| B6 | Latent dynamics model of agent runs | World models | Diagnose | GPU, N | Park |
| C1 | Noise-aware accept or reject | Statistics, bandits | Select | saved | Free now |
| C2 | Spend budget by failure cluster | Acquisition functions | Select | T | Later |
| C3 | Screening designs for which parts matter | Experimental design | Diagnose | R | Design change |
| C4 | Quality-diversity archive | Evolutionary computation | Select | R | Later |
| C5 | Acquisition in a latent space of prompts | Bayesian optimization | Propose | open weights, N | Park |
| C6 | Which question to ask the operator | Active learning | Observe | operator | Park |
| C7 | Known-answer controls for the gate | Mutation testing, assay controls | Select | saved | Free now |
| C8 | Activation checks and surrogate endpoints | Clinical trials, experiments | Select | T | Design change |
| C9 | Informative-task selection | Psychometrics | Select | T (2+ seeds) | Free with traces |
| D1 | Failure clustering | Embeddings | Diagnose | T | Free with traces |
| D2 | First-divergence analysis on run pairs | Sequence alignment | Diagnose | T (2+ seeds) | Free with traces |
| D3 | Embeddings of harness edits | Embeddings | Propose | none | Later |
| D4 | Task embeddings for routing | Embeddings | Deploy | N | Later |
| D5 | Activation probes and steering | Interpretability | Observe | GPU, open weights | Park |
| E1 | Harness adapters loaded on demand | PEFT adapters | Deploy | R | Cheap test |
| E2 | Soft prompts: a differentiable harness | Prompt tuning | Propose | GPU, open weights | Park |
| E3 | Strong model writes, weak model executes | Distillation | Propose | R | Design change |
| E4 | Pruning | Network pruning, compilers | Deploy | T, R | Design change (with C3) |
| E5 | Case memory as the plain-data baseline | Case-based reasoning | Propose | R | Cheap test |
| F1 | A trained harness editor | RL, diffusion pretraining | Propose | GPU, N | Park (design now) |
| F2 | Hindsight relabeling | RL | Propose | T | Later |
| F3 | Breaker and fixer self-play, task co-evolution | GANs, open-ended learning | Propose | GPU, N | Park |
| G1 | Deterministic pre-finish checks, verify and retry | Mistake-proofing | Observe | T, R | Free with traces (analysis part) |
| G2 | Risk-controlled routing to a person | Conformal prediction | Deploy | saved, then T | Free now |
| G3 | Delta debugging and bisection | Software engineering | Diagnose | R | Later |
| G4 | Drift monitoring after deployment | Statistical process control | Deploy | production | Later |
| G5 | Compile recurring traces into scripts | Compilers, program synthesis | Propose | T, R | Cheap test |
| G6 | Reliability patterns as candidate habits | Distributed systems | Propose | R | Folded into A1 |
| G7 | Fault injection into the environment | Chaos engineering | Observe | R | Later |

### 1.4 Suggested order

Full version in section 6.
1. **Free now, on saved data:** C1, C7 and G2. No model calls.
2. **Get traces:** one baseline run on a real agent benchmark, two seeds. Most streams are blocked on it.
3. **Free analyses on those traces:** C9, D1, D2, B1 (offline) and G1 (labeling).
4. **Design changes before any paid experiment:** C3, C8, E3, E4.
5. **Then one or two paid streams,** chosen by what the traces show: B3, B5, A1, E5, G5 or E1.
6. **Open weights and GPUs,** only if that phase is in scope: F1, A3, A4, D5, E2, B2.

---

## 2. What we have so far

### 2.1 Goal

Build an effective harness for agentic operations workflows, and a method for improving it that holds up against
published harness optimizers. The method work is aimed at a paper. The repository is public and firm-agnostic.

### 2.2 Results to date

All on the synthetic pilot (env2: holding-confirmation emails, a simulated operator, 2,000 fresh emails per
policy) unless noted. Details in `RETRO.md` and `pilot/RESULTS_v*.md`.

| Trial | Question | Result |
|---|---|---|
| v3–v4 | Do operator answers or the machinery around them matter? | 15 answers were worth +9.5 points (0.870 to 0.965). The machinery added +0.6. A hand-written question protocol was 1.0 worse overall and 8.3 worse on the held-out policy. |
| v5 | What flags a procedure's mistakes without labels? | Two runs disagree on 3.5% of mail, which holds 54% of the mistakes. Mistakes that every run shares are invisible. Voting adds about 1 point. |
| v6 | Archive depth, questions, reviewer | A 1,600-reply archive beat 25 cases by 13.3 points. A reviewer tool on top added 0.1. |
| v7 | Questions on top of the archive; routing; latents | Questions added 2.7 (under the bar of 3). Sending 11.7% of mail to a person catches 95% of mistakes and leaves 0.999 accuracy. Learned latents lost to derived facts (0.72–0.80 against 0.976). |
| v8 | Improvement loop against one shot | Loop 0.888, one shot 0.943. The 50-case gate rejected two rounds worth +8 and +14 on fresh mail. |
| v9 | Plant faults, repair, transfer | Planted faults were repaired 9 of 9. Transfer to natural failures was not shown (+1.4 against a bar of +3). A one-line hint list did as well as worked examples. |
| SOP-Bench | Is it hard enough? | No. 30/30, 30/30, 22/30, and the misses came from an ambiguity in the benchmark. |

### 2.3 Analogies already tested

| Analogy | What we did | What we learned |
|---|---|---|
| Markov process | Asked whether the next edit depends only on the current harness | Our loop was Markov by construction, and published methods are not. An edit-log arm is built (v8.1) and not run. |
| Backpropagation | Spectrum-based blame on planted faults (v9) | The faulty line was in the top 3 in 3 of 6 cases. It finds wrong thresholds and misses missing checks. |
| Diffusion | Corrupt a working procedure, repair, transfer (v9) | Repair is easy, transfer was not shown, and hand-planted faults leave fingerprints. |
| Latent space | Learned latents against derived facts; clustering mistakes (v7) | Derived facts win by a wide margin. A confusion table beats every embedding for grouping mistakes. |
| World-model reviewer | A model trained on the archive reviews the procedure (v6) | +0.1, because every run had already built its own check from the same data. |
| Acquisition function | Which operator questions to ask (v4) | Model-chosen questions beat random by 3.3. A hand-written rule for choosing them hurt. |
| Routing | Flag mail for a person (v5, v7) | The largest effect measured so far is a detection result. |

Three patterns recur (from `RETRO.md`): selection noise has decided more outcomes than proposal quality; plain
information beats machinery built on the same information; lessons were written down without being wired in.

### 2.4 Built and not yet run

- **Edit-log loop (v8.1).** `pilot/v8_build.py` arm `LH` and AutomationBench arm `loophist`. Tests whether the
  proposer needs the history of its own attempts.
- **AutomationBench kit.** `automationbench_kit/`: compile-once against best-of-k against loop, with matched
  compute. Needs an API key and a machine.
- **Skill-ablation experiment.** `automationbench_kit/SKILLS.md`: remove one general habit from a working harness,
  test rediscovery, test transfer to held-out domains. This is the agent-harness version of A1.
- **Phase 1 audit (branch `phase1-harness-eval`).** Base and Harness² are wired against the Harness² code.
  Best-of-4, Meta-Harness and the results parser are still missing.

### 2.5 Three constraints every stream lives with

**Noise and sample size.** The power table in `STATUS.md` says about 100 paired tasks detect differences of
8.5–12 points, and 2,000 tasks detect 2–3.

| Benchmark | Tasks | Smallest effect we can claim |
|---|---|---|
| WorkBuddy-Bench Code and Office, held-out half | about 65 | about 10 points (Code), 15 (Office) |
| AutomationBench test split | 240 | about 5 points with two seeds |
| env2 pilot | 2,000 per policy | 2–3 points, but it is a rulebook, not an agent |

**Reported effect sizes are not uniform, and the executor is a lever.**
- For the setup Phase 1 pins (Gemini 3.5 Flash under OpenCode), the Phase 1 config records gains of 2–5.5
  points for Meta-Harness and Harness² over the base harness.
- Harness² reports its largest WorkBuddy-Bench gain, 11.5 points, with a weaker executor: GLM-5 under OpenCode
  went from 64.2 to 75.7. (The Gemini figure, 72.4 to 77.5, is as read from the paper's table earlier in this
  project.)
- One paper (GSME) reports credited gains of 9 to 15.5 points on sealed tests with a frozen open-weight model.
- A re-run of four published optimizers from one starting point found 1.3–3.6 points on the tasks they tuned
  on, and about 2 on held-out tasks of the same benchmark (`STATUS.md`).

The gap between the last two is the first thing to understand. Candidate explanations: headroom under a weaker
executor, the gating discipline, or the benchmarks. A weaker, cheaper executor would make effects larger and
easier to detect. One adaptation paper adds that small models need enough base capability for this to work. See
E3.

**Compute.** No GPUs. Streams marked GPU need open weights and rented compute, and are Phase 3 at the earliest.

### 2.6 The five jobs

| Job | Question it answers | Our evidence on how hard it is |
|---|---|---|
| Observe | What actually happened, including what the agent cannot see? | Agents usually claim success. Detection worked well on the pilot (v7). |
| Diagnose | Which step or harness part caused it? | Weak: 3 of 6 on planted faults (v9). |
| Propose | What edit fixes it? | Strong when the evidence is in view: 9 of 9 on planted faults (v9). |
| Select | Did the edit really help? | The weakest link: v8 gate, v4 checker. |
| Deploy | Which parts to mount, when to hand off to a person? | Untested on agents. |

Published work points the same way:
- **Select.** GSME's abstract states that "the hard part is not generating changes but knowing which one truly
  helped." HarnessDev reports that evolution gains are unstable and transfer only partly to held-out tasks (in
  its body: development feedback and held-out scores moved the same way 34 of 64 times). An ICML 2026 study
  found 49% of 72 prompt-optimization runs on one model scored below the unoptimized baseline.
- **Diagnose.** Causal Agent Replay cites step-level accuracy of about 14% for model-judge blame on the
  Who&When benchmark.

Most streams in this field work on proposing, which is the job where we have seen the least trouble.

---

## 3. Streams

Each entry gives the idea, what carries over and what does not, the closest published work, our own evidence, the
cheapest first test, and a rating.

### A. Borrowed from diffusion models

#### A1. Corrupt-and-repair as a training signal

- **Idea.** Take a harness that works, damage it, and have the improver restore it. Every pair is labeled for
  free, so practice data is unlimited.
- **Carries over.** Label-free supervision; conditioning the repair on observed outcomes; a path to a trained
  editor (F1).
- **Does not.** Diffusion works because all images share one distribution. Every task has a different "clean"
  harness, so a repair learned on one may be wrong on the next. Examples placed in a prompt also do not accumulate
  the way gradient steps do.
- **Published.**
  - Tree diffusion trains a model to undo small mutations to programs while seeing each program's output, and
    pairs it with search.
  - Break-It-Fix-It found that fixers trained on synthetic breaks transfer poorly to real errors, and added a
    learned breaker.
  - BugPilot makes bugs realistic by having agents add features that break tests by accident.
  - Who&When Pro builds 12,326 labeled failures by replaying a successful run's prefix and then injecting a
    failure.
  - AgentBug-Smith reproduces real harness bugs from open-source agent systems into a live benchmark of 200, and
    distills repair skills from their fixes.
- **Ours.** v9: repair 9 of 9, transfer not shown, fingerprints. The skill-ablation experiment is the fairer
  version: it removes general habits and tests on held-out domains.
- **First test.** Run the built skill-ablation experiment after applying C3, C8 and E3. If faults are planted
  again, draw them from real harness bugs.
- **Rating.** Cheap test (built). The trained version is F1.

#### A2. Edit-size schedule and fault curriculum

- **Idea.** Diffusion refines from coarse to fine. A harness search could make large structural edits early and
  small ones late. For training, go from one fault to many; many faults approaches writing from scratch.
- **Published.** HARBOR's solver uses trust regions. One paper finds more elaborate harnesses are not always
  better, and that a partial harness specifying only the first steps can beat a fully structured workflow.
- **Ours.** The v8 loop had no control over edit size.
- **First test.** In the AutomationBench loop, cap the size of each round's diff on a decreasing schedule and
  compare with no cap.
- **Rating.** Later. It only matters if a loop beats one shot at all, which ours has not.

#### A3. Masked-diffusion editor for multi-site edits

- **Idea.** Diffusion language models fill several masked regions jointly. Fixes that need coordinated changes in
  several harness files could use that.
- **Published.** DiffuCoder (7B) with a reinforcement learning scheme designed for diffusion models. One study
  finds these models edit well when given the correct locations and lose much of that ability when they must
  predict the locations themselves; widening the editable region to be safe makes results worse. That is our
  diagnosis problem again.
- **Does not.** Most harness content is prose. It needs GPUs, an open diffusion model and edit data.
- **First test, before any build.** From Harness² or Meta-Harness edit logs, measure the share of kept edits that
  touch two or more components. If it is small, drop the stream.
- **Rating.** Park.

#### A4. Guidance: a strength dial for the harness

- **Idea.** Classifier-free guidance amplifies the conditioning signal. For a language model, compare the next-token
  scores with and without the system prompt and amplify the difference.
- **Carries over.** Almost literally, and it needs no training.
- **Published.** Classifier-free guidance for language models. A 2026 training-free method contrasts token scores
  under the target system prompt and a default one, amplifies the difference, and reports up to +8.5 strict
  accuracy on the IFEval instruction-following benchmark.
- **Does not.** It needs token scores, so open weights only, and it doubles inference cost. It helps when the agent
  ignores a rule that is present, not when knowledge is missing.
- **First test.** From traces, count failures where the rule was in the harness and was not followed. If that is a
  large share, try the dial on a small open model.
- **Rating.** Later.

#### A5. Denoise the trajectory, not the harness

- **Idea.** Treat a failed run as a corrupted successful run and repair the run.
- **Rating.** Covered by B5 (replay) and F2 (hindsight relabeling).

### B. Borrowed from world models

#### B1. Forecast the product before finishing

- **Idea.** A tool's output rarely shows whether the deliverable is right. Have the agent, or a second model,
  predict the hidden grade before it stops, and mine the cases where the prediction and the grade disagree.
- **Published.**
  - PreVision trains coding agents to forecast the final product at key decision points and reports gains of
    10.4 and 7.7 points on two benchmark groups against agent-only training. Its body reports that the latest
    observation agreed with the hidden result at only about 12% of decision points.
  - Agents are strongly overconfident (one study: 22% success, 77% predicted), and framing self-assessment as
    bug-hunting gave the best calibration.
  - Verbal confidence separates failures well at completion (mean AUROC 0.85) and poorly halfway through (at
    most 0.60). That favors deciding at the end whether to restart over interrupting mid-run.
- **Cautions.**
  - PreVision's gains come from training, not from a check added at run time, and it is coding only.
  - A critic with 0.94 AUROC still cut one model's success by 26 points, because interrupting disrupts runs that
    would have succeeded. That paper proposes a 50-task pilot to learn in advance whether intervening helps.
  - A NeurIPS 2026 paper argues a calibrated failure score cannot say whether intervening helps. It estimates the
    gain from intervening directly, by replaying prefixes with alternative actions.
- **Ours.** v7 routing and v5 disagreement flags. Detection is where we have seen large effects.
- **First test.** No rollouts: on saved baseline runs, ask a model to forecast each score from the trajectory and
  deliverable, framed as bug-hunting. Report ranking quality and calibration. Before any live arm, estimate how
  often a retry fixes a flagged failure and how often it breaks a passing deliverable.
- **Rating.** Free with traces (offline part).

#### B2. Outcome predictor instead of rollouts

- **Idea.** Learn to predict a task's outcome under a candidate harness, and use the prediction to screen edits
  or as a cheap reward. This is training in imagination. Ranking many candidate edits by predicted gain before
  paying for rollouts is the analog of classifier guidance.
- **Published.**
  - In automated ML research, a frozen model predicts how much a proposed change will help, with real experiment
    records in its context, and that prediction is the reward for training a proposer. Highly ranked proposals
    are periodically run for real and the results added to its context.
  - EarlyEval stops evaluation runs early with small classifiers, saving 13–26% of steps at 89–97% accuracy. It
    uses reference-solution features, so it suits evaluation, not deployment.
  - SHOR tests whether an optimizer can rank a harness's components by how much updating them would help, with no
    rollouts, over 182 human-verified scenarios. It reports that ranking skill tracks real improvement.
- **Does not.** It needs thousands of labeled (task, harness, outcome) rows. An audit of early outcome predictors
  found calibration mostly held across agents, with two persistent exceptions that did not show up on a second
  benchmark.
- **Ours.** v6: a learned reviewer added 0.1.
- **Rating.** Later. Feasible only on AutomationBench after several harness variants have been run.

#### B3. A written world model of the tools

- **Idea.** Compare what the agent expected a tool call to do with what it did. Where they differ, write a rule.
  Keep the rules in the harness as notes or code.
- **Carries over.** This is the world-model idea in a form a harness can hold today, with no training.
- **Published.** WALL-E learns such rules without gradients and reports that a few rules suffice, with 15–30%
  higher success in Minecraft and fewer tokens. Its successor turns the rules into code. Harness² already has a
  long-term memory slot in its OpenCode surface.
- **Fit.** AutomationBench simulates business apps with fixed behaviors. Operations systems of record have the
  same kind of quirks.
- **First test.** From baseline traces, collect tool calls that errored or returned something the next step did not
  expect. Compile them into tool notes under the same 700-word cap as the compile arm, and compare.
- **Rating.** Cheap test.

#### B4. A simulated environment for screening

- **Published.** Agents trained in model-simulated tool environments have been reported to rival agents trained
  in real ones (as described in a 2026 survey of text world models). User simulators, by contrast, create an
  "easy mode" compared with 451 real participants: too cooperative and too uniform.
- **For us.** A fidelity ladder: static checks, then simulated tools, then a small real subset, then the full run.
- **Rating.** Park. A faithful simulator is a project of its own, and AutomationBench is already a simulator.

#### B5. Counterfactual replay for blame

- **Idea.** Restore the environment to the moment before step t, change one action, and let the run continue. The
  earliest step where a change flips the outcome is the decisive step. This is a causal test, where embeddings
  only give correlations.
- **Published.**
  - ReplayRCA resets the environment to the state before the flagged step, substitutes the proposed action, and
    lets the same agent continue. It scores a diagnosis by the success rate after the change minus a placebo
    that replays the original action.
  - Causal Agent Replay intervenes on one step, re-executes forward and measures the shift in outcomes.
  - On existing suites, "blame the last step" is right 67–96% of the time, and falls to near chance on failures
    whose decisive step is confirmed by replay.
- **Ours.** Blame was our weakest job (v9). This is the best-supported candidate for a backprop equivalent: it
  assigns blame to one step by computation, though it still does not say how to fix it.
- **Feasibility.** AutomationBench builds its world state from a plain dictionary, so saving and restoring it
  mid-run looks possible. Not tried. WorkBuddy-Bench would need container checkpoints.
- **First test.** 20 failed AutomationBench tasks, a handful of checkpoints each, with a placebo replay at every
  checkpoint.
- **Rating.** Cheap test.

#### B6. Latent dynamics model of agent runs

- **Published.** LeMémoire is a control and robotics model. CodeSkill learns continuous latent skills from
  successful and failed coding trajectories and injects them into a frozen policy as prefixes.
- **Ours.** v7: learned latents lost badly, and more data did not close the gap.
- **Rating.** Park.

One more caution for this group: a January 2026 paper is titled "Current Agents Fail to Leverage World Model as
Tool for Foresight". Giving the agent a world model as a tool is not the same as the agent using it.

### C. Search and selection

#### C1. Noise-aware accept or reject

- **Idea.** Treat keep-or-reject as a statistical test.
  - Compare on the same tasks and seeds.
  - When task sets differ, adjust for task difficulty using baseline scores.
  - Use sequential tests so weak candidates are dropped early and close calls get more runs.
  - Re-measure the champion on fresh seeds. A harness chosen for its score has a score inflated by luck.
  - Never decide on a swing of one or two tasks.
- **Published.**
  - A keep-the-best loop accepted false improvements about one time in five even with 2,000 cases, and a
    finite-sample acceptance rule removed them (REUSE).
  - GSME makes every credit decision in deterministic code: re-run infrastructure failures, require that the
    patch fired, require a paired significance test, and score on a sealed test.
  - Best-arm identification has been applied to prompt selection under a budget.
  - One study of evaluation noise finds run-to-run noise usually exceeds task-sampling noise, so averaging
    repeated runs buys power. Another finds single-run evaluations misranked models 29% of the time.
  - In automated discovery, starting several harnesses, pruning weak ones on early scores and moving compute to
    the survivors beat committing to one.
- **Ours.** The v8 gate rejected the two best rounds.
- **First test.** Free: replay the v8 gate decisions on saved data under a paired, sequential rule, then build the
  rule into both kits.
- **Rating.** Free now.

#### C2. Spend budget by failure cluster

- **Idea.** The arms of the bandit are failure clusters, five to eight of them, and the reward is points recovered
  per dollar. An acquisition rule decides where the next proposal and evaluation go. Weight clusters by frequency,
  severity and how hard they are to detect.
- **Published.** One study split a harness into four slots and found the gain in one (reflection and control).
  Splitting a 64-rollout budget evenly left each slot below the optimizer's minimum, and the gain was never
  captured. HARBOR frames harness configuration as noisy, constrained Bayesian optimization over feature flags,
  with multi-fidelity, cost-aware acquisition.
- **Why it suits small data.** A handful of arms can be learned from a few dozen evaluations. A per-task router
  cannot.
- **Rating.** Later, once D1 gives clusters.

#### C3. Screening designs for which parts matter

- **Idea.** To learn which of seven harness components matter, do not remove them one at a time. Run a fractional
  factorial design: 8 runs with components switched on and off in a balanced pattern. Each component's effect is
  then estimated from all 8 runs.
- **Arithmetic.** One at a time, with the full harness run twice: 9 runs, variance 1.5 units per effect. The
  8-run design: variance 0.5. That is a third of the variance from one fewer run, if interactions are small. A
  16-run design keeps main effects clear of pairwise interactions.
- **What it measures.** The average effect of a component across combinations, not its effect when removed from
  the full harness. Where components overlap, the two differ. A removal test on the survivors settles it.
- **Randomized variant.** Mount a random half of the components on each rollout during normal development and
  regress pass or fail on the on/off pattern. This is the datamodels idea from data attribution, or dropout seen
  as an experiment. It yields attribution from runs already being paid for, at the price of running weaker
  harnesses half the time.
- **Published.** An ICML 2026 study of two-agent pipelines ran full grids with an analysis of variance and found
  no significant interaction between the agents' prompts in any of six conditions. That is the assumption a
  screening design needs. It proposes an $80 pre-test for coupling. WorkRover validates combinations of
  environment repairs by replay. SHarP and the slot-level study use one-at-a-time designs.
- **Ours.** Stage s1 of the skill-ablation experiment removes one skill at a time.
- **First test.** Replace s1 with an 8- or 12-run design at the same cost.
- **Rating.** Design change.

#### C4. Quality-diversity archive

- **Idea.** Keep the best harness per niche (per domain or failure cluster), not one champion.
- **Published.** GSME keys its archive on the kind of defect an edit addresses, not on the tasks it fixes, as a
  guard against overfitting. DarwinX treats the selection rule over the archive as its contribution and names
  interference between task families as the obstacle. GEPA keeps a Pareto pool.
- **Rating.** Later. It becomes E1 once there is a router.

#### C5. Acquisition in a latent space of prompts

- **Idea.** The literal combination of latent space and acquisition function.
- **Published.** InstructZero runs Bayesian optimization with expected improvement over a low-dimensional soft
  prompt of an open model, which writes instructions for a closed model. INSTINCT swaps the surrogate for a neural
  bandit on transformer features.
- **Does not.** Those are short instructions with cheap, low-noise evaluation. A harness edit is long and
  structured, and each evaluation costs dollars and carries several points of noise.
- **What transfers.** Latent diffusion's lesson is to search in a compact space. The harness analog is a small
  set of typed switches and slots, as in HARBOR's feature flags, in place of free text.
- **Rating.** Park for whole harnesses. Possible later for one short slot, such as the wording of a checklist.

#### C6. Which question to ask the operator

- **Ours.** v4: choosing questions matters (+3.3 over random), and a hand-written choosing rule hurt.
- **Rating.** Park until an operator is in the loop again.

#### C7. Known-answer controls for the gate

- **Idea.** Before trusting a keep-or-reject rule, run it on edits whose true effect is known.
  - Negative control: the same harness run again, or a rule reworded without changing its meaning. Any accepted
    "improvement" is a false positive.
  - Positive control: remove a habit known to matter, or plant a fault of known size. Any miss is a false
    negative.
  - The result is the rule's error rates at each effect size, which is what sizes the gate.
- **This is the diffusion idea turned around.** v9 used corruptions to teach the improver. Here the same
  corruptions calibrate the judge, which is the part that has failed us.
- **Published.**
  - REUSE measured the false-acceptance rate of keep-the-best loops.
  - Cortex planted useless and harmful suggestions to test its gate. It kept none, but the agent never opened
    them, so the test showed that unused text is not kept, not that harm is detected.
  - A NeurIPS 2026 method generates small test suites as the keep-or-reject signal for harness rewrites. It
    reports rejecting 57.6% of behavior-changing rewrites against 22.2% for the repository's own tests, at a
    3.8% false-alarm rate.
- **Ours.** The v8 gate was wrong on 2 of 12 decisions, both on the best rounds. v9 built the fault-planting
  tools.
- **First test.** Free on env2, no model calls: run the v8 gate on planted faults of known size and on identical
  procedures, at 50, 100 and 200 gate cases. Report how often it decides correctly.
- **Rating.** Free now.

#### C8. Activation checks and surrogate endpoints

- **Idea.** Before paying to measure an edit's effect on outcomes, check that it changed behavior at all. Did the
  new rule fire? Did the agent take the step the edit asked for, on the tasks it targeted? If not, reject with no
  outcome test. Behavior measures are available on every run and are less noisy than pass or fail.
- **Published.** GSME credits a patch only if it fired. Cortex found its planted items were never opened.
  HarnessDev's body reports components never observed running. Phantom Guardrails shows optimizers adding fixes
  for failures that never happened, which a metric that only counts suppressed failures cannot see.
- **Caution.** A behavior can change without the outcome changing. This is a screen, not a verdict.
- **First test.** Log which skill files were opened and which checks ran on every rollout in the kit, and screen
  each candidate edit on those counts.
- **Rating.** Design change.

#### C9. Informative-task selection

- **Idea.** A task the agent always passes or always fails says nothing about a harness edit. Spend evaluation on
  tasks whose outcome can move.
- **Published.** One agent-benchmark study finds that keeping tasks with 30–70% historical pass rates cuts
  evaluation tasks by 44–70% while preserving rankings. Others fit item response models to agent results, choose
  the next task by expected information, and separate model ability from scaffold ability. All of these aim at
  ranking different agents. A search on 2026-12-05 did not find the paired, same-model version for harness edits.
- **Cautions.**
  - Choose tasks on one set of seeds and evaluate on fresh seeds. Otherwise regression to the mean fakes a gain.
  - A result on the subset is not a result on the benchmark. Use it for development and report the paper's number
    on the full held-out set.
  - An edit that unlocks always-failing tasks would be missed, so keep a random sample of those.
- **Ours.** v5: information concentrates in a small share of cases (3.5% of mail held 54% of mistakes).
- **First test.** Free once the baseline has two seeds: count the tasks that flip between seeds, and compute the
  power of a paired test on that subset against all tasks.
- **Rating.** Free with traces.

### D. Representation: embeddings and latent space

#### D1. Failure clustering

- **Idea.** Group failures so a person reads clusters, not hundreds of traces.
- **Published.** AgentRx annotates 170 failed runs with a cross-domain taxonomy and the critical step. Another
  taxonomy lists 41 failure modes and marks each as a model-side, harness-side or environment-side fault. Taxi
  clusters at the step level and scales to millions of steps. A common recipe is to have a model summarize each
  trajectory, then embed and cluster the summaries.
- **Ours.** v7, agreement with the hidden cause of each mistake (1.0 is perfect): confusion table 0.75; clusters in
  derived-fact space 0.49; supervised latent 0.41; raw tool results 0.34; unsupervised latent 0.33; text 0.06.
  Free-form agent traces were not tested.
- **Plan.** Group first by structured keys: failed check, last tool, deliverable type. Then summaries and
  embeddings. Validate against hand labels on about 30 failures.
- **When it pays.** At hundreds of failures. At 20, read them.
- **Rating.** Free with traces.

#### D2. First-divergence analysis on run pairs

- **Idea.** When the same harness passes a task on one seed and fails on another, align the two runs and find the
  first step where they differ. That is a step where the harness leaves behavior undetermined.
- **Published.** In one study, runs of the same task most often diverged at the second step, consistent tasks
  reached 82–87% accuracy against 41–65% for inconsistent ones, and agreement between runs detected failures
  better than the model's stated confidence. A smaller study (10 tasks, 5 runs each) found 71% of one model's
  failures were the same wrong interpretation on every run.
- **Why it matters.** It sorts failures into two kinds that need different fixes. Inconsistent failures can be
  fixed by pinning behavior down. Consistent failures need information the agent lacks. Our v5 result showed the
  same split: disagreement finds half the mistakes and none of the shared ones.
- **Second use.** Give the proposer the passing and the failing run of the same task side by side, not the failure
  alone. Harness² already contrasts runs under different candidate harnesses on the same task.
- **Cost.** Free with two or more seeds.
- **Rating.** Free with traces.

#### D3. Embeddings of harness edits

- **Use.** Detect near-duplicate proposals, retrieve past attempts for the edit log, measure novelty for C4.
- **Rating.** Later. A small add-on to the edit log.

#### D4. Task embeddings for routing

- **Published.** Skill Adapter's routing agent, Turbo Harness's per-task patches, the Harness² library index.
- **Does not.** A learned router needs many tasks per route. Retrieval of the nearest past tasks is the low-data
  version (E5).
- **Rating.** Later, with E1.

#### D5. Activation probes and steering

- **Published.** Linear probes on hidden states predicted eventual failure from the first round of an episode,
  and monitoring behavior alone was consistently weaker. Steering vectors act as a harness in activation space.
- **Does not.** Open weights only, so no frontier API models.
- **Rating.** Park for an open-weights phase.

### E. Adapters and modularity

#### E1. Harness adapters loaded on demand

- **Idea.** A lean core harness plus small modules mounted when a task needs them.
- **Carries over from LoRA.** Small, additive, swappable, built for one domain with the base frozen, with a hard
  size cap.
- **Does not.** No gradient. Module effects are sub-additive. Modules are specific to the executor.
- **Published.**
  - Skill Adapter stores adjustments as adapters linked to general skills, and a routing agent picks skills and
    adapters per subtask. It reports 11.43 points over a skill-learning baseline across three benchmarks, holding
    up with a pool of 1,000 skills.
  - Turbo Harness condenses a finished global search into a playbook, and a trained editor writes a patch for
    each task instance.
  - JIT-Agent is a trained model that generates a harness adapted to the task.
  - Cortex found always-loaded rules did most of the work, and skills helped only when offered alongside the files
    a task touches.
- **Executor dependence.** HarnessDev reports that gains depend strongly on the model executing the harness (in
  its body: with the executor fixed to another model, one of four creator lineages still improved). An ICML 2026
  study likewise found that which prompts matter and which methods work change with the executor. HarnessForge
  treats compatibility between harness and policy as essential and evolves the two together.
- **First test.** After the skill-ablation run: global skills against domain-specific ones, mounted by the known
  domain label. A learned router comes later.
- **Rating.** Cheap test.

#### E2. Soft prompts: a differentiable harness

- **Idea.** With open weights, the instruction part of a harness can be a trained vector, which gives a true
  gradient. Project back to readable text afterwards.
- **Published.** Prompt and prefix tuning; gradient-based discrete prompt optimization that yields readable
  tokens; CodeSkill's latent prefixes (B6).
- **Does not.** It needs open weights, GPUs and a differentiable objective. The result is tied to one model and is
  harder to audit, which matters in regulated operations.
- **Rating.** Park.

#### E3. Strong model writes, weak model executes

- **Idea.** A strong model writes the harness from failures; a cheap model runs the tasks.
- **Published.**
  - A skill service compiled skills from a teacher model's verified traces and raised three weaker executors'
    pass rates by 4.5–18.8 points across three benchmarks, one of them banking tasks.
  - An adaptation study reports its best small-model agent recovering 89.7% of the large model's performance at
    4% of the cost. It works best when the small model has enough base capability and the workflow is repetitive.
  - JIT-Agent reports gains of up to 20.2 points for a mid-sized open model, and Harness² reports its largest
    gain with GLM-5 (section 2.5).
- **Why now.** It is a configuration choice in runs we already plan, and it increases the effect sizes we can
  detect.
- **Rating.** Design change.

#### E4. Pruning

- **Idea.** Remove modules that never fire or do not help.
- **Published.** SHarP disables one module at a time, scores each by its effect on performance and token cost, and
  finds most harnesses it studied keep comparable performance after losing a substantial share of modules.
  SkillZip compresses a skill library 3.46 times by folding recurring fragments into macros that expand on demand.
  HarnessDev's body reports 18 of 108 code components never observed running.
- **First test.** Free by-product of C3, plus the firing counts from C8.
- **Rating.** Design change (with C3).

#### E5. Case memory as the plain-data baseline

- **Idea.** Give the agent the nearest solved cases from the development split as worked examples, with no learned
  rules at all. Any optimizer has to beat this.
- **Published.** This area is crowded. One system reports gains of up to 14.3 points in goal completion on
  held-out AppWorld tasks from memory built out of past trajectories. ExpRAG retrieves past trajectories at run
  time. APEX-EM replays structured past plans. ReasoningBank and Agent Workflow Memory are standard baselines.
  Meta-Harness gives its proposer the raw traces.
- **Ours.** The strongest effects in the pilot were plain data: a 1,600-reply archive at compile time (+13.3) and
  labels given up front (one shot beat the loop). The AutomationBench kit has no retrieval arm, so it lacks the
  baseline our own results say is hardest to beat.
- **Caution.** Only development-split cases may enter the memory. Context cost grows with the number retrieved.
- **First test.** Add a retrieval arm to the kit: the k nearest solved training tasks by task text.
- **Rating.** Cheap test.

### F. Training a model

#### F1. A trained harness editor

- **Published.**
  - Harness-R1 trains a separate 9B "harness engineer": a supervised cold start, then reinforcement learning in
    which each patch is rewarded by fresh reruns of the frozen agent on the same failures. A 9B agent rose from
    44.3% to 53.6% across three benchmarks.
  - Turbo Harness and JIT-Agent train editors or generators (E1).
  - Two papers adapt weights and harness together: Dual-Loop Agent Specialization (six instances) and
    HarnessForge.
  - WorkRover evolves training environments and post-trains the policy, reporting 26.27 points on JobBench over
    its base model.
  - Agent-R² trains a 4B model on synthesized productivity-work data and reports it beating a 235B model on two
    office benchmarks.
- **Where our ideas could add.** Cold-start data from corruption and repair (A1) in place of collected
  demonstrations. A curriculum over the number of faults (A2). Faults drawn from real harness bugs and real
  induction errors (the v9 lesson). A search on 2026-12-05 did not find a paper that pretrains a harness editor on
  synthetic corruptions. That is a lead, not a claim.
- **Cost.** The reward is a real rerun, so thousands of rollouts plus GPUs.
- **Rating.** Park. Design it now so the cheap streams collect the data it would need.

#### F2. Hindsight relabeling

- **Idea.** A failed run still achieved something. Relabel it with the goal it did achieve and use it as a
  positive example. For harness edits, a rejected edit is a labeled example of a change that causes a regression.
- **Published.** AgentHER relabels failed trajectories this way, expanding its training set about 3.7 times and
  gaining roughly 7–11 points over training on successes only. Hindsight Supervised Learning (ICLR 2026) has an
  auxiliary model list every goal a trajectory achieved.
- **Rating.** Later.

#### F3. Breaker and fixer self-play, task co-evolution

- **Idea.** One model learns to produce realistic faults or harder tasks; the other learns to fix or solve them.
- **Published.** Break-It-Fix-It. GenEnv generates tasks at the agent's level. WorkRover. HERA evolves the harness
  together with new environments and tasks, targeting abstention on infeasible tasks.
- **Why it could matter to us.** Generated tasks would raise the task count, and task count limits every
  comparison we run. The catch is that generated tasks need trustworthy graders.
- **Rating.** Park.

### G. Borrowed from engineering and operations

#### G1. Deterministic pre-finish checks, verify and retry

- **Idea.** Mistake-proofing. Before the agent finishes, run checks on the deliverable that do not depend on a
  model: the file opens, formulas evaluate, tests run, required fields are present. On failure, send the agent back
  once with the check output.
- **Published.** Agent-R² describes agents producing plausible-looking deliverables before grounding or verifying
  them. The end of a run is the right moment to check (B1). A security framework turned prompt constraints into
  verifiable ones and paid for its strict gate with a 77% completion rate.
- **Caution.** A retry can break a passing deliverable. The 50-task pilot from B1 is the way to find out first.
- **Ours.** Detection effects in v5 and v7.
- **First test.** Label each baseline failure as check-catchable or not. Replay candidate checks on saved
  deliverables for precision and recall. Only then a paired retry arm.
- **Rating.** Free with traces (analysis part).

#### G2. Risk-controlled routing to a person

- **Idea.** Turn any failure detector into a guarantee: choose the threshold on a calibration set so that the error
  rate among automated cases stays under a stated budget, and send the rest to a person. In operations terms the
  output is a straight-through rate at a fixed error budget.
- **Published.**
  - CORA applies conformal risk control to an agent's proposed actions. A guardian model scores risk, a
    calibrated threshold decides execute or abstain, and the user sets the risk budget (mobile GUI tasks).
  - Conformal Arbitrage sets a threshold between a primary model and a guardian, which can be a person.
  - One study uses disagreement between repeated runs as the uncertainty signal for selective prediction.
  - "Oversight Has a Capacity" models reviewer fatigue and finds that escalating more to a tired reviewer can
    reduce safety, so the best guard escalates less than everything.
  - A deployed system automated 45% of sessions above a precision threshold.
- **Ours.** v7: 11.7% routed, 95% of mistakes caught. `STATUS.md` already names "share answered at a fixed
  precision" as the number operations needs.
- **First test.** Free on v7 data: compute the routing curve with a conformal threshold and report coverage at
  fixed risk. Then the same on agent traces.
- **Rating.** Free now.

#### G3. Delta debugging and bisection

- **Idea.** When a harness version regresses, shrink the diff to the smallest change that still causes the
  regression, or bisect across versions. Combine with C1 because each test is noisy.
- **Rating.** Later. Tooling for any loop.

#### G4. Drift monitoring after deployment

- **Idea.** Control charts on pass rate, routing rate and check failures, to catch drift in the tools or the mail.
- **Rating.** Later. A production concern.

#### G5. Compile recurring traces into scripts

- **Idea.** A compiler turns hot paths into fast code. Do the same with tool-call sequences that recur in passing
  runs: turn them into scripts the agent calls. Fewer steps means fewer chances to fail.
- **Published.** A production skill service compiles verified task attempts into versioned skills behind admission
  gates (the same paper as in E3). DreamCoder and Stitch are the program-synthesis ancestors.
- **Ours.** On the pilot, the part of the work that could be code was best done as code.
- **First test.** On AutomationBench, compile the most frequent sequences from passing runs into helper scripts
  and compare with the compile arm.
- **Rating.** Cheap test.

#### G6. Reliability patterns as candidate habits

- **Idea.** Read before write, verify after write, preview before an irreversible write, make retries safe to
  repeat, undo on partial failure.
- **Use.** Seed these as candidate skills in A1 and let C3 measure which matter.
- **Rating.** Folded into A1.

#### G7. Fault injection into the environment

- **Idea.** Make tools fail on purpose in runs that would otherwise pass: a timeout, stale data, a wrong value, a
  write that silently does nothing. This produces failures with known causes, which detectors (B1, G1) and blame
  methods (B5) need for testing. It also measures how robust the harness is.
- **Published.** Who&When Pro (A1). A NeurIPS 2026 poster forecasts task failures through adaptive fault
  injection.
- **Fit.** AutomationBench simulates the apps, so faults can be injected at the tool layer.
- **Caution.** The v9 lesson applies: injected faults can be easier to spot than natural ones.
- **First test.** Three fault types on 30 passing tasks. Measure detector recall and whether the harness recovers.
- **Rating.** Later, after B1 or G1 shows promise.

---

## 4. Smaller ideas, not yet streams

- **Meta-learning.** Optimize the base harness for how fast it adapts, not for its score. Turbo Harness and
  JIT-Agent are the published forms.
- **Failure-mode register.** Score each failure cluster by severity, frequency and detectability, as in FMEA, and
  optimize for the worst cases, not the mean.
- **Population-based training.** Run several harness lineages and periodically copy the best over the worst.
- **Return-conditioned prompting.** Condition the agent on the outcome it should reach, as decision transformers
  do.
- **Optimization with no labels.** One paper optimizes a harness from past trajectories alone, selecting by the
  agent's own pairwise preference, and reports SWE-Bench Pro rising from 59% to 78% in one round. Our v5 result
  on label-free gates was weak, so read this one skeptically.
- **Shrinkage across edits.** Pool the noisy effect estimates of similar edits, as meta-analysis does, before
  deciding on any one of them.
- **A running state file.** Have the harness keep an explicit record of what has been changed and verified. This
  is a belief state in world-model terms, and ordinary practice in agent harnesses.

---

## 5. Things the literature warns about

- **Selecting on development data predicts held-out results poorly.** HarnessDev.
- **Optimization can be a coin flip.** In one ICML 2026 study, 49% of 72 prompt-optimization runs on one model
  scored below the unoptimized baseline. It proposes a quick headroom test before optimizing at all.
- **Optimizers fix failures that did not happen.** Phantom Guardrails.
- **Accurate failure prediction can make results worse.** The 0.94-AUROC critic in B1.
- **Gains depend on the executor.** HarnessDev, HarnessForge.
- **More harness is not always better.** Partial harnesses can beat full ones (A2), and many modules are
  redundant (E4).
- **"Blame the last step" looks accurate and is not.** Structural baselines (B5).
- **Simulated users are easier than real ones.**
- **A control can pass for the wrong reason.** Cortex's planted items were rejected because nothing opened them.
- **Numbers move between paper versions.** Cite the version.

---

## 6. Suggested order

**Step 1. Free now, on saved data.**

| Stream | Output |
|---|---|
| C1 | A paired, sequential accept rule, checked against the v8 gate decisions |
| C7 | The v8 gate's error rates on planted faults and on identical procedures, at 50, 100 and 200 cases |
| G2 | A routing curve with a risk guarantee on v7 data |

**Step 2. Get traces.** One baseline run on a real agent benchmark, two seeds. On WorkBuddy-Bench use the
development half only. Consider a weaker executor (E3). This is also the headroom test: if the baseline leaves
little to gain, change the executor or the benchmark before optimizing anything.

**Step 3. Free analyses on those traces.**

| Stream | Output |
|---|---|
| C9 | The share of tasks whose outcome can move, and the power of a test on that subset |
| D1 | Failure groups, validated on about 30 hand labels |
| D2 | Each failure tagged consistent or inconsistent, with the first divergent step |
| B1 | Ranking quality and calibration of a pre-finish forecast on saved runs |
| G1 | Share of lost points a deterministic check would catch |

**Step 4. Design changes to experiments already built.** C3 and E4 in the skill-ablation run; C8 logging in the
kit; E3 as the executor choice; the edit-log arm (v8.1).

**Step 5. One or two paid streams, chosen from step 3.**

| If the traces show | Run |
|---|---|
| Many tool surprises | B3 |
| Failures with no clear cause | B5 |
| Recurring successful sequences | G5 |
| Removing a habit costs several points | A1, then E1 |
| Most lost points are check-catchable | G1 live arm, with G2 |
| In every case | E5 as the baseline arm |

**Step 6. Open weights and GPUs.** F1 with A1 and A2 as its data and curriculum; A3; A4; D5; E2; B2.

---

## 7. Open decisions

1. **Development benchmark.** WorkBuddy-Bench has the published comparisons and about 65 tasks per half.
   AutomationBench has about 600 tasks, and no published optimizer results on it have turned up in our searches. Method
   development needs the task count; the paper needs the comparison.
2. **Executor.** Whether to develop on a weaker, cheaper model for headroom.
3. **Open weights.** Whether a GPU phase is in scope. It decides if step 6 is worth designing for now.
4. **Operator in the loop.** Our strongest pilot result was operator answers. Benchmarks have no operator.
5. **Paper framing.** A new optimizer, or a measurement paper on where harness gains come from and how to credit
   them. The second is closer to what our results support so far. GSME is the nearest published work to it and
   should be read in full first.

---

## 8. Sources

✓ = the title and the claim used here were checked on 2026-12-05 against the abstract page or a search snippet.
Unmarked entries were seen in search results between 2026-11-19 and 2026-12-05 and not re-checked; their titles
may be shortened.

**Harness optimization and evaluation**
- ✓ [Self-Evolving Agent Harnesses via Gated Semantic Quality-Diversity (GSME)](https://arxiv.org/abs/2607.13683)
- ✓ [Harness²: Recursive Agent Harnessing for an Open World](https://arxiv.org/abs/2610.14224)
- ✓ [HarnessDev: Can LLMs Create and Evolve Their Own Agent Harness?](https://arxiv.org/abs/2609.01437)
  (abstract checked; the counts quoted are from the paper body, as read earlier in this project)
- ✓ [Prompt Optimization Is a Coin Flip: Diagnosing When It Helps in Compound AI Systems](https://arxiv.org/abs/2604.14585)
- ✓ [Harness-R1: Learning to Edit Executable Runtime Harnesses from Agent Failure Trajectories](https://arxiv.org/abs/2608.02276)
- ✓ [Turbo Harness: Instance-Adaptive Harness Optimization](https://arxiv.org/abs/2609.40330)
- ✓ [JIT-Agent: Scaling Harness Intelligence via Just-in-Time Harness Evolution](https://arxiv.org/abs/2608.25593)
- ✓ [HARBOR: Automated Harness Optimization](https://arxiv.org/abs/2604.20938)
- ✓ [HarnessForge: Joint Harness and Policy Evolution for Adaptive Agent Systems](https://arxiv.org/abs/2606.01779)
- ✓ [Where Does Harness-Optimization Value Live? Localized Gains and the Budget-Splitting Trap](https://arxiv.org/abs/2609.02889)
- ✓ [Better Harnesses, Smaller Models: Building 90% Cheaper Agents via Automated Harness Adaptation](https://arxiv.org/abs/2607.08938)
- ✓ [Automated Discovery Has No Universally Superior Harness](https://arxiv.org/abs/2607.18235)
- ✓ [Harnesses for Inference-Time Alignment over Execution Trajectories](https://arxiv.org/abs/2605.21516)
- ✓ [Towards Direct Evaluation of Harness Optimizers via Priority Ranking (SHOR)](https://arxiv.org/abs/2605.22505)
- ✓ [Phantom Guardrails: When Self-Improving Agent Harnesses Fix Failures That Never Happened](https://arxiv.org/abs/2607.13083)
- ✓ [Evolving Agents in the Dark: Retrospective Harness Optimization via Self-Preference](https://arxiv.org/abs/2606.05922)
- ✓ [Cortex: Measurement-Gated Evolution and Pruning of Coding-Agent Skills and Rules](https://arxiv.org/abs/2610.14216)
- ✓ [DarwinX: Evolving Agent Harnesses Through Natural Selection](https://arxiv.org/abs/2608.07545)
- ✓ [Small but Mighty: Test Suites for Self-Evolving Agents via Quality-Diversity Evolutionary Search](https://neurips.cc/virtual/2026/175791)
- [Meta-Harness](https://arxiv.org/abs/2603.28052)
- [Harness Learning Enables Generalizable Test-Time Adaptation](https://arxiv.org/abs/2609.35738)
- [HarnessX](https://arxiv.org/abs/2606.14249)
- [ModHarness-RL](https://arxiv.org/abs/2611.18533)
- [Self-Harness](https://arxiv.org/abs/2606.09498)
- [HarnessFix](https://arxiv.org/abs/2606.06324)
- [Grow the Harness, Not the Context](https://arxiv.org/abs/2609.26760)
- [Harnesses That Improve Themselves: A Unifying Framework](https://arxiv.org/abs/2611.22299)
- [From Agent Failures to Text Policies](https://arxiv.org/abs/2607.20668)
- [ParetoSaddler](https://arxiv.org/abs/2611.02079)
- [A study of credit assignment in harness evolution for games](https://arxiv.org/abs/2605.24539)
- From `STATUS.md` (searched 2026-11-19): [RRSI](https://arxiv.org/abs/2609.24972),
  [Rethinking the Evaluation of Harness Evolution](https://arxiv.org/abs/2607.12227),
  [REUSE](https://arxiv.org/abs/2609.33180),
  [Bertran, Roth, Wu on validation overfitting](https://arxiv.org/abs/2606.11045),
  [What Does a Harness Repair?](https://arxiv.org/abs/2610.05533),
  [SynAct](https://arxiv.org/abs/2610.12651),
  [Learning Selective LLM Autonomy from Copilot Feedback](https://arxiv.org/abs/2604.23855)

**Diffusion, guidance, corruption and repair**
- ✓ [How Should Diffusion Language Models Edit Code?](https://arxiv.org/abs/2609.38257)
- ✓ [Steer Model beyond Assistant: Controlling System Prompt Strength via Contrastive Decoding](https://arxiv.org/abs/2601.06403)
- ✓ [Who&When Pro: Can LLMs Really Attribute Failures in AI Agents?](https://arxiv.org/abs/2607.09996)
- ✓ [AgentBug-Smith: Automatically Reproducing Real-World Harness Bugs in Agentic Systems](https://arxiv.org/abs/2609.37864)
- [Diffusion on Syntax Trees for Program Synthesis](https://arxiv.org/abs/2405.20519)
- [DiffuCoder](https://arxiv.org/abs/2506.20639)
- [Discrete Diffusion Models: A Unified Framework](https://arxiv.org/abs/2607.13431)
- [Corrective Diffusion Language Models](https://arxiv.org/abs/2512.15596)
- [Diff Diffusion](https://arxiv.org/abs/2610.17831)
- [Stay on Topic with Classifier-Free Guidance](https://arxiv.org/abs/2306.17806)
- [Break-It-Fix-It](https://icml.cc/virtual/2021/oral/10474)
- [BugPilot](https://arxiv.org/abs/2510.19898)
- [Forecasting Task Failures through Adaptive Fault Injection](https://neurips.cc/virtual/2026/poster/149975)

**World models, forecasting and calibration**
- ✓ [Predict the Product, Not the Observation: Product-Level World Models for Coding Agents (PreVision)](https://arxiv.org/abs/2612.04946)
  (abstract checked; the 12% figure is from the paper body)
- ✓ [Last Step Matters: Early Uncertainty Cannot Predict Failure in Long-Horizon Agents](https://arxiv.org/abs/2608.29685)
- ✓ [Accurate Failure Prediction in Agents Does Not Imply Effective Failure Prevention](https://arxiv.org/abs/2602.03338)
- ✓ [Calibration Is Not Control: Intervention Value for LLM-Agent Oversight](https://neurips.cc/virtual/2026/poster/149357)
- ✓ [Language Models Learn to Improve Language Models](https://arxiv.org/abs/2610.23344)
- ✓ [EarlyEval: Cheaper Agent Evaluation via Early Outcome Prediction](https://arxiv.org/abs/2609.02783)
- ✓ [Testing-Driven Reliability Audit of Trajectory-Based Early Outcome Prediction for LLM Agents](https://arxiv.org/abs/2609.25647)
- ✓ [Mind the Sim2Real Gap in User Simulation for Agentic Tasks](https://arxiv.org/abs/2603.11245)
- [Agentic Uncertainty Reveals Agentic Overconfidence](https://arxiv.org/abs/2602.06948)
- [WALL-E](https://arxiv.org/abs/2410.07484) and [WALL-E 2.0](https://arxiv.org/abs/2504.15785)
- [CWM: Code World Model](https://arxiv.org/abs/2510.02387)
- [Debugging Code World Models](https://arxiv.org/abs/2602.07672)
- [Self-Improving Agents with World Model Predictive Paths](https://arxiv.org/abs/2610.28945)
- [WMLLM: Predict-Then-Act World Modeling](https://arxiv.org/abs/2609.01608)
- [MLE-World](https://arxiv.org/abs/2610.37175)
- [Current Agents Fail to Leverage World Model as Tool for Foresight](https://arxiv.org/abs/2601.03905)
- [Agentic World Modeling (survey)](https://arxiv.org/abs/2604.22748)
- [Text World Models for LLM-based Agents (survey)](https://arxiv.org/abs/2606.09032)
- [EnvSimBench](https://arxiv.org/abs/2605.07247)
- [LeMémoire](https://arxiv.org/abs/2611.38780)
- [Towards a Science of AI Agent Reliability](https://arxiv.org/abs/2602.16666)

**Selection, statistics and acquisition**
- ✓ [Efficient Benchmarking of AI Agents](https://arxiv.org/abs/2603.23749)
- ✓ [Agent Psychometrics: Task-Level Performance Prediction in Agentic Coding Benchmarks](https://arxiv.org/abs/2604.00594)
- ✓ [Task-Efficient Agent Evaluation Using Cached Traces](https://arxiv.org/abs/2611.06803)
- [Best Arm Identification for Prompt Learning (TRIPLE)](https://arxiv.org/abs/2402.09723)
- [Inference-Aware Prompt Optimization (PSST)](https://arxiv.org/abs/2508.10030)
- [Measuring All the Noises of LLM Evals](https://arxiv.org/abs/2512.21326)
- [When Does Pairing Seeds Reduce Variance?](https://arxiv.org/abs/2512.24145)
- [Adding Error Bars to Evals](https://arxiv.org/abs/2411.00640)
- [InstructZero](https://arxiv.org/abs/2306.03082)
- [INSTINCT](https://arxiv.org/abs/2310.02905)
- [Hard Prompts Made Easy](https://arxiv.org/abs/2302.03668)
- [RLPrompt](https://arxiv.org/abs/2205.12548)

**Diagnosis, attribution, embeddings and consistency**
- ✓ [ReplayRCA: Measuring Post-hoc Diagnosis and Live Oversight of Agent Failures by Counterfactual Replay](https://arxiv.org/abs/2610.41025)
- ✓ [Causal Agent Replay: Counterfactual Attribution for LLM-Agent Failures](https://arxiv.org/abs/2606.08275)
- ✓ [Structural Baselines Matter for Agent Failure Detection and Attribution](https://arxiv.org/abs/2610.16661)
- ✓ [AgentRx: Diagnosing AI Agent Failures from Execution Trajectories](https://arxiv.org/abs/2602.02475)
- ✓ [Model or Harness? An Interaction-Centric Taxonomy for Localizing Agent Failures](https://arxiv.org/abs/2607.28802)
- ✓ [Taxi: Analyzing Agents at (Real) Scale](https://arxiv.org/abs/2611.31457)
- ✓ [When Agents Disagree With Themselves](https://arxiv.org/abs/2602.11619) (figures from version 2, July 2026;
  version 1 reported different ones)
- ✓ [Consistency Amplifies: How Behavioral Variance Shapes Agent Accuracy](https://arxiv.org/abs/2603.25764)
- ✓ [Doomed from the Start: Early Abort of LLM Agent Episodes via a Recall-Controlled Probe Cascade](https://arxiv.org/abs/2607.06503)
- ✓ [CodeSkill: Latent Skill Abstraction for Long-Horizon Code Agents](https://arxiv.org/abs/2609.33243)
- [Unsupervised Discovery of Failure Taxonomies](https://arxiv.org/abs/2506.06570)
- [On Randomness in Agentic Evals](https://arxiv.org/abs/2602.07150)
- [Agentic Systems Need Multi-Run Evaluation](https://arxiv.org/abs/2611.31266)
- [Human Interventions as Labels](https://arxiv.org/abs/2610.21708)
- [Steering via Contrastive Activation Addition](https://arxiv.org/abs/2312.06681)

**Adapters, skills, memory and training data**
- ✓ [Skill Adapter: Personalized Modification and Online Routing of General-Purpose Skills](https://arxiv.org/abs/2611.17007)
- ✓ [Dual-Loop Agent Specialization: Co-Adapting Policy Weights and Harness Workspace](https://arxiv.org/abs/2611.25380)
- ✓ [SHarP: Saliency-based Pruning of Agent Harnesses](https://arxiv.org/abs/2610.04178)
- ✓ [SkillZip: Contract-Preserving Graph Compression for Scalable Agent Skill Libraries](https://arxiv.org/abs/2608.05604)
- ✓ [Learning by Doing: Autonomously Compiling and Curating Agent Skills from Verified Traces](https://arxiv.org/abs/2611.01386)
- ✓ [Trajectory-Informed Memory Generation for Self-Improving Agent Systems](https://arxiv.org/abs/2603.10600)
- ✓ [ExpRAG: retrieval over past experience trajectories](https://arxiv.org/abs/2603.18272)
- ✓ [APEX-EM: Non-Parametric Online Learning for Autonomous Agents](https://arxiv.org/abs/2603.29093)
- ✓ [AgentHER: Hindsight Experience Replay for LLM Agent Trajectory Relabeling](https://arxiv.org/abs/2603.21357)
- ✓ [Spinning Straw into Gold: Relabeling LLM Agent Trajectories in Hindsight (Hindsight Supervised Learning)](https://openreview.net/pdf/da69e9267374809a5be480e5c619b4a68725576f.pdf)
- ✓ [WorkRover: Scaling Long-Horizon Cowork Agent Training Via Recursive Environment Evolution](https://arxiv.org/abs/2610.18067)
- ✓ [Agent-R²: Scaling Agents for Realistic Productivity Work via Real-Source Data Synthesis](https://arxiv.org/abs/2611.08219)
- ✓ [HERA: Harness-Environment Co-Evolution for Reliable Agentic Abstention](https://arxiv.org/abs/2610.06563)
- [Composing Task-specific Agent Harnesses at Test Time](https://arxiv.org/abs/2609.38912)
- [PluginRSI](https://arxiv.org/abs/2609.32423)
- [EvoMCP](https://arxiv.org/abs/2610.41479)
- [GenEnv](https://arxiv.org/abs/2512.19682)
- Found and not used above: [SkillComposer](https://arxiv.org/abs/2606.06079),
  [SkillGraph](https://arxiv.org/abs/2605.12039), [a survey of agent skills](https://arxiv.org/abs/2606.11435),
  [BREW](https://arxiv.org/abs/2511.20297)

**Checks, gates and routing**
- ✓ [CORA: Conformal Risk-Controlled Agents for Safeguarded Mobile GUI Automation](https://arxiv.org/abs/2604.09155)
- ✓ [Oversight Has a Capacity: Calibrating Agent Guards to a Subjective, Fatiguing Human](https://arxiv.org/abs/2606.08919)
- [SCAFFOLD-CEGIS](https://arxiv.org/abs/2603.08520)
- [CEGAR-Harness](https://zenodo.org/records/23731911)
- [Conformal Arbitrage](https://arxiv.org/abs/2506.00911)
- [Mitigating LLM Hallucinations via Conformal Abstention](https://arxiv.org/abs/2405.01563)
- [Certified Selective Automation of LLM Agent Evaluation](https://arxiv.org/abs/2609.34320)

**Classics referred to by name, from memory and unlinked.** Denoising diffusion, latent diffusion and
classifier-free guidance; Dreamer and JEPA; LoRA, prefix tuning and prompt tuning; hindsight experience replay;
MAP-Elites; DreamCoder and Stitch; datamodels; fractional factorial and Plackett–Burman designs; sequential
probability ratio tests; item response theory; mutation testing; spectrum-based fault localization and delta
debugging; counterexample-guided synthesis; conformal prediction; FMEA and statistical process control; GEPA,
TextGrad, DSPy, Voyager, ReasoningBank and Agent Workflow Memory. Check each before citing.
