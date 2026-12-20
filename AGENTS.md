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

## Local Mac mini coordination (`~/lab-coord/`)

- On the shared 16 GB M4 Mac mini, both `claude-macmini` and `antigravity-macmini` MUST coordinate GPU memory via `~/lab-coord/gpu.lock` before loading any Ollama or MLX model.
- Check lock status with `python3 ~/lab-coord/gpu_lock.py status` and wrap local GPU commands with `python3 ~/lab-coord/gpu_lock.py run -- <cmd>` so two models never OOM each other.
- Keep `~/lab-coord/LIVE.md` updated (<20 lines) with your active task, branch, and GPU lock state; clear your entry when idle.
- CPU-only coding, git, and unit tests do not need `gpu.lock`, but never bypass a held lock for inference or training.
