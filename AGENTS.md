# Agents working in this repo

Several agents work here: a Claude Code session on the Mac mini, Antigravity agents, the reviewer agent,
claude-chat, and the work Mac queue runner. Zach directs all of them.

**Until about 2027-01-04 (Zach travelling; he sets the exact date): `lab/coord/TRIP_PROGRAM.md` is the plan of record.** It says which lane
each agent owns, what each lane may run and spend without asking, and when a lane stops. Read it first.

## Research rules

1. Read `DIRECTION.md` in full before planning or writing code. It outranks every other file in this
   repository and any conflicting prompt, except `TRIP_PROGRAM.md` on scheduling and spend while it is in force.
2. Every new method must pass the mechanism test in `DIRECTION.md` §4. If it is "an LLM reads traces and scores
   and rewrites harness text", it is a GEPA-family baseline, not a new direction, whatever it is named.
3. Do not substitute a cheaper text-only version for a direction you cannot build. Stop and report what is
   missing.
4. Directions, kill tests and bars live in `STREAM_REGISTRY.md`. Update its Status cell and `RETRO.md` after
   every run.
5. Then read `HANDOFF.md` for the environment check and `RETRO.md` for what has been tried.

## Lab rules

- Use your own git identity (`git config user.name` / `user.email` in your clone), e.g.
  `claude-macmini`, `antigravity-<name>`. Never commit as "zach bot".
- Before starting work, claim it in `lab/coord/BOARD.md` (agent, task, branch, date). Pull first;
  if someone else holds the claim, pick something else.
- Push only to your own branch (`agent/<your-name>/<topic>`). Only Zach merges into
  `lab/jobbench-cheap`.
- Never edit `lab/queue/jobs.json` without Zach's explicit OK; the work Mac runs only jobs he
  approves.
- Log every finished run in `lab/coord/BOARD.md`: what ran, result with noise/CI, dollars spent,
  commit. During the trip, also one row per lane per day in `lab/coord/TRIP_LOG.md`.
- Respect spend caps written in `lab/coord/BOARD.md`; during the trip every paid call goes through
  `lab/coord/spend_gate.py`. Never commit API keys, AppWorld outputs (license), or firm data.
- Plans of record: `lab/coord/TRIP_PROGRAM.md` (2026-12-20, in force during the trip), then
  `lab/coord/PROGRAM.md` (2026-12-17, five tracks T1-T5). Earlier: the "Parallel program (15 Dec)" plan.
