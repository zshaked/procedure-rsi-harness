"""A/A replay of A1's acceptance rule on logged run noise (zero spend, no model calls).

Question (Codex proposal, 2026-12-20): how often does a whole A1 search accept a candidate that is
an UNCHANGED copy of the current harness, and how often does it accept a genuinely better one?

Every candidate here is a copy whose runs are drawn from the plain agent's logged per-task score
distribution (or that distribution shifted by +delta, for the corrective control). The decision
logic mirrors arms.Search.run() exactly (arms.py ~390-460):
  baseline  gate_seeds runs per validation task -> cur_V (task means) and
            floor = 1.64 * sqrt(2 * var / gate_seeds / n_tasks), var = mean per-task sample variance
  each step gate_seeds fresh runs of the candidate per task; gain = mean(task mean - cur_V);
            regress = #tasks with diff < -0.25; accept iff gain > 0, gain >= floor * threshold and
            regress <= 1; on accept cur_V is replaced by the candidate's task means
  halving   optional (A5): `proposals` copies scored with 1 seed on growing task subsets against
            cur_V, best survives, then the same gate
Noise models (sensitivity): 'empirical' resamples each task's logged scores; 'pooled' uses the
task's logged mean plus a residual drawn from all tasks' pooled residuals (clipped to [0, 1]);
'binary' turns each draw into full success (score == 1).

    python lab/appworld_lab/aa_replay.py --searches 4000 --out aa_replay.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import statistics as st
from datetime import datetime
from pathlib import Path


def load_pools(runs_path: Path, model: str, mode: str) -> dict[str, list[float]]:
    """Plain-harness scores per task. mode 'default': default-temperature runs; 't0': temperature 0.
    Drops errored runs and the 3 smoke-run pairs that executed concurrently on a shared output."""
    rows = []
    for line in runs_path.read_text().splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("harness") != "plain" or r.get("model") != model or r.get("error") or r.get("synthetic") \
                or r.get("score") is None:
            continue
        t0 = str(r.get("tag", "")).startswith(("temp0_", "edit6_")) or r.get("temperature") == 0
        if (mode == "t0") != t0:
            continue
        rows.append(r)
    # concurrent duplicates: same (tag, task, seed) whose time windows overlap -> drop both
    by = {}
    for r in rows:
        by.setdefault((r["tag"], r["task"], r.get("seed")), []).append(r)
    keep = []
    for v in by.values():
        if len(v) == 2:
            a, b = sorted(v, key=lambda r: r["t"])
            ta = datetime.fromisoformat(a["t"]).timestamp()
            tb = datetime.fromisoformat(b["t"]).timestamp()
            if tb - b["secs"] < ta:
                continue
        keep += v
    pools = {}
    for r in keep:
        pools.setdefault(r["task"], []).append(float(r["score"]))
    return {t: v for t, v in pools.items() if len(v) >= 2}


class Noise:
    def __init__(self, pools, kind, rng):
        self.pools, self.kind, self.rng = pools, kind, rng
        self.mean = {t: st.mean(v) for t, v in pools.items()}
        self.resid = [x - self.mean[t] for t, v in pools.items() for x in v]

    def draw(self, task, delta=0.0):
        if self.kind == "pooled":
            x = self.mean[task] + self.rng.choice(self.resid)
        else:
            x = self.rng.choice(self.pools[task])
        x = min(1.0, max(0.0, x + delta))
        if self.kind == "binary":
            x = 1.0 if x >= 0.999 else 0.0
        return x


def search(noise: Noise, tasks, steps, gate_seeds, threshold, regress_rule, halving, proposals,
           deltas_by_step, rng):
    """One A1 search. deltas_by_step[s] = true improvement of step s's (single) real candidate;
    other candidates are copies. Returns list of (step, accepted, was_real_improvement)."""
    base = {t: [noise.draw(t) for _ in range(gate_seeds)] for t in tasks}
    var = st.mean([((max(v) - min(v)) ** 2) / 2 for v in base.values()]) if gate_seeds > 1 else 0.04
    floor = 1.64 * math.sqrt(2 * var / max(1, gate_seeds) / len(tasks))
    cur_V = {t: st.mean(v) for t, v in base.items()}
    level = 0.0  # true improvement of the incumbent over plain
    out = []
    for s in range(steps):
        d_real = deltas_by_step[s]
        cands = [level + d_real] + [level] * (proposals - 1)  # true level of each candidate
        if halving and len(cands) > 1:
            alive, n = list(range(len(cands))), 2
            while len(alive) > 1:
                sub = rng.sample(tasks, min(n, len(tasks)))
                sc = {i: st.mean(noise.draw(t, cands[i]) - cur_V[t] for t in sub) for i in alive}
                alive = sorted(alive, key=lambda i: -sc[i])[: max(1, len(alive) // 2)]
                if n >= len(tasks):
                    break
                n = min(len(tasks), n * 2)
            pick = alive[0]
        else:
            pick = 0
        bt = {t: st.mean(noise.draw(t, cands[pick]) for _ in range(gate_seeds)) for t in tasks}
        diffs = [bt[t] - cur_V[t] for t in tasks]
        gain = st.mean(diffs)
        regress = sum(1 for x in diffs if x < -0.25)
        ok = gain > 0 and gain >= floor * threshold and (not regress_rule or regress <= 1)
        real = cands[pick] > level + 1e-12
        out.append((s, ok, real))
        if ok:
            cur_V = {**cur_V, **bt}
            level = cands[pick]
    return out


def rate(pools, kind, cfg, n, delta, seed):
    rng = random.Random(seed)
    noise = Noise(pools, kind, rng)
    names = sorted(pools)
    any_false, false_steps, true_acc, true_steps = 0, 0, 0, 0
    for _ in range(n):
        tasks = rng.sample(names, cfg["tasks"]) if cfg["tasks"] <= len(names) else \
            [rng.choice(names) for _ in range(cfg["tasks"])]
        deltas = [delta if (delta and s == 0) else 0.0 for s in range(cfg["steps"])]
        res = search(noise, tasks, cfg["steps"], cfg["gate_seeds"], cfg["threshold"], cfg["regress_rule"],
                     cfg["halving"], cfg["proposals"], deltas, rng)
        fa = [ok for s, ok, real in res if not real]
        any_false += any(fa)
        false_steps += sum(fa)
        true_acc += sum(1 for s, ok, real in res if real and ok)
        true_steps += 1 if delta else 0  # the real edit is offered once per search (step 0)
    return {"search_false_accept": round(any_false / n, 4),
            "false_accepts_per_search": round(false_steps / n, 3),
            "real_edit_accept": round(true_acc / true_steps, 4) if true_steps else None}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", default=str(Path(os.environ.get("LAB_RUNS_DIR", Path.home() / "lab_runs"))
                                          / "appworld" / "runs.jsonl"))
    ap.add_argument("--model", default="z-ai/glm-5.3")
    ap.add_argument("--searches", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out")
    a = ap.parse_args()
    A1 = dict(tasks=20, steps=6, gate_seeds=2, threshold=1.0, regress_rule=True, halving=False, proposals=1)
    variants = {
        "A1 default": A1,
        "A1 no regression rule": {**A1, "regress_rule": False},
        "A1 threshold 0 (gain > 0 only)": {**A1, "threshold": 0.0, "regress_rule": False},
        "A1 gate_seeds 1": {**A1, "gate_seeds": 1},
        "A5-style best-of-4 halving + gate": {**A1, "halving": True, "proposals": 4},
        "A1, 20 steps": {**A1, "steps": 20},
    }
    report = {"what": "A/A replay of A1's acceptance rule on logged plain-agent noise; zero spend", "pools": {}}
    for mode in ("default", "t0"):
        pools = load_pools(Path(a.runs), a.model, mode)
        report["pools"][mode] = {"tasks": len(pools), "runs": sum(len(v) for v in pools.values()),
                                 "mean_within_task_sd": round(st.mean(st.stdev(v) for v in pools.values()), 4)}
        if len(pools) < 5:
            continue
        for kind in ("empirical", "pooled", "binary"):
            for name, cfg in variants.items():
                row = {"aa": rate(pools, kind, cfg, a.searches, 0.0, a.seed)}
                for dlt in (0.05, 0.10, 0.20):
                    row[f"real_+{dlt}"] = rate(pools, kind, cfg, a.searches // 2, dlt, a.seed + 1)["real_edit_accept"]
                report.setdefault("results", {}).setdefault(mode, {}).setdefault(kind, {})[name] = row
    txt = json.dumps(report, indent=1)
    if a.out:
        Path(a.out).write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
