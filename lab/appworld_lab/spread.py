"""Pilot stop rule: do harness variants differ by more than seed noise?

Statistic: variance across variants of their mean score, after removing task effects (each run's
score minus its task's mean over all variant runs). Null: the same statistic with variant labels
shuffled among runs of the same task (keeps task difficulty and seed noise; breaks any variant
effect). p = share of null draws >= observed. Also reports seed noise (pooled within
(variant, task) variance) for scale.

    python lab/appworld_lab/spread.py --tag engine_pilot
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aw  # noqa: E402
import worldmodel  # noqa: E402


def stat(v, resid):
    vs = sorted(set(v))
    return float(np.var([resid[v == x].mean() for x in vs]))


def spread(tag: str, perms: int = 5000, seed: int = 0) -> dict:
    # a variance diagnostic over one tag's runs: fits nothing, selects nothing, so no split filter
    runs = [r for r in worldmodel.load_runs(allowed_tasks=worldmodel.ALL_SPLITS)
            if str(r.get("tag", "")).startswith(f"{tag}_v")]
    if len({r["tag"] for r in runs}) < 2:
        return {"error": "fewer than 2 variants with runs", "n_runs": len(runs)}
    task = np.array([r["task"] for r in runs])
    v = np.array([r["tag"] for r in runs])
    y = np.array([r["score"] for r in runs], float)
    resid = y.copy()
    for t in set(task):
        resid[task == t] -= y[task == t].mean()
    obs = stat(v, resid)
    rng = np.random.default_rng(seed)
    null = []
    for _ in range(perms):
        vp = v.copy()
        for t in set(task):
            ii = np.where(task == t)[0]
            vp[ii] = v[rng.permutation(ii)]
        null.append(stat(vp, resid))
    cells = {}
    for r in runs:
        cells.setdefault((r["tag"], r["task"]), []).append(r["score"])
    within = [np.var(c, ddof=1) for c in cells.values() if len(c) > 1]
    means = {x: float(y[v == x].mean()) for x in sorted(set(v))}
    return {"n_runs": len(runs), "n_variants": len(means), "n_tasks": len(set(task)),
            "variant_spread_var": obs, "null_mean": float(np.mean(null)),
            "ratio_to_null": obs / float(np.mean(null)) if np.mean(null) else None,
            "p": float(np.mean([x >= obs for x in null])),
            "seed_sd_within_cell": float(np.sqrt(np.mean(within))) if within else None,
            "variant_means_raw": means, "pass": bool(np.mean([x >= obs for x in null]) < 0.05)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="engine_pilot")
    a = ap.parse_args()
    res = spread(a.tag)
    out = aw.agent.RUNS / "gate" / f"spread_{a.tag}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
