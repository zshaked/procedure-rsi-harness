# Skill ablation: remove a skill from a working harness, see if the improver gets it back, and whether that transfers

Pre-registration and run guide. Written 2026-12-01, before any run.

## Why this test
v9 (env2) broke a rulebook and found the repair skill did not transfer: the missing pieces there were desk-specific
facts. Here the harness is what we actually care about: text that tells an LLM agent how to work. What gets
removed is a **general working habit** (for example: find the governing policy before acting, re-read a record after
writing it). Habits like that should carry across domains, so this is the fair version of the noise-then-repair idea.

## Design
Domains are fixed now. Sources: **operations, support, hr**. Held-out targets: **sales, marketing, finance**.
Splits come from `splits.json` (per domain: 45 build, 15 gate, 40 test).

| Stage | What happens | Agent episodes |
|---|---|---|
| s0 | The proposer compiles a harness **H** of 5–8 separate general skills from stock failures on the source build tasks | 0 |
| s1 | H twice on the 135 source build tasks; each one-skill-removed H once on the same tasks | 270 + 135 × skills |
| s2 | For each load-bearing skill (at most 3): the improver sees 25 failures of H-without-it and writes R. H, H-without-it and R are scored on the 45 source gate tasks | 45 + 90 per skill |
| s3 | On target domains, starting from stock, four harnesses, each scored twice on the ~122 target test tasks | 976 |

**The four s3 arms.** All three proposer arms see the same 25 target build failures.
- **C:** improver alone.
- **X:** improver plus the worked repairs from s2: the failed checks it saw and the skill it wrote.
- **K:** improver plus only the titles of the skills that mattered on the sources.
- **L:** the skills recovered in s2, applied directly with no proposer call.

## Pre-registered rules and bars
1. **Load-bearing skill.** Removing it costs at least 3 points on source build, and loses at least 4 tasks that full H passed on both seeds. Top 3 by drop are kept.
2. **Stop after s1** if fewer than 2 skills are load-bearing. That would mean the skills barely matter, so there is nothing to rediscover. The result is then reported as is.
3. **Rediscovery works** if mean recovery on source gate is ≥ 0.5, where recovery = (R − H-without) / (H − H-without). The blind judge must also say R restates the removed skill for at least 2 of 3.
4. **Transfer of the repair skill:** X − C ≥ +3 points with the 95% bootstrap interval above 0. X − K separates the repair episodes from a plain hint, as in v9, where the hint did as well.
5. **Transfer of the recovered skills themselves:** L − stock ≥ +3 points with the interval above 0.
6. **Power, stated now:** about 122 target test tasks × 2 seeds resolve differences of roughly 8–10 points. Anything smaller is reported but not claimed.

## Cost
Read the real per-task cost from the smoke run first (`runs/cost_log.txt`). Episode counts:
- **Baseline:** if not already run, one stock seed on the six domains is 606 episodes. A second seed is 606 more and gives a stock noise floor. Both are shared with `run_all.sh`.
- **s1:** about 1,000–1,350 episodes, depending on how many skills H has.
- **s2:** about 315.
- **s3:** about 976.

In total about 2,300–2,650 episodes after the baseline. At about $0.05 per task (DeepSeek V4 Flash, estimate) that is roughly **$115–135**, plus **$30–60** of baseline if it isn't run yet. The first stop rule comes after s1, at about $50–70 plus baseline.

## Run (Mac mini, after the `baseline` stage of run_all.sh)
```bash
cd automationbench_kit
export AB=../../AutomationBench MODEL=<agent model> PROPOSER=<proposer model> EFFORT=medium
# OpenRouter: export OPENROUTER_API_KEY=...; AB_EXTRA="--base-url https://openrouter.ai/api/v1 --api-key-var OPENROUTER_API_KEY"
STAGE=s0 bash run_skills.sh      # check harnesses/H.txt reads as 5-8 general habits
STAGE=s1 bash run_skills.sh      # stops itself if < 2 skills are load-bearing
STAGE=s2 bash run_skills.sh
STAGE=s3 bash run_skills.sh
STAGE=analyze bash run_skills.sh # skills_results.json + s1/s2 summaries
```
Send back `harnesses/`, `runs/` and `skills_results.json`.

## Code
- `skills.py`: ablate, select, newskills, judge, recovery, transfer-files.
- `propose.py`: `skills` mode, `--domains`, `--skill-format`, `--context`. It refuses `--split-name test`.
- `analyze.py`: `--domains`.

All of this was tested offline with fake exports and a stubbed model. It has not yet run against AutomationBench.
