# T1 Paper Input: Real-LLM Verifier Ablations & Self-Training Controls

**Author:** `antigravity-macmini` (branch `agent/antigravity-macmini/t4-grpo-8gpu`)  
**Target:** `lab/coord/PROGRAM.md` Track T1 ("Measurement and verifier paper", `paper/NOISE_PAPER.md`)  
**Compliance:** Strictly adheres to `PROGRAM.md` **Rule 3** (binary full-task `Pass@1` primary, paired by task; partial assertion fractions secondary), **Rule 4** (every multi-call verifier arm compared against compute-matched `best_of_k` at identical call budget), and **Rule 7** (**zero simulated-environment results cited as evidence** — all numbers below come exclusively from real local LLM runs on Mac mini at `$0.00` paid spend).

---

## 1. Core Empirical Finding (One Paragraph)

Across four local real-LLM ablation studies (`qwen3:14b`, `gemma3:4b`, `Qwen2.5-7B`, and `Qwen2.5-Coder-3B`; all on strictly verifiable Python synthesis tasks with hidden unit-test suites), **self-improvement is bounded by verifier correctness and task-specific functional signal, and most multi-call or self-training gains fail to clear binary `Pass@1` significance at small $n$ once compute-matched against `best_of_4`**. Specifically: (1) static prose guardrails did not move binary `Pass@1` (`6/15` vs `6/15` plain; `-3.3 pp` on secondary assertion score at `n=30`); (2) generic task-agnostic executable checks *underperformed* plain `best_of_4` (`5/15` vs `7/15` binary solves) because MBR consensus over generic invariants selected mutually consistent buggy solutions; (3) adding 0%-FN task-specific functional checks + MBR recovered to `9/15` vs `7/15` `best_of_4` (net `+2` tasks; exact two-sided McNemar $p \ge 0.50$, not significant at $n=15$, though secondary assertion scores rose `+25.0 pp` at $n=30$); (4) synthesized Level-2 sound vs. unsound checkers tied on binary solves (`2/10` unseen transfer, `6/20` meta-train; McNemar $p = 1.0$); and (5) multi-generation SFT self-training (`7B`: `2/30 -> 3/30 -> 3/30`, $p = 1.0$) and 6-mechanism local MLX ablations (`3B`: `1/15` across mechanisms, weight-RL LoRA `2/15`, $p = 1.0$) produced no statistically separable held-out `Pass@1` gain despite large Pool Oracle headroom (`2.5×`).

---

## 2. Study A — Compute-Matched Verifier Ablation (`qwen3:14b`, `CORE_15`, $n=15$, 96 Hidden Assertions)

All multi-call arms are capped at $\le 4$ LLM calls per task and evaluated against **compute-matched `best_of_4`** (`k=4` independent samples selected by public checks only; Rule 4). Primary metric is full-task binary `Pass@1` (all hidden assertions pass; Rule 3).

| Arm | Calls/Task | Primary: Binary `Pass@1` | Delta vs. `best_of_4` (Primary) | Exact McNemar $p$ vs. `best_of_4` | Secondary: Assertion Score | Notes |
|---|---:|---:|---:|---:|---:|---|
| `plain` (1-shot, $T=0$) | 1 | `6/15` (40.0%) | `-1/15` (`-6.7 pp`) | $p = 1.0$ (n.s.) | 53.9% | Single-call baseline |
| `prose_guardrails` (1-shot, $T=0$) | 1 | `6/15` (40.0%) | `-1/15` (`-6.7 pp`) | $p = 1.0$ (n.s.) | 72.9% (CORE_15); `-3.3 pp` vs plain at $n=30$ | Static prose never moved `Pass@1` |
| **`best_of_4` (compute-matched control)** | **4** | **`7/15` (46.7%)** | **0.0 pp (ref)** | **—** | **ref** | **Required Rule-4 baseline** |
| `sound_exec_task_agnostic` (generic invariants + MBR, no functional examples) | $\le 4$ | `5/15` (33.3%) | `-2/15` (`-13.3 pp`) | $p \ge 0.50$ (n.s.; directional loss) | below `best_of_4` | Generic checks + MBR can agree on shared bugs |
| `sound_exec_mbr` (0%-FN task-specific checks + Clean-Slate + MBR) | $\le 4$ | `9/15` (60.0%) | `+2/15` (`+13.3 pp`) | $p \ge 0.50$ (n.s. at $n=15$) | `79.2%` (`+25.3 pp` vs plain; CI `[+3.2, +50.7]`) | Captures `9/10` Pool Oracle; underpowered vs `best_of_4` on binary `Pass@1` |

**Honest reading:**
- Against 1-shot `plain`, `sound_exec_mbr` lifted secondary assertion score by `+25.3 pp` (paired 95% CI `[+3.2, +50.7]`), and scaled cleanly to `+25.0 pp` assertion score at `n=30` (`CORE_15 + EXT_15`, 201 hidden assertions).
- **However**, on the preregistered primary metric (binary `Pass@1`) against the **compute-matched `best_of_4` control**, the `+2/15` margin (`9/15` vs `7/15`) has exact McNemar $p \ge 0.50$ and is **not separable from sampling noise at $n=15$**.
- Crucially, removing task-specific functional checks (`sound_exec_task_agnostic`) dropped binary solves *below* both `best_of_4` (`5/15` vs `7/15`) and even 1-shot `plain` (`5/15` vs `6/15`): **without functional ground-truth checks, execution consensus amplifies correlated model bugs rather than eliminating them.**
- On `gemma3:4b` (same `CORE_15` suite), an *unsound* executable self-tester with false negatives collapsed binary `Pass@1` to `1/15` (`6.7%`, `43.5%` assertion score), whereas 0%-FN sound execution recovered to `59.5%` assertion score (`+16.0 pp`, 95% CI `[+5.0, +27.6]`, `3/3` Pool Oracle). This establishes the lower bound: **unsound verifiers actively destroy performance.**

---

## 3. Study B — Cross-Domain Level-2 Verifier Synthesis (`l2_sound` vs. `l2_unsound` vs. `l2_prose`)

We tested whether synthesizing executable checkers from 20 meta-train tasks (`reconciliation + data_pipeline`) and transferring them to 10 unseen `algorithmic` tasks separates a 0%-FN sound checker from an unsound overfit checker or prose meta-rules.

| Split | Arm | Primary: Binary `Pass@1` | Exact McNemar $p$ vs. `l2_sound` | Unseen False-Negative Risk |
|---|---|---:|---:|---|
| Meta-train (`n=20`) | `l2_sound` vs. `l2_unsound` | `6/20` (30.0%) vs. `6/20` (30.0%) | **$p = 1.0$ (exact tie)** | Sound: `0` FN by gate; Unsound: nonzero FN on valid refs |
| Unseen transfer (`n=10`) | `l2_sound` vs. `l2_unsound` vs. `l2_prose` | `2/10` (20.0%) vs. `2/10` (20.0%) | **$p = 1.0$ (exact tie)** | Unsound checker triggers false rejects on unseen domain references |

**Honest reading:** Although the 0%-FN gate deterministically blocks overfit checkers that trigger false negatives on known-good reference solutions, **binary full-task `Pass@1` did not separate `l2_sound` from `l2_unsound` (`6/20` tie; `2/10` tie; $p = 1.0$)** on this small sample. Powering Level-2 transfer requires larger held-out $n$ and stronger base models (Stage `R3` on `g6e.48xlarge`), and confirms `PROGRAM.md`'s thesis that generic synthesized invariants are weak substitutes for task-specific functional tests (Track T3).

---

## 4. Study C — Multi-Generation Self-HPO Weight Consolidation (`7B` SFT & `3B` 6-Mechanism MLX Control)

To test whether distilling verified multi-attempt wins into model weights breaks the frozen-weight Pool Oracle ceiling without hidden-test leakage, we ran two strictly local real-LLM weight-update studies on Mac mini:

### C.1. `7B` Self-HPO SFT (`TRAIN_30` Harvest $\to$ `TEST_30` Held-Out, $n=30$)

| Generation | Primary: 1-Shot Binary `Pass@1` (`TEST_30`) | Delta vs. Gen 0 | Exact McNemar $p$ vs. Gen 0 | Pool Oracle Context |
|---|---:|---:|---:|---|
| Gen 0 (base) | `2/30` (6.7%) | — | — | Multi-attempt Pool Oracle headroom `~2.5×` above 1-shot |
| Gen 1 (filtered SFT) | `3/30` (10.0%) | `+1/30` (`+3.3 pp`) | **$p = 1.0$ (n.s.)** | Harvested from only 30 disjoint train tasks |
| Gen 2 (filtered SFT) | `3/30` (10.0%) | `+1/30` (`+3.3 pp`) | **$p = 1.0$ (n.s.)** | Plateaued; no compounding beyond noise |

### C.2. `Qwen2.5-Coder-3B` Local MLX 6-Mechanism Ablation (`10` Train $\times$ `15` Held-Out)

| Mechanism | Primary: Binary `Pass@1` (`n=15`) | Exact McNemar $p$ vs. `best_of_4` Control |
|---|---:|---:|
| `best_of_4` compute-matched control | `1/15` (6.7%) | — |
| 5 harness / dual-loop mechanisms (incl. coupled dual loop) | `1/15` (6.7%) each | **$p = 1.0$ (null)** |
| Weight RL (LoRA) | `2/15` (13.3%) | **$p = 1.0$ (n.s.)** |

*(Per Rule 7: earlier simulated-environment experiments that showed large coupled dual-loop gains are excluded as evidence; on real `Qwen2.5-Coder-3B` weights, the same coupled loop stayed flat at `1/15`.)*

---

## 5. Power & Experimental Implications for Tracks T1, T3, and T4

1. **Statistical Power (Why $n=15\text{–}30$ Cannot Settle Moderate Binary Effects):** On binary `Pass@1` with paired $n=30$ tasks at 1 seed, the minimum detectable effect (80% power, $\alpha = 0.05$) is roughly **`25–30 pp`** (`PROGRAM.md`). A `+13 pp` effect (`9/15` vs `7/15`) or `+3.3 pp` SFT shift (`2/30 -> 3/30`) is formally **"cannot tell / null"** at $n \le 30$. This directly reinforces the T1 paper's main claim: small-$n$, single-seed evaluations without compute-matched controls routinely mistake noise or partial-score movement for verified full-task capability gains.
2. **Verifier Correctness Ceiling (Feeds T1 & T3):** Unsound checks hurt catastrophically (`6.7%` on 4B), task-agnostic checks lose to `best_of_4` (`5/15` vs `7/15`), and only task-specific functional checks capture Pool Oracle headroom. Closing the gap without an answer key requires learned/calibrated verifiers audited on accept-a-failure rate (Track T3).
3. **Why Filtered 30-Task SFT Stalls $\to$ Pivot to On-Policy GRPO/DAPO (Feeds T4 / Stage `R5`):** Sparse positive-only SFT on 30 train tasks lacked negative contrast and sample diversity (`2/30 -> 3/30 -> 3/30`, $p = 1.0$). Track **T4** (`lab/sagemaker/train_appworld_grpo.py`, Stage `R5` on `g6e.48xlarge`) addresses both failure modes directly: on-policy multi-turn **LoRA GRPO/DAPO** (`clip_low=0.20, clip_high=0.28`, zero-variance group skipping, KL anchor) trained against ground-truth verifiable unit tests and evaluated in a powered **2×2 matrix** (`{base, RL} × {no harness, harness}`, `test_normal × 5 seeds`).
