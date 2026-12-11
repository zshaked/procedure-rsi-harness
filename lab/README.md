# lab/ — cheap validation on JobBench: plain agent vs the RSI harness

The question this answers first, before any full-cost run: on a public agent benchmark, does
the verifier-gated loop in `DESIGN.md` beat a plain agent with the same model, tasks and grader?
If it does, Harness² and Meta-Harness come back as rivals for the paper. Plan of record:
the "RSI harness vs Harness²" comparison plan; this directory is its cheap first step.

## Frozen setup

| Piece | Choice |
|---|---|
| Benchmark | JobBench main (65 tasks), Hugging Face revision recorded by setup in `dataset/main/.harness2-download.json` |
| Split | `jb_lab_31_34.json`: 31 train / 34 test, the sizes Harness² reports (its own partition is not released); `make_split.py` makes it |
| Executor | Claude Code, headless (`claude -p`), Claude Haiku 5.5, 3,600 s wall cap per rollout |
| Agent shell | Harness²'s JobBench runner with a Claude Code substrate added (`patches/harness2-claude-code.patch`): same prompt, staging, retries and output contract as its OpenCode runner |
| Harness files | Harness²'s c1–c7 tree (system prompt, guardrails, memory, tool guidance, skills, subagents, scripts), rendered to `CLAUDE.md` and `.claude/` |
| Grader | JobBench's own `judge.py`, unchanged, pointed at Claude Sonnet 5.5 through `cc_judge_shim.py` (an OpenAI-compatible endpoint backed by `claude -p`) |
| Improver | Claude Sonnet 5.5 (curator for the RSI arm; proposer for Meta-Harness) |
| Isolation | `--setting-sources project`, `--strict-mcp-config`, auto-memory off, deny rules for the hosts that publish rubrics, then `audit_leaks.py` over every trajectory |

The grader is the same model family as the executor. That is a known bias (self-preference);
`analyze.py` reports paired differences, which cancel a constant bias, and a second-judge
check from a different family is planned before any claim leaves the lab.

## Arms

| Script | Arm | Information it uses |
|---|---|---|
| `run_base.py` | Plain agent: the unedited shell harness | none |
| `arm_rsi.py` | RSI harness, first level (`DESIGN.md` §6–7) | train tasks' rubrics, through the verifier |
| `arm_meta_harness.py` | Meta-Harness port (not part of the first validation) | train tasks' scores only |

## Files

| File | What it does |
|---|---|
| `setup.sh` | Clones Harness² at the pinned commit, applies the patch, installs, downloads JobBench |
| `common.py` | Shared rollout, judging, logging (`results/rollouts.jsonl`), tree validation, improver sessions |
| `cc_judge_shim.py` | Local OpenAI-compatible `/v1/chat/completions` that runs each judge call through Claude Code |
| `audit_leaks.py` | Flags any trajectory or improver session that touched rubrics or benchmark data |
| `analyze.py` | Per-task paired differences between arms with bootstrap 95% CIs → `results/summary.json` |
| `RUN_ON_BEDROCK.md` | Exact steps to run the validation on Amazon Bedrock |

`results/` is generated and not committed: it holds model outputs and judge verdicts that quote
benchmark rubrics.
