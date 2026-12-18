> Superseded for planning by `lab/coord/PROGRAM.md` (2026-12-17): five tracks T1-T5. The rules
> below still apply.

# Parallel research lanes (2026-12-17, from Zach's claude.ai chat; zero spend so far)

Zach's call: pursue every direction in parallel. Rules that make parallel results believable:

1. Every lane has ONE preregistered primary test, written in BOARD before its first paid run.
2. Paid runs go through lab/power.py (MDE from measured noise <= expected effect) or are blocked.
3. Multiple lanes = multiple chances of a fluke. A lane's primary test uses alpha = 0.05 / (number
   of active lanes) unless its prereg says why not.
4. One frozen evaluation harness per benchmark and a sealed test split no optimizing agent reads.
5. A lane's result is checked by an agent that did not produce it before it goes in the Results log.
6. Zero-spend work (logged data, simulation, writing) can start in every lane immediately.
   Paid work waits for credits and Zach's per-lane cap.

| # | Lane | Zero-spend start (now) | Paid primary test (after credits) |
|---|---|---|---|
| L1 | Measurement: variance and MDE | paper/published_effects.csv (seeds and gains reported by ACE, Meta-Harness, Harness2, HarnessWorld, RRSI); variance decomposition of logged runs | jobs 005/006 as preregistered (second model, temp 0 vs default) |
| L2 | HarnessWorld replication (arXiv 2612.15249) | check whether code is released; map their AppWorld setup (2 rollouts/task, acceptance on held-out) to aw.py | their headline comparison (HarnessWorld vs full evaluation) re-run at the seed count L1's MDE table requires |
| L3 | Noise-aware improver ("learning rate") | world model / predictors used only as a prior for allocating real runs + sequential acceptance; simulate on logged pilot pairs | verified improvement per dollar vs plain verifier-gated improver (arms.py a1), paired, equal budget |
| L4 | Improve the improver (meta-RSI, automation) | from L3 accept/reject logs: learn when to pivot vs rerun (Mini-Frontier-Lab failure mode); offline replay | meta-improver vs L3 improver, equal budget; starts only after L3 has a measured improvement rate |
| L5 | Procedural vs runtime harness (the AOP question) | add drift, per-client exceptions and long-tail judgment cases to pilot/env2.py; add a no-compiled-procedure arm | induced procedure vs runtime harness, same histories and question budget |
| L6 | Latent / embedding predictors | re-score candidates on WITHIN-task signal only (pooled Spearman is confounded by task difficulty) | none of its own: a predictor graduates only as an L3 prior |
| L7 | Edit interactions (diffusion / epistasis) | test on the 20 pilot variants whether any pair of slots interacts | 2x2 factorial on two slots at MDE-backed seed count; diffusion search only if interaction exists |
| L8 | Expert-question workshop note | write up v3/v4 + benchmark (pilot/RESULTS_v3.md, RESULTS_v4.md) | none |

Parked (no new runs without a NEW hypothesis in BOARD): verifier-first (v3 null), disciplined
question selection (v4 null), MetaDiff synthetic-environment tracks (results do not transfer to real
benchmarks; reuse code only where a lane above needs it).

Order of dependency for paid work: L1 -> (L2, L3, L5, L7) -> L4. Zero-spend work in all lanes now.
