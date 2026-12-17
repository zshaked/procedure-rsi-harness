# Seeds, repeated runs and effect sizes in published harness / prompt optimization papers

## Purpose

This note checks how many seeds or repeated runs five related papers used for their headline numbers, and how large their reported gains were. The goal is to compare these with the run noise we measured ourselves. On AppWorld with GLM-5.3, a plain agent's run-to-run SD is about 0.23–0.26 per task (score = fraction of the task's tests passed, 0 to 1) at default temperature, and about 0.16 at temperature 0 via OpenRouter.

Method: a research subagent read the arXiv HTML full text of each paper, using the arxiv.org/html pages listed below. Fetching was done with an automated page reader, and the quotes below come from that reader's extractions. Anything I could not find in the text is marked **NOT CONFIRMED**, together with what I searched for. Nothing here is guessed. Accessed 2026-12-17.

---

## 1. ACE: Agentic Context Engineering

- **Citation:** Qizheng Zhang, Changran Hu, Shubhangi Upasani, Boyuan Ma, Fenglu Hong, Vamsidhar Kamanuru, Jay Rainton, Chen Wu, Mengmeng Ji, Hanchen Li, Urmish Thakker, James Zou, Kunle Olukotun. "Agentic Context Engineering: Evolving Contexts for Self-Improving Language Models." arXiv:2510.04618 (v3, 29 Mar 2026). https://arxiv.org/abs/2510.04618 (HTML: https://arxiv.org/html/2510.04618)
- **Headline benchmarks and model:** AppWorld (TGC/SGC on test-normal and test-challenge) and finance (FiNER, Formula). DeepSeek-V3.1 in non-thinking mode is used for the Generator, Reflector and Curator (Sec. 4.1). The AppWorld baseline is the official ReAct implementation.
- **Headline effect:**
  - Abstract: "+10.6% on agents and +8.6% on finance". The first figure is described as an average over "selected baselines", not as a gain over the ReAct base alone.
  - **Table 1 (AppWorld, %):**

    | Method | Test-Normal TGC / SGC | Test-Challenge TGC / SGC | Avg |
    |---|---|---|---|
    | ReAct | 63.7 / 42.9 | 41.5 / 21.6 | 42.4 |
    | ReAct + ACE (offline, GT labels) | 76.2 / 64.3 | 57.3 / 39.6 | 59.4 |
    | ReAct + ACE (offline, no GT labels) | 75.0 / 64.3 | 54.4 / 35.2 | 57.2 |
    | ReAct + ACE (online, no GT labels) | 69.6 / 53.6 | 66.0 / 48.9 | 59.5 |

    Against ReAct, the gain is +12.5 TGC points on test-normal (offline, GT), +24.5 TGC points on test-challenge (online), and about +17 points on the 4-metric average.
  - **Table 2 (finance accuracy, %):** base 70.7 (FiNER) / 67.5 (Formula), average 69.1. ACE offline with GT reaches 78.3 / 85.5, average 81.9, a gain of +12.8 points on the average.
- **Seeds / runs:** **NOT CONFIRMED (none stated).** I searched the full HTML text, including the appendix, for "seed", "run", "repeated", "averaged", "temperature", "variance", "standard deviation" and "confidence". None of them is reported for the evaluation. The protocol only says "pass@1 accuracy" for offline adaptation, and online adaptation uses "The same shuffled test split ... across all methods" (Sec. 4.1). Every table cell is a single point value. The results read as one run per configuration, but the paper does not say so explicitly.
- **Temperature:** **NOT CONFIRMED.** It is not stated anywhere I searched.
- **Variance / CIs / significance:** None reported.
- **Test set size:** The paper says "All datasets follow the original train/validation/test splits" (Sec. 4.1) but gives no counts. The AppWorld paper (Trivedi et al., arXiv:2407.18901, https://arxiv.org/html/2407.18901) gives "Train (105), Dev (60), Test-N (168)" and Test-C has 417 tasks. Test-normal is therefore 168 tasks, about 56 scenarios, and test-challenge is 417 tasks. The FiNER and Formula test sizes are **NOT CONFIRMED**.

---

## 2. Harness² (Harness^2)

- **Citation:** Ruiyao Xu, Yanfei Chen, Zhongying CuiZhu, Bhavana Dalvi Mishra, Yifei Ming, Han Yu, Rujun Han, Chen-Yu Lee, Tomas Pfister. "Harness^2: Recursive Agent Harnessing for an Open World." arXiv:2610.14224 (v1, 9 Oct 2026). https://arxiv.org/abs/2610.14224 (HTML: https://arxiv.org/html/2610.14224v1)
- **Identification:** Only this arXiv paper carries the title "Harness^2". Related papers that are not it include Self-Harness (arXiv:2606.09498), RSI-Harness (Preprints.org 202612.0332), HASE (arXiv:2607.03935) and RHO (arXiv:2606.05922).
- **Headline benchmarks and models:** WorkBuddy-Bench, JobBench and LAB. The executors are GLM-5 and Gemini 3.5 Flash, run under the OpenCode and Codex initial harnesses, and Claude Opus 4.8 is the default editor (Sec. 3.1–3.2).
- **Headline effect** (abstract: "up to 11.5 points on WorkBuddy-Bench, 4.5 points on JobBench, and 11.8 percentage points on LAB"):

  | Table | Setting | Base | Harness² (k=1) | Gain |
  |---|---|---|---|---|
  | Table 1, WorkBuddy-Bench Avg | GLM-5 / OpenCode | 64.2 ± 1.4 | 75.7 ± 2.2 | +11.5 |
  | Table 1, WorkBuddy-Bench Avg | Gemini 3.5 Flash / OpenCode | 72.4 ± 0.9 | 77.5 ± 2.5 (Meta-Harness 76.4 ± 0.7) | +5.1 |
  | Table 2, JobBench Score | Gemini 3.5 Flash / OpenCode | 31.5 ± 1.1 | 36.0 ± 2.3 | +4.5 |
  | Table 2, LAB Partial pass rate | GLM-5 / OpenCode | 59.6 ± 2.7 | 71.4 ± 2.9 | +11.8 pp |

  Parallel task-level recursion at k=5 adds a further +2.9 to +3.9 points on WorkBuddy and +2.6 to +6.7 on JobBench/LAB. These are reported only as deltas, with no SD.
- **Seeds / runs:** **3 runs.** Sec. 3.1 says: "Main tables report means and standard deviations over three runs, each with a shuffled task order". Appendix B says: "Each reported score is the mean over three independent streams". The Table 1 caption reads "(SD over runs of the per-run average)". The ablations in Sec. 4 report no SD or run count.
- **Temperature:** **NOT CONFIRMED.** It is not stated in the text I searched (main text plus appendix).
- **Variance / CIs / significance:** The paper reports SD over 3 runs of the benchmark-level average. These are run-level SDs of the mean score, not per-task SDs. It reports no CIs and no significance tests. Appendix E.6 acknowledges that "repeated executions [are needed] to distinguish editing effects from outcome variation."
- **Test set size:** WorkBuddy-Bench has 100 tasks (Code 40, Web 35, Office 25, taken from the test halves). JobBench has 34 test tasks and LAB has 100 test tasks (Sec. 3.1).

---

## 3. HarnessWorld

- **Citation:** Jiakang Yu, Yun Chen, Jian Yang, Pinyan Lu, Guanhua Chen. "HarnessWorld: Learning to Look Ahead for Efficient Recursive Self-Improvement of Agent Harnesses." arXiv:2612.15249 (v1, 9 Dec 2026). https://arxiv.org/abs/2612.15249 (HTML: https://arxiv.org/html/2612.15249v1)
- **Headline benchmarks and model:** AppWorld (TGC) and ScienceWorld (Mean Final Score). The backbone for all four roles (Task Agent, Proposer, Behavior Descriptor, World Model) is given as "Qwen3.8-27B" (Appendix B). Qwen3.5-9B is used only for the generalization experiment (Table 7).
- **Headline effect (Table 1):**

  | Benchmark | Initial harness | Full Evaluation | HarnessWorld | Scored executions (Full → HW) |
  |---|---|---|---|---|
  | AppWorld Overall TGC | 33.0 | 61.9 | 63.6 | 8,634 → 3,234 |
  | AppWorld Held-out TGC | 38.6 | 71.9 | 71.1 | |
  | ScienceWorld Overall | 38.0 | 48.6 | 49.5 | 10,440 → 3,960 |

  Against the initial harness, HarnessWorld gains +30.6 TGC on AppWorld and +11.5 on ScienceWorld. Against Full Evaluation it gains only **+1.7** on AppWorld overall, is **−0.8** on AppWorld held-out, and gains **+0.9** on ScienceWorld. The paper's main claim is about efficiency: more than 60% fewer scored executions and 44.2% / 42.9% fewer GPU-hours.
- **The ~0.22 rank correlation:** Table 2 and Sec. 4.3 ("Selection Quality") give HarnessWorld ρ = 0.22, the "highest mean within-pool Spearman correlation between decision scores and observed held-in TGC". The same Table 2 row reports Regret 3.78, Hit@1 60% and MAE 8.39. The correlation is computed within candidate pools between the model's decision scores and *observed held-in TGC*. That is not quite the same thing as predicted versus actual edit gain.
- **Seeds / runs:** **R_eval = 2 rollouts per task**, from Appendix A: "Each task is evaluated using R_eval=2 independent rollouts". Table 4 also lists "Evaluation rollouts per task (R_eval)" as 2. The paper does not state outright that the Table 1 numbers average those 2 rollouts, although the Appendix A protocol defines split-level scores as rollout averages. Evolution runs for T=10 rounds with up to K=4 candidates per round (Sec. 4.1). Each method appears to have been run once (one evolution run). I found no report of repeated evolution seeds, so the number of seeds is **NOT CONFIRMED** (I searched for seed, runs, repeated, trials and averaged).
- **Temperature:** Table 4 sets the Task Agent, Behavior Descriptor and World Model to 0.0 and the Proposer to 0.7.
- **Variance / CIs / significance:** None. I found no SD, CI, significance test or bootstrap.
- **Test set size:** AppWorld uses "90 held-in tasks and 57 held-out tasks" (Sec. 4.1), taken from "the complete official train and dev splits as the held-in and held-out sets, respectively" (Appendix A). The 90 and 57 differ from the 105 and 60 given in the AppWorld paper, and the paper does not explain the difference. "Overall" is the task-weighted average of these two splits, *both of which are used during evolution* (Sec. 4.1), so the headline Overall TGC is not a test-split number. ScienceWorld uses 120 held-in and 60 held-out instances. The official AppWorld test_normal split (168 tasks) is used only in Appendix D / Table 7, where HarnessWorld scores 58.9% TGC.

---

## 4. GEPA

- **Citation:** Lakshya A. Agrawal, Shangyin Tan, Dilara Soylu, Noah Ziems, Rishi Khare, Krista Opsahl-Ong, Arnav Singhvi, Herumb Shandilya, Michael J. Ryan, Meng Jiang, Christopher Potts, Koushik Sen, Alexandros G. Dimakis, Ion Stoica, Dan Klein, Matei Zaharia, Omar Khattab. "GEPA: Reflective Prompt Evolution Can Outperform Reinforcement Learning." arXiv:2507.19457 (v2, 14 Feb 2026). https://arxiv.org/abs/2507.19457 (HTML: https://arxiv.org/html/2507.19457)
- **Headline benchmarks and models:** HotpotQA, IFBench, HoVer and PUPA in the main tables, plus AIME-2025 and LiveBench-Math. The models are Qwen3 8B and GPT-4.1 Mini.
- **Headline effect:**
  - Abstract: GEPA "outperforms GRPO by 6% on average and by up to 20%, while using up to 35x fewer rollouts", and outperforms MIPROv2 "by over 10%". The text elsewhere says "up to 19%".
  - **Table 1 (Qwen3 8B, aggregate):** baseline 45.23, GRPO (24,000 rollouts) 48.91, MIPROv2 47.84, **GEPA 54.85 (+9.62 over baseline, about +5.9 over GRPO)**, GEPA+Merge 52.40.
  - **Table 2 (GPT-4.1 Mini, aggregate):** baseline 53.03, MIPROv2 58.67, **GEPA 65.22 (+12.19)**, GEPA+Merge 66.36 (+13.33).
  - Units are each benchmark's own metric (accuracy or score, %), aggregated by averaging.
- **Seeds / runs:** **NOT CONFIRMED / none stated for the headline tables.** The only seed is a data shuffle: LiveBench-Math is "shuffled (with python random seed 0)" (Appendix E.1). The AIME-2025 test set is built by "repeating each question 5 times" (Appendix E.1), which gives 5 samples per question within a single evaluation rather than independent optimization seeds. A "5 runs per problem" figure appears only in a side experiment (Sec. 5.2, adversarial search with GPT-5 Mini). I searched for seed, runs, repeated, averaged, standard deviation, variance, confidence and significance.
- **Temperature:** Qwen3 8B uses "a decoding temperature of 0.6, top-p of 0.95, and top-k of 20 for training as well as inference", and GPT-4.1 Mini uses "a model temperature of 1.0" (Appendix E.2). Both are non-zero, so sampling is stochastic.
- **Variance / CIs / significance:** None reported for the main results. GRPO hyperparameters were chosen by manual exploration (Appendix E.4).
- **Test set size (Appendix E.1):** HotpotQA 300, IFBench 294, HoVer 300, PUPA 221 (with train/val of 150/300, 150/300, 150/300 and 111/111). LiveBench-Math has 368 questions split equally into train/val/test, so about 122–123 test questions. That last figure is my arithmetic and the paper does not state it.

---

## 5. Meta-Harness

- **Citation:** Yoonho Lee, Roshen Nair, Qizheng Zhang, Kangwook Lee, Omar Khattab, Chelsea Finn. "Meta-Harness: End-to-End Optimization of Model Harnesses." arXiv:2603.28052 (v1, 30 Mar 2026). https://arxiv.org/abs/2603.28052 (HTML: https://arxiv.org/html/2603.28052v1)
- **Identification:** This is the original Meta-Harness paper. Later papers that build on it include AutoDesign (arXiv:2608.13560) and "Elicitation or Expansion?" (arXiv:2610.27889).
- **Headline benchmarks and models:** The proposer is Claude Code with Opus 4.6.
  - **Online text classification** (LawBench, Symptom2Disease, USPTO-50k), with GPT-OSS-120B as the classifier (Sec. 4.1, Table 2).
  - **Retrieval-augmented math**, searched with GPT-OSS-20B and evaluated on 5 held-out models (Sec. 4.2, Table 6).
  - **TerminalBench-2**, with Claude Opus 4.6 and Claude Haiku 4.5 (Sec. 4.3, Table 7).
- **Headline effect:**
  - Text classification: average accuracy is **48.6% vs ACE 40.9% (+7.7 points)**, using 11.4K vs 50.8K context tokens. The best few-shot baseline (all examples) scores 40.8, and zero-shot scores 27.4. On the 9 OOD datasets (Table 5) the result is 73.1 vs 70.2 (+2.9).
  - Math retrieval: average accuracy rises from **34.1% (no retriever) to 38.8% (+4.7 points)**, averaged across 5 held-out models.
  - TerminalBench-2: Opus 4.6 scores **76.4% vs Terminus-KIRA 74.7% (+1.7)**, and Haiku 4.5 scores **37.6% vs Goose 35.5% (+2.1)**. Appendix B.3 says: "Compared to Terminus-KIRA, the discovered harness gains on 7 of 89 tasks."
- **Seeds / runs:**
  - Math retrieval: "pass@1 averaged over three samples per problem" (Table 6 caption and Sec. 4.2), so **3 samples per problem**.
  - Text classification: **NOT CONFIRMED**. No repeated runs are stated.
  - TerminalBench-2: **NOT CONFIRMED**. No trials-per-task count or pass-rate formula is stated. I searched Sec. 4.3, Appendix A/B.3 and the table captions for "trials", "runs", "averaged" and "seed".
  - Search budgets are not repeated runs. Text classification ran 20 iterations × 2 candidates, and the TB2 search ran 10 iterations.
- **Temperature:** **NOT CONFIRMED.** It is not stated in the text.
- **Variance / CIs / significance:** None. I found no SD, error bars, CI or significance test. TB2 search and final evaluation use "the same 89-task benchmark" (Sec. 4.3), so the reported TB2 score is not a held-out evaluation.
- **Test set size:** TerminalBench-2 has 89 tasks. Math retrieval has 200 unseen IMO-level problems (the search set is 250). The text-classification test sizes are **NOT CONFIRMED**: the paper says only "a held-out test set", and Appendix D gives search sets of "50–100 examples".

---

## Summary table

| Paper | Benchmark (headline) | Headline gain | Seeds / runs | Variance reported? | Test tasks | Source |
|---|---|---|---|---|---|---|
| ACE (2510.04618) | AppWorld TGC/SGC, DeepSeek-V3.1; FiNER/Formula | AppWorld avg 42.4 → 59.4/59.5 (+17 pts vs ReAct; abstract "+10.6%" vs selected baselines); TGC test-normal 63.7 → 76.2 (+12.5); finance avg 69.1 → 81.9 (+12.8) | Not stated; single point values, pass@1. Temperature not stated | No | AppWorld test-normal 168, test-challenge 417 (from the AppWorld paper); finance not confirmed | arxiv.org/html/2510.04618 Sec. 4.1, Tables 1–2 |
| Harness² (2610.14224) | WorkBuddy-Bench, JobBench, LAB; GLM-5 / Gemini 3.5 Flash under OpenCode | WorkBuddy 64.2 → 75.7 (+11.5); JobBench 31.5 → 36.0 (+4.5); LAB 59.6 → 71.4 (+11.8 pp) | **3 runs** (shuffled task order) | Yes: SD over 3 runs of the benchmark mean (e.g. ±1.4 / ±2.2); no CI or tests | 100 / 34 / 100 | arxiv.org/html/2610.14224v1 Sec. 3.1, App. B, Tables 1–2 |
| HarnessWorld (2612.15249) | AppWorld TGC, ScienceWorld; Qwen3.8-27B | AppWorld 33.0 → 63.6 vs initial (+30.6) but only +1.7 vs Full Eval (−0.8 held-out); ScienceWorld +0.9 vs Full Eval; selection ρ = 0.22 | **R_eval = 2 rollouts per task**; apparently one evolution run (not confirmed); task-agent temperature 0.0 | No | 90 held-in + 57 held-out (both used in evolution); 168 test_normal only in App. D | arxiv.org/html/2612.15249v1 Sec. 4.1/4.3, App. A, Tables 1, 2, 4 |
| GEPA (2507.19457) | HotpotQA, IFBench, HoVer, PUPA (+AIME, LiveBench); Qwen3 8B, GPT-4.1 Mini | Qwen aggregate 45.23 → 54.85 (+9.62; +5.9 vs GRPO); GPT-4.1 Mini 53.03 → 65.22 (+12.19) | Not stated for main tables; AIME test repeats each question 5×; temperature 0.6 (Qwen) / 1.0 (GPT-4.1 Mini) | No | 300 / 294 / 300 / 221 | arxiv.org/html/2507.19457 Tables 1–2, App. E.1–E.2 |
| Meta-Harness (2603.28052) | Online text classification (GPT-OSS-120B); math retrieval; TerminalBench-2 (Opus 4.6 / Haiku 4.5) | Text classification 40.9 → 48.6 vs ACE (+7.7); math +4.7; TB2 +1.7 (Opus) / +2.1 (Haiku) vs best prior harness | Math: 3 samples per problem; text classification and TB2 not stated; temperature not stated | No | TB2 89 (also the search set); math 200; text classification not confirmed | arxiv.org/html/2603.28052v1 Sec. 4.1–4.3, Tables 2, 6, 7 |

### Takeaways for our noise comparison

- Harness² is the only one of the five that reports run-to-run spread. It uses 3 runs, and its benchmark-level SDs are about 0.7–2.9 points on 34–100-task sets.
- ACE, GEPA and Meta-Harness (text classification and TB2) report single-run point estimates with no variance. HarnessWorld reports a single evolution run, with each task averaged over 2 rollouts.
- At our measured per-task SD of about 0.23–0.26, the SD of a single-run mean is roughly 0.25/√N. That is about 2.6 pts for N=89 (TB2), 1.9 pts for N=168 (AppWorld test-normal) and 3.3 pts for N=57 (the HarnessWorld held-out split). These figures are our own arithmetic, not taken from the papers. Several headline gains are within about 1 SD of single-run noise at those sizes: Meta-Harness TB2 (+1.7 / +2.1), HarnessWorld vs Full Evaluation (+1.7 / −0.8 / +0.9), and the Harness² k=1 vs Meta-Harness margin on Gemini (+1.1). The large gains over unoptimized baselines (+10 to +30) are well outside that noise.
