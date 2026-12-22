"""Can a cheap action feature from the first steps of a run predict whether that run solves the
task, beyond which task it is and how long the run is? Archived variant-pilot runs, counts only.

Features use only the first K steps, so they are fixed before the outcome. The comparison is
within task (task difficulty removed): each feature and the outcome are centred on their task
mean. Reported per feature: within-task correlation with success, the same after removing run
length (steps), and a p-value from shuffling outcomes within each task. Holm across features.

    LAB_RUNS_DIR=... python3 lab/appworld_lab/early_feature_check.py [K]
"""
import collections
import json
import math
import os
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doc_lookup_check as d  # noqa: E402

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")
SKIP = ("api_docs", "supervisor")


def features(steps, k):
    head = steps[:k]
    calls = d.steps_calls(head)
    flat = [c for step in calls for c in step]
    return {
        "doc lookups": sum(app == "api_docs" and api == "show_api_doc" for app, api, _ in flat),
        "API list lookups": sum(app == "api_docs" and api == "show_api_descriptions" for app, api, _ in flat),
        "distinct app APIs called": len({(app, api) for app, api, _ in flat if app not in SKIP}),
        "format misses": sum((s.get("output") or "").startswith("No ```python block found") for s in head),
        "execution errors": sum("Execution failed" in (s.get("output") or "")[:200] for s in head),
        "output tokens": sum(s.get("tokens_out") or 0 for s in head),
        "calls per step": len(flat) / max(1, len(head)),
    }


def centre(rows, key):
    by = collections.defaultdict(list)
    for r in rows:
        by[r["task"]].append(r[key])
    mean = {t: sum(v) / len(v) for t, v in by.items()}
    return [r[key] - mean[r["task"]] for r in rows]


def corr(x, y):
    sx, sy = math.sqrt(sum(a * a for a in x)), math.sqrt(sum(b * b for b in y))
    return sum(a * b for a, b in zip(x, y)) / (sx * sy) if sx and sy else 0.0


def resid(x, z):
    b = sum(a * c for a, c in zip(x, z)) / sum(c * c for c in z)
    return [a - b * c for a, c in zip(x, z)]


def main():
    k = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    rows = []
    for line in open(RUNS):
        r = json.loads(line) if line.strip() else None
        if r and TAG.fullmatch(r.get("tag", "")) and r["completed"]:
            steps = [json.loads(l) for l in open(r["trajectory"]) if l.strip()]
            if len(steps) > k:      # the run was still going after the window
                rows.append({"task": r["task"], "y": float(r["success"]), "steps": float(r["steps"]), **features(steps, k)})
    n_by = collections.Counter(r["task"] for r in rows)
    mixed = {t for t in n_by if 0 < sum(r["y"] for r in rows if r["task"] == t) < n_by[t]}
    rows = [r for r in rows if r["task"] in mixed]
    names = [f for f in rows[0] if f not in ("task", "y", "steps")]
    y, z = centre(rows, "y"), centre(rows, "steps")
    print(f"first {k} steps; runs {len(rows)} on {len(mixed)} tasks with both solved and failed runs")
    print(f"run length (steps) vs success, within task: r = {corr(z, y):+.3f}")
    idx = collections.defaultdict(list)
    for i, r in enumerate(rows):
        idx[r["task"]].append(i)
    rng = random.Random(0)
    perms = []
    for _ in range(4000):
        yp = y[:]
        for ids in idx.values():
            vals = [y[i] for i in ids]
            rng.shuffle(vals)
            for i, v in zip(ids, vals):
                yp[i] = v
        perms.append(yp)
    out = []
    for f in names:
        x = centre(rows, f)
        if not any(x):
            out.append((f, 0.0, 0.0, 1.0))
            continue
        xr = resid(x, z)
        obs = corr(xr, resid(y, z))
        p = sum(abs(corr(xr, resid(yp, z))) >= abs(obs) - 1e-12 for yp in perms) / len(perms)
        out.append((f, corr(x, y), obs, p))
    order = sorted(out, key=lambda t: t[3])
    m, worst = len(order), 0.0
    for i, (f, r0, r1, p) in enumerate(order):
        worst = max(worst, min(1.0, p * (m - i)))
        print(f"  {f:26s} r = {r0:+.3f}   after length r = {r1:+.3f}   p = {p:.3f}   Holm = {worst:.3f}")


if __name__ == "__main__":
    main()
