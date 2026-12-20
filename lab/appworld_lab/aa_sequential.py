"""Sequential gate vs A1's fixed gate, at matched run budget, on logged noise (zero spend).

A1 fixed gate: 2 seeds x 20 tasks (40 runs per step), accept if gain >= 1.64 SE (rule as in arms.py).
Sequential gate: look 1 = 1 seed per task (20 runs); stop for futility if z1 < f; otherwise add
seeds up to m total and accept if the paired z on all seeds >= c. z uses the per-task difference
(candidate mean - incumbent mean) and its SD across tasks. f is chosen so expected runs under the
null match A1's 40; c is chosen so the per-step false-accept rate matches A1's. Then power for real
+delta edits is compared. Same noise models as aa_replay.py.
"""
from __future__ import annotations

import json
import math
import random
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aa_replay as R  # noqa: E402


def a1_step(noise, tasks, cur_V, floor, lvl):
    bt = {t: st.mean(noise.draw(t, lvl) for _ in range(2)) for t in tasks}
    diffs = [bt[t] - cur_V[t] for t in tasks]
    g = st.mean(diffs)
    return (g > 0 and g >= floor and sum(x < -0.25 for x in diffs) <= 1), 2 * len(tasks)


def seq_step(noise, tasks, cur_V, lvl, f, c, m):
    runs = {t: [noise.draw(t, lvl)] for t in tasks}

    def z():
        d = [st.mean(runs[t]) - cur_V[t] for t in tasks]
        sd = st.stdev(d) or 1e-9
        return st.mean(d) / (sd / math.sqrt(len(d)))
    if z() < f:
        return False, len(tasks)
    for t in tasks:
        runs[t] += [noise.draw(t, lvl) for _ in range(m - 1)]
    return z() >= c, m * len(tasks)


def trial(pools, kind, gate, n, delta, seed, f=0.0, c=0.0, m=4):
    rng = random.Random(seed)
    noise = R.Noise(pools, kind, rng)
    names = sorted(pools)
    acc = runs = 0
    for _ in range(n):
        tasks = rng.sample(names, 20) if len(names) >= 20 else [rng.choice(names) for _ in range(20)]
        base = {t: [noise.draw(t) for _ in range(2)] for t in tasks}
        var = st.mean([((max(v) - min(v)) ** 2) / 2 for v in base.values()])
        floor = 1.64 * math.sqrt(2 * var / 2 / len(tasks))
        cur_V = {t: st.mean(v) for t, v in base.items()}
        ok, r = a1_step(noise, tasks, cur_V, floor, delta) if gate == "a1" else \
            seq_step(noise, tasks, cur_V, delta, f, c, m)
        acc += ok
        runs += r
    return acc / n, runs / n


def main():
    pools = R.load_pools(Path.home() / "zshaked/lab_runs/appworld/runs.jsonl", "z-ai/glm-5.3", "default")
    out = {}
    for kind in ("empirical", "pooled"):
        a1_null, a1_runs = trial(pools, kind, "a1", 6000, 0.0, 1)
        # futility f: expected runs under null ~= A1's; c: null accept ~= A1's
        best = None
        for m in (3, 4, 5):
            for f in [x / 10 for x in range(0, 21)]:
                p_cont = trial(pools, kind, "seq", 1500, 0.0, 2, f=f, c=99, m=m)[1]
                if p_cont <= a1_runs:
                    break
            lo, hi = 0.0, 4.0
            for _ in range(10):
                c = (lo + hi) / 2
                fa = trial(pools, kind, "seq", 3000, 0.0, 3, f=f, c=c, m=m)[0]
                lo, hi = (c, hi) if fa > a1_null else (lo, c)
            row = {"m": m, "f": f, "c": round(hi, 3)}
            row["null_accept"], row["null_runs"] = (round(x, 4) for x in trial(pools, kind, "seq", 6000, 0.0, 4, f=f, c=hi, m=m))
            for d in (0.05, 0.10, 0.20):
                pa, pr = trial(pools, kind, "seq", 3000, d, 5, f=f, c=hi, m=m)
                row[f"+{d}"] = {"accept": round(pa, 3), "runs": round(pr, 1)}
            out.setdefault(kind, {"a1": {"null_accept": round(a1_null, 4), "runs": a1_runs,
                                         **{f"+{d}": round(trial(pools, kind, 'a1', 3000, d, 5)[0], 3) for d in (0.05, 0.10, 0.20)}},
                                  "sequential": []})["sequential"].append(row)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
