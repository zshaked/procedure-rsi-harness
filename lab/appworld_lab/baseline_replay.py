"""Replay archived agent replies through each baseline contract's parser. Counts only.

Checks, on the variant pilot's stored replies (no model calls, nothing re-executed):
- aw-base-0 picks the same action the archived loop recorded for every reply;
- the candidate parser never runs text the archived loop did not run;
- how the archived misses split across the candidate's feedback messages.
It cannot say what a model would do after the new feedback or prompt: that needs fresh runs.

    LAB_RUNS_DIR=... python3 lab/appworld_lab/baseline_replay.py
"""
import collections
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baseline  # noqa: E402

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")


def main():
    rows = [json.loads(l) for l in open(RUNS) if l.strip()]
    rows = [r for r in rows if TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    old, new = baseline.get("aw-base-0"), baseline.get("aw-base-1", 6000)
    amb = collections.Counter()
    amb_runs = set()
    n = same0 = wider = 0
    status, changed = collections.Counter(), collections.Counter()
    clip = {4000: 0, 6000: 0}
    for r in rows:
        hit = dict.fromkeys(clip, False)
        for s in (json.loads(l) for l in open(r["trajectory"]) if l.strip()):
            n += 1
            a0, a1 = old.parse_action(s["reply"]), new.parse_action(s["reply"])
            same0 += a0.code == (s["code"] if s["code"] else None)
            wider += a1.code is not None and a1.code != a0.code
            status[a1.status] += 1
            m = baseline._PY_BLOCK.search(s["reply"])
            if m and m.group(1) and baseline.ambiguous_boundary(s["reply"], m):
                rest = s["reply"][m.end():].split("\n", 1)[0].strip()
                amb["python opener read as closer" if rest in ("python", "py") else
                    "other label on the end fence" if rest else "fence inside a code line"] += 1
                amb_runs.add(r["trajectory"])
            if (a0.code is None) != (a1.code is None):
                changed[a1.status] += 1
            m = re.search(r"\[truncated (\d+) chars\]\n```$|\[truncated (\d+) chars\]$", s["output"])
            size = len(s["output"]) if not m else 6000 + int(m.group(1) or m.group(2))
            for k in clip:
                hit[k] |= size > k
        for k in clip:
            clip[k] += hit[k]
    print(f"runs {len(rows)}  replies {n}")
    print(f"aw-base-0 action equals archived action: {same0}/{n}")
    print(f"candidate runs text the archived loop did not: {wider}")
    print(f"replies where run/not-run differs from archive: {sum(changed.values())} {dict(changed)}")
    for k, v in sorted(status.items(), key=lambda x: -x[1]):
        print(f"  {k:18s} {v}")
    print(f"guard g1 would refuse {sum(amb.values())} archived actions in {len(amb_runs)} runs: {dict(amb)}")
    for k, v in clip.items():
        print(f"runs with an observation over {k} chars: {v}/{len(rows)}")


if __name__ == "__main__":
    main()
