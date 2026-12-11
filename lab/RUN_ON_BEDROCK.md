# Running the cheap validation on Amazon Bedrock

Plain agent vs the RSI harness on JobBench, same executor, tasks and grader. Every model call
goes through Claude Code (`claude -p`), so switching from a Claude subscription to Bedrock is
configuration only: Claude Code's own Bedrock mode plus Bedrock model IDs in `.env`.

**This spends real money on your AWS account.** Run the steps in order. Each paid step says
what it should cost, and step 4 measures the true cost before the big runs.

## 0. Requirements

- macOS or Linux, Python 3.12, [`uv`](https://docs.astral.sh/uv/), `git`, `jq`, Node 20+
- Claude Code CLI on `PATH` (`claude --version`)
- AWS credentials allowed to invoke Anthropic models on Bedrock in one region, with model
  access granted for **Claude Haiku 5.5** and **Claude Sonnet 5.5**
- About 2 GB of disk; no Docker needed for JobBench

## 1. Get the code (free)

```bash
git clone https://github.com/zshaked/procedure-rsi-harness
cd procedure-rsi-harness
git checkout lab/jobbench-cheap
bash lab/setup.sh
```

`setup.sh` clones `google-research/harness2` next to the repo (`../external/harness2`) at the
pinned commit, applies `lab/patches/harness2-claude-code.patch`, installs it into a venv, and
downloads the JobBench main set from Hugging Face (public, no token). Elsewhere: set
`HARNESS2_ROOT=/path/to/harness2` for every `lab/` command.

## 2. Find your Bedrock model IDs (free)

Bedrock IDs depend on region and inference profile. List the ones your account can use:

```bash
aws bedrock list-inference-profiles --region "$AWS_REGION" \
  --query "inferenceProfileSummaries[?contains(inferenceProfileId,'claude')].inferenceProfileId" \
  --output table
```

Pick the Haiku 5.5 and Sonnet 5.5 profile IDs (they look like `<geo>.anthropic.claude-haiku-5-5…`).
Use the **profile ID**, not the ARN; the code splits on `/`.

## 3. Configure (free)

Write `../external/harness2/.env` (relative to the repo root):

```bash
# Claude Code runs everything; on Bedrock it uses your AWS credentials, not a subscription.
HARNESS2_SUBSCRIPTION=1              # means "use Claude Code's own auth" (subscription or Bedrock)
HARNESS2_PROPOSER_CHANNEL=claude_cli
HARNESS2_SOLVER_MODEL=bedrock/<HAIKU_5_5_PROFILE_ID>     # executor; "bedrock/" prefix is stripped
HARNESS2_IMPROVER_MODEL=<SONNET_5_5_PROFILE_ID>          # RSI curator
HARNESS2_JUDGE_MODEL=<JUDGE_PROFILE_ID>                  # see the judge choice below
HARNESS2_JUDGE_BASE_URL=http://127.0.0.1:8765/v1
HARNESS2_JUDGE_API_KEY=local-shim-no-key
HARNESS2_RUNS_DIR=runs/lab
CLAUDE_CODE_DISABLE_AUTO_MEMORY=1
```

And in the shell that runs the lab:

```bash
export CLAUDE_CODE_USE_BEDROCK=1
export AWS_REGION=<your-region>
export AWS_PROFILE=<your-profile>          # or AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_SESSION_TOKEN
export LAB_IMPROVER_MODEL=<SONNET_5_5_PROFILE_ID>
# If Claude Code complains that its background "small/fast" model is not enabled:
export ANTHROPIC_SMALL_FAST_MODEL=<HAIKU_5_5_PROFILE_ID>
unset ANTHROPIC_API_KEY                    # the lab strips it anyway; never billed here
```

Check: `cd ../external/harness2 && . .venv/bin/activate && harness2-check --bench jb --substrate cc`
should print `Ready: jb/cc; 65 tasks`.

**Judge choice.** JobBench's judge makes one call per rubric block (about 9 per task) and pastes
every deliverable into each call, so prompts run to roughly 50K–180K tokens. The judge model
therefore dominates the bill:

| Judge | Cost per judged task (measured on one task, list prices) | Note |
|---|---|---|
| Claude Haiku 5.5 | ~$0.25–1.10 (prompts over 100K tokens bill at the higher Haiku rate) | Cheapest; same model as the executor |
| Claude Sonnet 5.5 | ~$8.70 on a large-deliverable task; expect $3–9 | What the subscription run uses |

For a cheap first look, use Haiku as the judge. Results from different judges are not
comparable, so keep one judge for every arm of a run.

## 4. Smoke test: one task (paid, about $0.50–1.50 with a Haiku judge, $9 with Sonnet)

```bash
cd lab
python cc_judge_shim.py --port 8765 --model <JUDGE_PROFILE_ID> --concurrency 3 &   # judge endpoint
../../external/harness2/.venv/bin/python run_base.py --tag smoke --tasks statisticians/task1
python -c "import json;[print(json.loads(l)) for l in open('results/rollouts.jsonl')]"
cat results/shim_calls.jsonl                # judge calls: prompt/completion tokens each
```

Expect one record with a `score`, about 40 turns and about 10 minutes. Multiply the token counts
by your Bedrock prices: that is your real cost per rollout and per judged task. Stop here if it
is out of line with the table below.

## 5. Plain-agent baseline: 34 test tasks, twice (paid)

```bash
PY=../../external/harness2/.venv/bin/python
$PY run_base.py --tag base_test_r1 --workers 3
$PY run_base.py --tag base_test_r2 --workers 3     # second pass = noise floor for the comparison
```

## 6. The RSI harness (paid)

```bash
$PY arm_rsi.py --steps 6 --batch 6 --k 2 --val 12 --workers 3
```

Train splits into 19 learning and 12 validation tasks. Setup runs the base harness twice on
validation to measure noise; each step runs 6 learning tasks × 2 rollouts, asks the curator for
at most 2 typed edits (1 in later steps), and gates the edited harness on the 12 validation
tasks. At the end the final harness runs once on the 34 test tasks. Resumable: rerun the same
command after an interruption.

## 7. Audit and compare (free)

```bash
$PY audit_leaks.py      # any trajectory that touched rubrics or benchmark data is excluded
$PY analyze.py          # per-task paired differences, bootstrap 95% CIs -> results/summary.json
```

Read `paired["rsi - base"]` against `paired["base_rerun - base"]`: the RSI gain has to clear
the base-vs-base noise before it counts.

## Expected cost

Counts: baseline 2 × 34 = 68 rollouts; RSI 24 setup + 6 × 24 steps + 34 test = 202 rollouts;
270 executor rollouts and 270 judged tasks in all, plus 6 curator sessions.

| Item | Per unit (list prices; measured on one task) | Total, Haiku judge | Total, Sonnet judge |
|---|---|---|---|
| Executor, Haiku 5.5 | ~$0.22 per rollout (2.8M input tokens, mostly cache reads; 70K output) | ~$60 | ~$60 |
| Judge | ~$0.25–1.10 / ~$3–8.70 per task | ~$70–300 | ~$800–2,350 |
| Curator, Sonnet 5.5 | ~$2–5 per session (estimate) | ~$30 | ~$30 |
| **Total** | | **~$160–390** | **~$900–2,450** |

Per-unit figures come from a single smoke task at Anthropic list prices. Bedrock bills its
own rates (check [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)), and deliverable
size varies a lot between tasks, so treat the totals as an order of magnitude. Step 4 gives the
real per-unit numbers on your account. Wall time: about 10 minutes per rollout at 3 workers,
roughly 15 hours end to end.

## What not to commit

`lab/results/` (git-ignored) holds deliverables, trajectories and judge verdicts that quote
JobBench rubrics. Keep it out of the public repo; share `results/summary.json` only.
