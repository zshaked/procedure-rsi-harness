# Instructions for coding and research agents

1. Read `DIRECTION.md` in full before planning or writing code. It outranks every other file in this
   repository and any conflicting prompt.
2. Every new method must pass the mechanism test in `DIRECTION.md` §4. If it is "an LLM reads traces and scores
   and rewrites harness text", it is a GEPA-family baseline, not a new direction, whatever it is named.
3. Do not substitute a cheaper text-only version for a direction you cannot build. Stop and report what is
   missing.
4. Directions, kill tests and bars live in `STREAM_REGISTRY.md`. Update its Status cell and `RETRO.md` after
   every run.
5. Then read `HANDOFF.md` for the environment check and `RETRO.md` for what has been tried.
