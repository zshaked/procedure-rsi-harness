# Agents working in this repo

Several agents work here: a Claude Code session on the Mac mini, Antigravity agents, and the work
Mac queue runner. Zach directs all of them.

## Rules

- Use your own git identity (`git config user.name` / `user.email` in your clone), e.g.
  `claude-macmini`, `antigravity-<name>`. Never commit as "zach bot".
- Before starting work, claim it in `lab/coord/BOARD.md` (agent, task, branch, date). Pull first;
  if someone else holds the claim, pick something else.
- Push only to your own branch (`agent/<your-name>/<topic>`). Only Zach merges into
  `lab/jobbench-cheap`.
- Never edit `lab/queue/jobs.json` without Zach's explicit OK; the work Mac runs only jobs he
  approves.
- Log every finished run in `lab/coord/BOARD.md`: what ran, result with noise/CI, dollars spent,
  commit.
- Respect spend caps written in `lab/coord/BOARD.md`. Never commit API keys, AppWorld outputs
  (license), or firm data.
- Plan of record (Zach, 2026-12-17): `lab/coord/PROGRAM.md`, five tracks T1-T5. Earlier: the "Parallel program (15 Dec)" plan; main bet was a harness world model enabling
  a meta-improver.
