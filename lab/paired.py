"""Paired comparison of two sets of runs on the same tasks (score points, 0-100).

Each side is one or more rollout tags; a task's score is the mean over that side's runs (and,
with --rejudged, over all same-judge re-judgements of each run). Reports the mean paired gain,
a bootstrap 95% CI, wins/ties/losses, and whether the gain clears a noise floor.

    python lab/paired.py --a rep_a --b canary_20                     # canary vs plain agent
    python lab/paired.py --a rep_a,rep_b --b final_h001 --floor 4.3 --rejudged deepseek-v4-1-flash
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics as st
from collections import defaultdict
from pathlib import Path

RES = Path(os.environ.get("LAB_RESULTS", Path(__file__).resolve().parent / "results"))


def side(tags: set[str], judge: str) -> dict[str, float]:
    rj = defaultdict(list)
    p = RES / "rejudge.jsonl"
    if judge and p.is_file():
        for l in p.read_text().splitlines():
            r = json.loads(l)
            if r.get("judge") == judge and r.get("score") is not None:
                rj[r["run_dir"]].append(100 * r["score"])
    per = defaultdict(list)
    for l in (RES / "rollouts.jsonl").read_text().splitlines():
        r = json.loads(l)
        if r.get("tag") in tags and r.get("score") is not None:
            xs = rj.get(r.get("run_dir", ""), [])
            per[r["task"]].append(st.mean(xs) if xs else 100 * r["score"])
    return {t: st.mean(v) for t, v in per.items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True, help="reference tags (comma list)")
    ap.add_argument("--b", required=True, help="candidate tags (comma list)")
    ap.add_argument("--rejudged", default="", help="average over re-judgements by this judge")
    ap.add_argument("--floor", type=float, default=0.0, help="noise floor in points")
    ap.add_argument("--boot", type=int, default=10000)
    a = ap.parse_args()
    A, B = side(set(a.a.split(",")), a.rejudged), side(set(a.b.split(",")), a.rejudged)
    tasks = sorted(set(A) & set(B))
    if len(tasks) < 3:
        raise SystemExit(f"only {len(tasks)} common tasks")
    d = [B[t] - A[t] for t in tasks]
    rng = random.Random(0)
    boots = sorted(st.mean(rng.choice(d) for _ in d) for _ in range(a.boot))
    lo, hi = boots[int(0.025 * a.boot)], boots[int(0.975 * a.boot) - 1]
    out = {"n": len(tasks), "mean_a": round(st.mean(A[t] for t in tasks), 2),
           "mean_b": round(st.mean(B[t] for t in tasks), 2), "gain": round(st.mean(d), 2),
           "ci95": [round(lo, 2), round(hi, 2)], "sd_diff": round(st.stdev(d), 2),
           "wins": sum(x > 0.5 for x in d), "ties": sum(abs(x) <= 0.5 for x in d),
           "losses": sum(x < -0.5 for x in d), "floor": a.floor,
           "clears_floor": lo > a.floor, "per_task": {t: round(x, 1) for t, x in zip(tasks, d)}}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
