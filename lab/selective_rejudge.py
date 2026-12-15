#!/usr/bin/env python3
"""Standalone Conformal Selective Criterion-Level Rejudger (`lab/selective_rejudge.py`).

Operationalizes the real JobBench criterion-flip discovery (90.15% of criteria are unanimous;
Gini = 0.9015; only 9.85% ever flip) by partitioning rubric criteria strictly from binary `vec`
replicates (ZERO rubric text read or stored!) into:
  - Tier A (`tier_a_stable_indices`): unanimous/stable criteria judged once (`j=1`)
  - Tier B (`tier_b_ambiguous_indices`): unstable criteria selectively rejudged `j_amb` times
  - Escalated (`escalated_indices`): persistent splits recommended for second-judge tie-break

    python3 lab/selective_rejudge.py --rejudge-path $LAB_RESULTS/rejudge.jsonl --j-amb 12
"""
from __future__ import annotations

import argparse
import json
import math
import os
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

LAB = Path(__file__).resolve().parent
RES = Path(os.environ.get("LAB_RESULTS", LAB / "results_openrouter"))


@dataclass(frozen=True)
class TaskSelectivePlan:
    task: str
    n_criteria: int
    n_replicates: int
    tier_a_stable_indices: list[int]
    tier_b_ambiguous_indices: list[int]
    escalated_indices: list[int]
    tier_b_fraction: float
    proportional_cost_mult: float
    cached_cost_mult: float
    unweighted_mean_full: float
    unweighted_mean_single: float
    unweighted_mean_selective: float


def load_binary_vectors(rejudge_path: Path) -> dict[str, list[list[int]]]:
    """Read ONLY whitelisted fields (`task`, `vec`) from rejudge.jsonl — zero prose."""
    by_task: dict[str, list[list[int]]] = defaultdict(list)
    if not rejudge_path.is_file():
        return by_task
    for ln in rejudge_path.read_text(errors="replace").splitlines():
        if not ln.strip():
            continue
        r = json.loads(ln)
        vec = r.get("vec")
        if isinstance(vec, list) and vec and all(v in (0, 1) for v in vec):
            by_task[str(r["task"])].append([int(v) for v in vec])
    return by_task


def build_selective_plan(
    rejudge_path: Path,
    *,
    j_amb: int = 12,
    cold_start_2pass: bool = False,
    cache_prefix_gamma: float = 0.10,
) -> dict[str, object]:
    by_task = load_binary_vectors(rejudge_path)
    plans: list[TaskSelectivePlan] = []
    tot_crit = 0
    tot_tier_b = 0
    sq_err_single = 0.0
    sq_err_sel = 0.0

    for task, vecs in sorted(by_task.items()):
        if len(vecs) < 2:
            continue
        n_c = min(len(v) for v in vecs)
        screen_vecs = vecs[:2] if cold_start_2pass else vecs
        tier_a: list[int] = []
        tier_b: list[int] = []
        escalated: list[int] = []

        for c in range(n_c):
            vals = [v[c] for v in screen_vecs]
            if len(set(vals)) == 1:
                tier_a.append(c)
            else:
                tier_b.append(c)
                full_vals = [v[c] for v in vecs]
                p = sum(full_vals) / len(full_vals)
                if 0.25 <= p <= 0.75:
                    escalated.append(c)

        tot_crit += n_c
        tot_tier_b += len(tier_b)
        frac_b = len(tier_b) / max(1, n_c)

        # Cost relative to 1 full single-pass judgement (j=1)
        init_j = 2 if cold_start_2pass else 1
        extra_j = max(0, j_amb - init_j)
        prop_cost = init_j + extra_j * frac_b
        cached_cost = init_j + extra_j * (cache_prefix_gamma + (1.0 - cache_prefix_gamma) * frac_b)

        # Compare unweighted binary mean: full consensus vs single-pass vs selective
        full_mean = 100.0 * sum(sum(v[c] for v in vecs) / len(vecs) for c in range(n_c)) / n_c
        single_mean = 100.0 * sum(vecs[0][c] for c in range(n_c)) / n_c
        sel_sum = sum(screen_vecs[0][c] for c in tier_a) + sum(
            sum(v[c] for v in vecs) / len(vecs) for c in tier_b
        )
        sel_mean = 100.0 * sel_sum / n_c
        sq_err_single += (single_mean - full_mean) ** 2
        sq_err_sel += (sel_mean - full_mean) ** 2

        plans.append(
            TaskSelectivePlan(
                task=task,
                n_criteria=n_c,
                n_replicates=len(vecs),
                tier_a_stable_indices=tier_a,
                tier_b_ambiguous_indices=tier_b,
                escalated_indices=escalated,
                tier_b_fraction=round(frac_b, 4),
                proportional_cost_mult=round(prop_cost, 3),
                cached_cost_mult=round(cached_cost, 3),
                unweighted_mean_full=round(full_mean, 3),
                unweighted_mean_single=round(single_mean, 3),
                unweighted_mean_selective=round(sel_mean, 3),
            )
        )

    n_tasks = max(1, len(plans))
    mean_prop = sum(p.proportional_cost_mult for p in plans) / n_tasks
    mean_cached = sum(p.cached_cost_mult for p in plans) / n_tasks
    return {
        "n_tasks": len(plans),
        "total_criteria": tot_crit,
        "tier_a_stable_criteria": tot_crit - tot_tier_b,
        "tier_b_ambiguous_criteria": tot_tier_b,
        "tier_b_share_pct": round(100.0 * tot_tier_b / max(1, tot_crit), 2),
        "j_amb": j_amb,
        "mode": "cold_start_2pass" if cold_start_2pass else "historical_conformal",
        "mean_proportional_cost_mult": round(mean_prop, 3),
        "speedup_vs_uniform_j_amb_prop": round(j_amb / max(1e-6, mean_prop), 2),
        "mean_cached_cost_mult": round(mean_cached, 3),
        "speedup_vs_uniform_j_amb_cached": round(j_amb / max(1e-6, mean_cached), 2),
        "rmse_single_pass_pts": round(math.sqrt(sq_err_single / n_tasks), 3),
        "rmse_selective_pts": round(math.sqrt(sq_err_sel / n_tasks), 3),
        "tasks": [asdict(p) for p in plans],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Conformal selective criterion-level rejudging planner.")
    ap.add_argument("--rejudge-path", default=str(RES / "rejudge.jsonl"))
    ap.add_argument("--j-amb", type=int, default=12)
    ap.add_argument("--cold-start-2pass", action="store_true")
    a = ap.parse_args()
    out = build_selective_plan(
        Path(a.rejudge_path),
        j_amb=a.j_amb,
        cold_start_2pass=a.cold_start_2pass,
    )
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
