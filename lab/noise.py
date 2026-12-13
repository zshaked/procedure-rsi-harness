"""Noise decomposition: how much of a score's spread is the judge, the run, and the task?

Reads $LAB_RESULTS/rollouts.jsonl (repeated runs of ONE harness, listed with --tags) and
$LAB_RESULTS/rejudge.jsonl (repeated judgements from rejudge.py). Reports, in score points (0-100):
  judge SD   - spread of one run's score across re-judgements by the same judge
  run SD     - spread across repeated runs of the same task (judge noise removed)
  task SD    - spread of task means (fixed effect: cancels in a paired comparison)
  flip rate  - share of rubric criteria whose verdict changes on re-judging
  agreement  - per-criterion agreement / Cohen's kappa between judge families
and a cost table: paired task runs needed to detect a gain of d points (80% power, 5% two-sided)
for designs with r runs per task per arm and j judgements per run.

    python lab/noise.py --tags rep_a,rep_b,rep_c --judge deepseek-v4-1-flash --usd-per-run 0.83
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics as st
from collections import defaultdict
from pathlib import Path

RES = Path(os.environ.get("LAB_RESULTS", Path(__file__).resolve().parent / "results"))


def kappa(a: list[int], b: list[int]) -> float | None:
    n = len(a)
    if not n:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return None if pe == 1 else (po - pe) / (1 - pe)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tags", required=True, help="tags of repeated runs of the SAME harness")
    ap.add_argument("--judge", required=True, help="primary judge name as in rejudge.jsonl")
    ap.add_argument("--usd-per-run", type=float, default=0.83)
    ap.add_argument("--usd-per-judgement", type=float, default=0.02)
    ap.add_argument("--out", default=str(RES / "noise.json"))
    a = ap.parse_args()
    tags = a.tags.split(",")

    rj = defaultdict(dict)  # run_dir -> judge -> rep -> (score, vec)
    p = RES / "rejudge.jsonl"
    for l in (p.read_text().splitlines() if p.is_file() else []):
        r = json.loads(l)
        if r.get("score") is not None:
            rj[r["run_dir"]].setdefault(r["judge"], {})[r["rep"]] = (100 * r["score"], r.get("vec"))

    runs = defaultdict(list)  # task -> [run_dir]
    for l in (RES / "rollouts.jsonl").read_text().splitlines():
        r = json.loads(l)
        if r.get("tag") in tags and r.get("score") is not None and r.get("run_dir"):
            runs[r["task"]].append(r["run_dir"])

    # judge noise: within-run variance across same-judge judgements
    jv, flips, nflip = [], 0, 0
    for rd, by in rj.items():
        reps = by.get(a.judge, {})
        if len(reps) >= 2:
            jv.append(st.variance([s for s, _ in reps.values()]))
            vecs = [v for _, v in reps.values() if v]
            if len(vecs) >= 2 and len({len(v) for v in vecs}) == 1:
                for col in zip(*vecs):
                    nflip += 1
                    flips += len(set(col)) > 1
    var_j = st.mean(jv) if jv else None

    # run noise: across repeated runs of a task, using judge-averaged scores
    def run_score(rd):
        reps = rj.get(rd, {}).get(a.judge, {})
        return st.mean(s for s, _ in reps.values()) if reps else None
    rv, tmeans, kj = [], [], []
    for task, rds in runs.items():
        xs = [x for x in (run_score(rd) for rd in rds) if x is not None]
        kj += [len(rj.get(rd, {}).get(a.judge, {})) for rd in rds]
        if len(xs) >= 2:
            rv.append(st.variance(xs))
        if xs:
            tmeans.append(st.mean(xs))
    k_bar = st.mean(kj) if kj else 1
    var_r = None
    if rv:  # remove the judge noise still inside judge-averaged run scores
        var_r = max(0.0, st.mean(rv) - (var_j or 0) / max(1, k_bar))

    # cross-judge agreement on the same runs
    agree = {}
    judges = sorted({j for by in rj.values() for j in by})
    for other in judges:
        if other == a.judge:
            continue
        A, B = [], []
        for by in rj.values():
            if a.judge in by and other in by:
                va = next((v for _, v in by[a.judge].values() if v), None)
                vb = next((v for _, v in by[other].values() if v), None)
                if va and vb and len(va) == len(vb):
                    A += va
                    B += vb
        if A:
            agree[other] = {"criteria": len(A), "agreement": round(sum(x == y for x, y in zip(A, B)) / len(A), 3),
                            "kappa": round(kappa(A, B), 3) if kappa(A, B) is not None else None}

    out = {"tags": tags, "judge": a.judge, "tasks": len(runs),
           "judge_sd": round(math.sqrt(var_j), 2) if var_j is not None else None,
           "run_sd": round(math.sqrt(var_r), 2) if var_r is not None else None,
           "task_sd": round(st.stdev(tmeans), 2) if len(tmeans) > 1 else None,
           "criterion_flip_rate": round(flips / nflip, 3) if nflip else None,
           "cross_judge": agree, "designs": []}
    if var_r is not None and var_j is not None:
        for r_ in (1, 2, 3):
            for j_ in (1, 3):
                sd_d = math.sqrt(2 * (var_r + var_j / j_) / r_)  # SD of a per-task paired difference
                for d in (3, 5, 10):
                    n = math.ceil((2.8 * sd_d / d) ** 2)
                    usd = n * 2 * r_ * (a.usd_per_run + j_ * a.usd_per_judgement)
                    out["designs"].append({"runs_per_arm": r_, "judgements": j_, "gain": d,
                                           "paired_tasks": n, "usd": round(usd)})
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "designs"}, indent=1))
    for row in out["designs"]:
        print(f"  runs/arm {row['runs_per_arm']}  judgements {row['judgements']}  "
              f"gain {row['gain']:>2}: {row['paired_tasks']:>4} paired tasks  ~${row['usd']}")


if __name__ == "__main__":
    main()
