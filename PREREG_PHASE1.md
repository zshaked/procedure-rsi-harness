# Pre-Registration v2.1: Compute-Matched Harness Audit on WorkBuddy-Bench (`PREREG_PHASE1`)

## 1. Research Question & Information Structure

At **matched total compute**, how much of the gain from offline harness search ([`Meta-Harness`](https://github.com/stanford-iris-lab/meta-harness), [arXiv:2603.28052](https://arxiv.org/html/2603.28052v1)) and online label-free recursive harnessing ([`Harness²`](https://github.com/google-research/harness2), [arXiv:2610.14224](https://arxiv.org/html/2610.14224v1)) survives against compute-matched `Best-of-k` selection on [`WorkBuddy-Bench`](https://github.com/Tencent/workbuddy-bench) ([arXiv:2607.20911](https://arxiv.org/html/2607.20911v1))—and do their remaining failures or excess regressions concentrate in recurring structural modes?

**Explicit Information Asymmetry**: `Meta-Harness` optimizes offline using ground-truth verifier scores on the `65`-task training half (`40 Code + 25 Office`), whereas `Base`, `Base-Compute-Matched` (`Best-of-k` with anonymized selector), and `Harness²` never observe verifier scores during execution or refinement and run strictly on the `65`-task test half. This asymmetry is an intentional, pre-registered property of the paradigms under comparison.

## 2. Benchmark, Split, Executor & Grading Controls

1. **Primary Benchmark**: [`WorkBuddy-Bench`](https://github.com/Tencent/workbuddy-bench) `Code` (`80` tasks across 5 `metadata.role` categories) and `Office` (`50` tasks across 3 `metadata.category` groups). `env2_sim` ([`procedure-rsi-harness`](https://github.com/zshaked/procedure-rsi-harness)) is used **exclusively** as an offline `$0` pipeline unit test and never reported as empirical evidence.
2. **Published `Harness²` 50/50 Split**: Following Appendix B of [`Harness²`](https://arxiv.org/html/2610.14224v1), each dataset is split 50/50 within every role/category into **train (`dev`)** and **test (`held_out`)**:
   - `Code`: `40 dev` / `40 held_out`
   - `Office`: `25 dev` / `25 held_out`
   - **v2.1:** the partition is produced by Harness²'s own `scripts/split_tasks.py --bench wb --subset {code,office} --seed 42` (default train fraction 0.5, stratified by domain), imported verbatim with `phase1-eval build-splits --harness2-split-dir`, and its SHA-256 sealed. That script puts `int(n/2)` tasks per domain in train and the rest in test, so the test halves may hold slightly more than 40/25 tasks; the exact counts are recorded, not forced. Every Harness² run is passed `--split-file … --split test`.
3. **Separate Per-Track Reporting & Pinned Judge**:
   - **`Code` (`N = 40` test)**: 100% deterministic hidden unit-test pass fraction (`0–100` scale).
   - **`Office` (`N = 25` test)**: Composite per-task Rule–Judge score $S_i = w_i R_i + (1 - w_i) J_i$ with task-fixed deterministic rule weight $w_i \in [0.70, 0.95]$ and LLM judge weight $(1 - w_i) \in [0.05, 0.30]$ ([arXiv:2607.20911](https://arxiv.org/html/2607.20911v1)).
   - **Pinned Judge**: `HARNESS2_JUDGE_MODEL = gemini-3.5-flash` across every arm and seed. `Code` and `Office` are **always reported separately** (alongside decomposed `Office` rule vs. judge sub-scores) so `Office` judge variance never contaminates `Code`.
4. **Pinned Executor & Staged Model Regime**:
   - **Executor substrate**: Pinned strictly to **`opencode`** across all 4 arms (`Codex` is excluded from Phase 1 to eliminate substrate confounds).
   - **Primary Phase 1 Model Regime**: **Symmetric cheap lane** (`solver = google-vertex/gemini-3.5-flash`, `improver = google-vertex/gemini-3.5-flash`, i.e., `HARNESS2_IMPROVER_MODEL=""`). The asymmetric Opus-4.8-editor regime is gated behind completing the symmetric lane cleanly within budget.
5. **Seeds & Noise Floor**: Every arm (`base`, `base_compute_matched`, `harness2`, `meta_harness`) runs **`3` independent shuffled-order seeds** on the `65` test tasks (`195` test task-rollouts per arm). Pairwise differences across the 3 `base` seeds establish the empirical **`base`-vs-`base` rerun noise floor** (both score SD and task-level drop/discordance rate).
6. **Minimum Claimable Effect Size (MDE)**: task-to-task variance dominates seed variance, and each track is reported separately, so the MDE is set per track: **`10.0` points for `Code` (N≈40)** and **`15.0` points for `Office` (N≈25)** on the `0–100` scale. Smaller differences are reported with their CIs but are not claimed as wins.
7. **Where each arm comes from (v2.1)**: `base` and `harness2` come from the same Harness² namespace per (track, seed): `harness2-judge --bases` scores the reference executions on the unmodified harness (`base`), and `harness2-judge` scores the adapted harness (`harness2`), so the two are paired on identical tasks and seeds. Each seed `s` is passed as `--seed s` with a separate `HARNESS2_RUNS_DIR`. `base_compute_matched` and `meta_harness` have **no upstream runner** in the Harness² release or WorkBuddy-Bench; they must be implemented (spec in `CHANGES_v2.1.md`) before any Gate 2 decision, and the analysis refuses to pass Gate 2 while either is missing.

## 3. Docker Architecture Preflight Gate (Mac mini / Apple Silicon)

Before launching any paid sweep on an Apple Silicon host (OrbStack or Lima + Rosetta), run `phase1-eval check-docker` on `2` `Code` and `2` `Office` containers:
- **Pass criteria**: Zero `exec format error` / architecture crashes, Rosetta `binfmt_misc` active for `x86_64`, and container startup + baseline verifier check under `180s` per container.
- **Fallback rule**: If any container fails architecture execution or stalls under emulation, move execution immediately to an `x86_64` Ubuntu cloud VM (`e2-standard-8` / `n2-standard-8`) before spending benchmark budget.

## 4. Four-Bucket Cost Accounting, Estimate Table & Hard USD Cap

Every run records **four** token and USD buckets—including internal improver/selector calls and `Office` judge calls:
1. `offline_search`: `Meta-Harness` dev rollouts + proposer calls (amortized over `N_test` for total-compute comparison).
2. `online_probe`: `Harness²` reference rollout + `2k` (`INV` + `DOM`) editor & probe rollouts + composer + experience reflector (or `Base-Compute-Matched` extra `Best-of-k` rollouts + anonymized deliverable selector per [`Harness²` Appendix C](https://arxiv.org/html/2610.14224v1)).
3. `runtime_exec`: Final submitted rollout on the test task.
4. `judge_eval`: All `gemini-3.5-flash` verifier judge calls on `Office` tasks.

### Pre-Run Cost Estimate (`Gemini 3.5 Flash` Symmetric Lane, 65 Test Tasks × 3 Seeds)

| Arm | Rollouts & Internal Sessions | Est. Tokens (M) | Est. Cost (USD) |
| :--- | :--- | ---: | ---: |
| `base` | `195` test rollouts + `75` Office judge calls | ~`28M` | ~`$22` |
| `harness2` (`k=1`) | `195 × (4 rollouts + 4 editor/compose/reflect)` + `75` judge calls | ~`185M` | ~`$145` |
| `base_compute_matched` (`Best-of-4`) | `195 × (4 rollouts + 1 anonymized selector)` + `75` judge calls | ~`155M` | ~`$120` |
| `meta_harness` (capped to `harness2` probe spend) | Offline search on `65` dev tasks + `195` frozen test rollouts + judge | ~`180M` | ~`$140` |
| **Total Phase 1 Symmetric Sweep** | **All 4 arms × 3 seeds (`Code` 40 + `Office` 25)** | **~`548M`** | **~`$427`** |

**Hard Circuit Breaker**: `hard_cap_usd = $500.00` (enforced programmatically via `BudgetCapExceededError` in `ledger.py`).

## 5. Frozen Failure Taxonomy & Blinded Double-Labeling Protocol

All test rollouts where `harness2` or `meta_harness` scores `< 100.0` (up to `60` stratified samples) plus `100%` of candidate regressions (test tasks where mean arm score drops `>= 10.0` points below `base`) are exported via `phase1-eval export-blinded`:
- **Blinding**: Strips `arm`, `regime`, `seed`, `adopted_components`, and `harness_snapshot`, replacing rollout IDs with shuffled `BLIND_XXXX` identifiers and sealing `blind_key.json`.
- **Labelers & Agreement**: Two independent labelers (Annotator A: primary researcher; Annotator B: second human rater or pinned blind auditor model on a disjoint provider) independently label **at least `50%` (minimum `30` trajectories)** using the frozen definitions below before unblinding. Report unweighted **Cohen's $\kappa$** (`kappa >= 0.60` required to treat cluster shares as reliable).

| Frozen Cluster ID | Operational Definition (Frozen Pre-Run) | Candidate Phase 2 Lever |
| :--- | :--- | :--- |
| `pseudo_or_malformed_tool_call` | Emits tool invocations as plain prose or fails tool schema/path validation (`>= 1` unrecovered tool error). | `tool_wrapper_or_schema` |
| `unverified_deliverable_write` | Writes output artifact(s) without reopening/running a mechanical check, leaving corrupt format, missing sheets/sections, or broken tests. | `deterministic_validator_or_script` |
| `cross_file_state_or_grain_mismatch` | Updates summary/report while leaving linked workbook/state un-updated, or aggregates at the wrong join key/grain across workspace files. | `deterministic_validator_or_script` |
| `artifact_shape_or_conformance_violation` | Adds unrequested columns/commentary, renames required headers, or leaves formulas/placeholders where literal values were required. | `tool_wrapper_or_schema` |
| `stale_or_conflicting_source_selection` | Uses superseded workspace records when a newer or authoritative source file exists in the workspace. | `retrieval_or_memory_contract` |
| `turn_or_context_budget_exhaustion` | Hits the 200-turn or 3,600s container timeout before producing the final deliverable. | `subagent_or_intent_router` |
| `restrictive_edit_or_selector_regression` | Task passed or scored `>= 10` pts higher on `base`, and trajectory diff shows an added guardrail/skill/selection step blocked valid behavior. | `deterministic_validator_or_script` |
| `one_off_reasoning` | All workspace files read and tools executed cleanly, but model made a task-specific logic, math, or coding mistake fitting none of the above. | `none_model_bound` |

## 6. Two-Stage Pre-Registered Gates & Phase 2 Exit Rule

### Gate 1 — Setup & Baseline Reproduction Gate (Sanity Gate)
Before interpreting any optimizer weakness:
- Check `base` and `harness2` (`k=1`) on `Code` (`40` tasks) and `Office` (`25` tasks) against [`Harness²` Table 1 / Figure 8](https://arxiv.org/html/2610.14224v1) (`Gemini 3.5 Flash` + `OpenCode` reference `Base`: `73.4 ± 3.6` Code, `74.0 ± 2.2` Office; positive `Harness²` lift over `Base`).
- **Rule (v2.1)**: on each track, `base` mean score must fall within **2× the published `Base` SD** of the published `Base` mean (`±7.2` Code, `±4.4` Office), and the `harness2 − base` **point estimate must be `≥ 0`**. If violated, **halt and debug container/proxy/judge configuration** before drawing scientific conclusions.
- **Caveat**: the published `Harness²` rows in Table 1 used an Opus editor; this lane uses Flash as editor. A smaller lift than published is therefore expected and is not itself a setup failure, which is why only the sign of the lift is gated.

### Gate 2 — Comparative Go / No-Go Gate for Phase 2
Using **task-clustered paired bootstrap 95% CIs** (`2,000` resamples over tasks, averaging the 3 seeds per task within each arm), advance to Phase 2 if and only if **all three** hold:
0. **All four arms present** on both tracks (otherwise NO-GO).
1. **Comparative Compute-Matched Headroom OR Excess Regression (v2.1)**:
   - Either **no optimizer significantly beats `base_compute_matched` on any track** (for every track and both optimizers, the 95% paired bootstrap CI lower bound of `Opt − Base_Compute_Matched` is `≤ 0`), **OR**
   - At least one optimizer's task regression rate exceeds the **`base`-vs-`base` seed discordance noise floor** with the 95% paired bootstrap CI of `ExcessRegression` strictly `> 0`.
   - *Why changed from v2.0*: v2.0 passed this condition whenever any optimizer missed the full 10-point MDE on any track, which is nearly certain at N≈40/25 and made the condition vacuous.
2. **Tight Structural Concentration**: The **top `<= 3` structural clusters** (excluding `one_off_reasoning`) contain **`>= 50.0%`** of blinded non-perfect optimizer trajectories.
3. **Label Reliability**: Blinded double-labeled **Cohen's $\kappa \ge 0.60$**.

### Pre-Registered Phase 2 Exit Rule (What Counts as a Phase 2 Win)
If Gate 2 triggers Phase 2 (controlled single-lever ablations on the top `<= 3` clusters), a targeted lever counts as validated **only if** on the held-out split:
1. It achieves a paired gain **`>=` the track MDE (10.0 Code / 15.0 Office)** on tasks belonging to its target failure cluster (95% bootstrap CI excluding `0`), **AND**
2. Its excess regression rate on all remaining tasks does **not** exceed the `base`-vs-`base` rerun noise floor (95% CI upper bound of excess non-target regression `<= +2.0%`), **AND**
3. On the overall track (`Code` or `Office`), it either improves score at lower-or-equal total tokens than `harness2` (`k=1`) or matches `harness2` within `±2.0` points at **`<= 50%`** of `harness2`'s online token spend.

## Amendment log
- **v2.1 (2026-11-29, before any paid run)**: Harness² split imported verbatim; `base` taken from `harness2-judge --bases` on the same namespace; `--seed`/`--substrate oc`/`--split-file` passed explicitly; fail-closed stubs for `base_compute_matched` and `meta_harness`; Gate 1 tolerance 2× published SD and sign-only lift check; Gate 2 comparative condition made non-vacuous and requires all four arms; per-track MDE (Code 10, Office 15).
