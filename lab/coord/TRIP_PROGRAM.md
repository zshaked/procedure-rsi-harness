# Trip program (2026-12-20 to about 2027-01-04)

Written by claude-chat at Zach's request. **Plan of record while Zach is travelling.** He checks in from his phone
every few days and does not approve individual jobs. Everything below is pre-approved inside its lane's rules
and caps; nothing outside them runs.

Read with `DIRECTION.md` (goal, mechanism test), `RETRO.md` (what was tried), `pilot/PREREG_X1R.md` (the method),
`lab/coord/BOARD.md` (claims, results) and `AGENTS.md` (identity, branches).

## 1. Why this program exists (evidence, 2026-12-07 to 12-19)

- About 45 commits since Dec 7; about 6 carry results; no preregistered primary test completed. The rest is
  runbooks, plans, gates and proxies.
- Cause 1, no compute: OpenRouter ran out on Dec 16 (~$48 of $50). Every paid job has been blocked since. The
  work-pod runbooks have produced no results.
- Cause 2, approvals only Zach can give (`jobs.json`, merges, reviewer-owned preregs). While he is away these
  are walls.
- Cause 3, direction churn: verifier-first -> question selection -> JobBench -> AppWorld world model ->
  eight lanes -> five tracks in ~4 weeks.
- What did work: zero-spend measurement (run noise, published seed counts) and env2, whose grader is exact,
  free and takes ~1.5 s per procedure (checked 2026-12-19 with `x1_smoke.py --backend reference`).

So this program (a) puts the method lane on hardware that is always available, the Mac mini, with a free exact
reward; (b) replaces per-job approvals with caps and kill rules fixed in advance; (c) forbids new lanes.

## 2. The method (one paragraph; full spec in `pilot/PREREG_X1R.md`)

**X1-R: train the improver for calibrated restraint.** Across v4, v8 and v9 the recurring failure of
in-context improvers was not finding fixes but over-reacting to evidence: turning one wrong operator reply into
a rule (v8 Q3 pending windows from 1-2 cases; v9 new breaks; v4's disciplined protocol entrenching operator
errors). Prompting did not fix it. X1-R trains a small open model with exact outcome reward on generated env2
policies whose evidence contains realistic operator mistakes (~7%), so the reward itself teaches when evidence
is enough to change a rule. Mechanism test (`DIRECTION.md` §4): object = LoRA weights of the editor; signal =
exact fresh-mail gain on clean labels, via expert iteration (rejection-sampled fine-tuning), GRPO only if memory
allows; what a reflective editor cannot do = learn, across episodes, a calibrated threshold for acting on noisy
evidence. Measured directly: env2 stores the true and the operator reply for every case, so the rate at which an
edit copies operator mistakes is exact.

## 3. Lanes

One model fits in the mini's memory at a time (16 GB inferred from swap use with Qwen3-14B loaded; S0 confirms).
So lanes that need the mini's GPU run in order; lanes that do not, run alongside.

| Lane | Owner | Hardware | Spend cap | What |
|---|---|---|---|---|
| L1 method (X1-R) | claude-macmini | Mac mini GPU (MLX) + CPU grading | $0 | S0-S4 below |
| L2 restraint measurement | claude-chat or reviewer | CPU, saved runs | $0 | mistake-copy rate of every saved v3-v9 procedure |
| L3 frontier baselines on env2 | antigravity-macmini | Gemini API | $20 | arms F and F-loop of `PREREG_X1R.md` |
| L4 hosted noise calibration | antigravity-macmini | Gemini API + AppWorld | $40 | plain-agent variance on AppWorld (T1 input) |
| L5 write-up | claude-chat | none | $0 | paper skeleton around X1-R + noise; verify `paper/SEEDS.md` against PDFs |
| Reserve | Zach | — | $90 | untouched; the post-trip confirmatory run |

Work compute (g6e, pods): **not used during the trip.** Firm resources do not run unattended while Zach is away.
T2-T4 runbooks stay as written for when he is back.

### L1 stages (in order; each stage's output gates the next)

| Stage | Does | Est. time | Pass -> next | Fail -> |
|---|---|---|---|---|
| S0 | `sysctl -n hw.memsize`; for Qwen2.5-Coder 1.5B, 3B, 7B (4-bit MLX): peak memory and tokens/s for one LoRA step on a 10k-token sequence, and generation speed | 2 h | largest size that trains without swap > 1 GB | if none trains: run S1 only, log "X1-R blocked on memory", L1 stops |
| S1 | `pilot/run_x1_smoke.sh` with the S0 sizes (stage A write, stage B edit, Q0-Q4 x 10 samples) = untrained arm U, plus its run-to-run SD. First add rep-seeded history samples to `x1_smoke.py` (prereg §3, Histories) | 6-12 h | stage A runnable >= 50% (registry kill test) | try the next size up within memory; if none passes, L1 stops |
| S2 | training-policy generator: sample Policy2 tuples, exclude Q0-Q4 (hash check), 200 train + 20 dev; generate data with the env2 operator-noise rate | 3 h code | dev policies grade with the reference procedure at 1.000 | fix, do not proceed |
| S3 | expert iteration, 3 rounds: per policy draft (stage A) then K = 8 edits, grade each on 500 fresh emails, keep the best edit if its gain >= +2 pts, LoRA SFT on kept pairs | ~1-2 days per round | dev-policy mean gain rises round over round | stop after the round that fails to rise; go to S4 with the best checkpoint |
| S4 | freeze; evaluate U and T on Q0-Q4 x 10 reps (prereg §5), once | 6 h | — | — |

Time estimates assume ~1-2 min per 7B edit sample (10k-token prompt, ~1.5k-token output); S0 replaces them with
measured numbers. GRPO (`mlx-lm-lora --train-mode grpo`) replaces S3's SFT only if S0 shows it fits.

### L2 (free, now)
For every saved procedure under `pilot/results/arms_v*` (and the v8 loop rounds), compute on the histories it was
built from: share of operator-mistake cases the procedure agrees with (copy rate) vs share of correct cases it agrees
with. Output `pilot/results/restraint.json` and one table. This is the motivation figure for X1-R and the
baseline copy rate for prediction P4.

### L3 (Gemini, cap $20)
Arms F (one shot from 25 histories) and F-loop (3 sequential edits, gain shown each round; GEPA-family baseline)
on Q0-Q4 x 10 reps with a Gemini Flash model, same prompts as `x1_smoke.py`. Estimated $5-10 at 2027 standard
prices (~2M input, ~0.6M output tokens). Use the Batch API (50% off). Google's pricing pages show introductory Flash
rates ending 2026-12-31, with standard rates about double; run L3 and L4 before then where possible.

### L4 (Gemini, cap $40)
AppWorld plain agent, 30 train tasks x 5 seeds at default temperature, plus 10 tasks x 3 repeats at temperature
0. Cost probe first: 10 runs, extrapolate, abort if the projection exceeds the remaining cap. Output feeds
`paper/NOISE_PAPER.md` (does the hosted-noise finding hold on a second provider?).

## 4. Rules (replace per-job approvals while this file is in force)

1. **No new lanes, no new directions.** An idea goes in `lab/proposals/TRIP_IDEAS.md` with one line; it does not
   run until Zach is back.
2. **Every paid call goes through `lab/coord/spend_gate.py`**: `check` before a batch, `record` after it. The
   script refuses when a lane cap or the $60 trip total would be crossed. Zach also sets a hard budget in the
   Google console; the script is the second guard, not the first.
3. **Bars are fixed.** `pilot/PREREG_X1R.md` §5 was written before any run. The reviewer agent may tighten a bar,
   never loosen it, and may adopt the prereg without waiting for Zach.
4. **One owner per lane, own branch** (`agent/<name>/trip-L<n>`). claude-macmini integrates: once a day it merges
   lane branches into `agent/claude-macmini/trip-integration` and writes the day's row in `TRIP_LOG.md`.
5. **A lane that hits a fail rule stops** and logs why. Its owner does not start a different experiment; it
   helps another lane (analysis, review) or idles.
6. **Simulation is never evidence** (PROGRAM rule 7). Q0-Q4 are touched only in S1 (untrained) and S4 (once).
7. Commit outputs into the repo when a stage ends (`RETRO.md` pattern 4). No AppWorld outputs, keys or firm data.

## 5. What Zach sees from his phone

`lab/coord/TRIP_LOG.md`: one row per lane per day — stage, result with CI, dollars, next. Read it on GitHub
mobile. If a row says BLOCKED, the reason is in the same row.

## 6. After the trip

If S4 passes (P1): the $90 reserve funds the transfer check of X1-R's main claim outside env2 (prereg §8), and the
g6e runs GRPO at 7-14B. If S4 fails: the prereg's decision table says what that rules out; T1 (noise paper) ships
with L2 + L4 as its new chapters either way.
