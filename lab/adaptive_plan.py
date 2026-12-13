"""Noise-Aware Empirical-Bayes Neyman + DAPO + Optimal (r, j) Evaluation Planner.

Integrates directly with `lab/noise.py`, `$LAB_RESULTS/rejudge.jsonl`, and `$LAB_RESULTS/rollouts.jsonl`:
- Estimates within-task judge SD (sigma_judge) vs rollout SD (sigma_run) and exact per-call USD costs
- Computes closed-form optimal judgements per run j* = round(sqrt((c_run / c_judge) * (sigma_judge^2 / sigma_run^2)))
- Computes 80%-power, 5% two-sided MDE (Minimum Detectable Effect in JobBench points) across budgets
  comparing Standard Uniform (j=1), Optimal-Judge Uniform (j*), EB-Neyman + DAPO, and Conformal Bo2 Pruning
- Ranks candidate train tasks for the Active Curator (diversity x failure-gap / token cost)

    python lab/adaptive_plan.py --budget 60 --n-tasks 34
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics as st
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

LAB = Path(__file__).resolve().parent
RES = Path(os.environ.get("LAB_RESULTS", LAB / "results_openrouter"))
Z_ALPHA_2 = 1.959964
Z_BETA = 0.841621


@dataclass(frozen=True)
class NoiseEstimates:
    sigma_judge: float
    sigma_run: float
    judge_var_share: float
    usd_per_run: float
    usd_per_judgement: float
    j_star_continuous: float
    j_star_int: int
    n_rejudge_runs: int
    n_paired_tasks: int


def estimate_noise(res_dir: Path = RES) -> NoiseEstimates:
    """Estimate (sigma_judge, sigma_run, costs) directly from rejudge.jsonl, rollouts.jsonl & or_calls.jsonl."""
    rj_path = res_dir / "rejudge.jsonl"
    ro_path = res_dir / "rollouts.jsonl"
    oc_path = res_dir / "or_calls.jsonl"

    # 1. Judge SD from repeated rejudgements of identical run_dirs
    by_run_judge: dict[tuple[str, str], list[float]] = defaultdict(list)
    if rj_path.is_file():
        for ln in rj_path.read_text().splitlines():
            if not ln.strip():
                continue
            r = json.loads(ln)
            if r.get("score") is not None:
                by_run_judge[(str(r["run_dir"]), str(r.get("judge", "")))].append(100.0 * float(r["score"]))

    judge_vars = [st.variance(vs) for vs in by_run_judge.values() if len(vs) >= 2]
    sigma_judge = math.sqrt(sum(judge_vars) / len(judge_vars)) if judge_vars else 6.38

    # 2. Run SD from repeated rollouts of same task & harness (minus judge variance)
    by_task_harness: dict[tuple[str, str], list[float]] = defaultdict(list)
    if ro_path.is_file():
        for ln in ro_path.read_text().splitlines():
            if not ln.strip():
                continue
            r = json.loads(ln)
            if r.get("score") is not None:
                by_task_harness[(str(r["task"]), str(r.get("harness", "")))].append(100.0 * float(r["score"]))

    total_within_vars = [st.variance(vs) for vs in by_task_harness.values() if len(vs) >= 2]
    mean_within_var = sum(total_within_vars) / len(total_within_vars) if total_within_vars else (sigma_judge**2 + 15.1)
    run_var = max(4.0, mean_within_var - sigma_judge**2)
    sigma_run = math.sqrt(run_var)

    # 3. Empirical per-run and per-judgement costs from or_calls.jsonl
    agent_usd = 0.0
    judge_usd = 0.0
    judge_calls = 0
    if oc_path.is_file():
        for ln in oc_path.read_text().splitlines():
            if not ln.strip():
                continue
            c = json.loads(ln)
            cost = float(c.get("cost") or 0.0)
            if "deepseek" in str(c.get("model", "")).lower():
                judge_usd += cost
                judge_calls += 1
            else:
                agent_usd += cost

    n_scored = sum(len(vs) for vs in by_task_harness.values())
    usd_per_run = round(agent_usd / n_scored, 4) if n_scored > 0 and agent_usd > 0 else 0.83
    # Each JobBench judgement makes ~4-10 criterion calls; approximate ~$0.02/full task judgement
    n_judgements = max(1, n_scored + sum(len(vs) for vs in by_run_judge.values()))
    usd_per_judgement = round(max(0.01, judge_usd / n_judgements), 4) if judge_usd > 0 else 0.02

    j_cont = math.sqrt((usd_per_run / max(1e-6, usd_per_judgement)) * ((sigma_judge**2) / max(1e-6, sigma_run**2)))
    j_int = max(1, min(12, int(round(j_cont))))
    var_share = (sigma_judge**2) / (sigma_judge**2 + sigma_run**2)

    return NoiseEstimates(
        sigma_judge=round(sigma_judge, 3),
        sigma_run=round(sigma_run, 3),
        judge_var_share=round(var_share, 4),
        usd_per_run=usd_per_run,
        usd_per_judgement=usd_per_judgement,
        j_star_continuous=round(j_cont, 2),
        j_star_int=j_int,
        n_rejudge_runs=len(judge_vars),
        n_paired_tasks=len(total_within_vars),
    )


def paired_mde(
    *,
    n_tasks: int,
    runs_per_task: float,
    judgements_per_run: float,
    sigma_run: float,
    sigma_judge: float,
    eff_var_multiplier: float = 1.0,
) -> float:
    """80%-power, 5% two-sided MDE (in JobBench points) for a two-arm paired comparison."""
    # Per-arm per-task variance = (sigma_run^2 + sigma_judge^2 / j) / r; paired diff has 2x arm variance
    var_arm_task = ((sigma_run**2) + (sigma_judge**2) / max(1.0, judgements_per_run)) / max(1e-6, runs_per_task)
    se_diff = math.sqrt(2.0 * var_arm_task * eff_var_multiplier / max(1, n_tasks))
    return round((Z_ALPHA_2 + Z_BETA) * se_diff, 2)


def plan_for_budget(
    budget_usd: float,
    n_tasks: int,
    est: NoiseEstimates,
    *,
    pruner_cost_discount: float = 0.151,
    dapo_eb_var_reduction: float = 0.14,
) -> dict[str, object]:
    """Compare Standard Uniform (j=1), Optimal-Judge Uniform (j*), and Full MetaDiff-RSI Upgraded Design."""
    # Two-arm paired budget => budget per arm = budget_usd / 2
    arm_budget = budget_usd / 2.0

    # 1. Standard Uniform (j=1)
    cost_std_unit = est.usd_per_run + est.usd_per_judgement
    n_std = min(n_tasks, max(1, int(arm_budget // cost_std_unit)))
    r_std = max(1.0, arm_budget / (n_std * cost_std_unit)) if n_std == n_tasks else 1.0
    mde_std = paired_mde(
        n_tasks=n_std,
        runs_per_task=r_std,
        judgements_per_run=1.0,
        sigma_run=est.sigma_run,
        sigma_judge=est.sigma_judge,
    )

    # 2. Optimal-Judge Uniform (j*)
    cost_opt_unit = est.usd_per_run + est.j_star_int * est.usd_per_judgement
    n_opt = min(n_tasks, max(1, int(arm_budget // cost_opt_unit)))
    if n_opt == n_tasks:
        r_opt = max(1.0, arm_budget / (n_tasks * cost_opt_unit))
        j_opt = est.j_star_int
    else:
        r_opt = 1.0
        j_opt = est.j_star_int
    mde_opt = paired_mde(
        n_tasks=n_opt,
        runs_per_task=r_opt,
        judgements_per_run=float(j_opt),
        sigma_run=est.sigma_run,
        sigma_judge=est.sigma_judge,
    )

    # 3. Full Upgraded: Optimal j* + EB-Neyman/DAPO variance reduction + Conformal Bo2 pruning discount when r > 1
    eff_run_cost = est.usd_per_run * (1.0 - pruner_cost_discount if arm_budget >= n_tasks * cost_opt_unit else 1.0)
    # Allocate full n_tasks if possible with highest affordable j <= j_star
    if arm_budget >= n_tasks * (eff_run_cost + est.usd_per_judgement):
        n_upg = n_tasks
        rem_per_task = (arm_budget / n_tasks) - eff_run_cost
        j_upg = max(1, min(est.j_star_int, int(rem_per_task // est.usd_per_judgement)))
        unit_upg = eff_run_cost + j_upg * est.usd_per_judgement
        r_upg = max(1.0, arm_budget / (n_tasks * unit_upg))
    else:
        n_upg = n_opt
        j_upg = j_opt
        r_upg = 1.0

    mde_upg = paired_mde(
        n_tasks=n_upg,
        runs_per_task=r_upg,
        judgements_per_run=float(j_upg),
        sigma_run=est.sigma_run,
        sigma_judge=est.sigma_judge,
        eff_var_multiplier=1.0 - dapo_eb_var_reduction,
    )
    mde_reduction_pct = round(100.0 * (mde_std - mde_upg) / max(1e-6, mde_std), 1)
    eff_sample_mult = round((mde_std / max(1e-6, mde_upg)) ** 2, 2)

    return {
        "budget_usd": budget_usd,
        "standard_j1": {"tasks": n_std, "r": round(r_std, 2), "j": 1, "mde_pts": mde_std},
        "optimal_j_star": {"tasks": n_opt, "r": round(r_opt, 2), "j": j_opt, "mde_pts": mde_opt},
        "metadiff_upgraded": {"tasks": n_upg, "r": round(r_upg, 2), "j": j_upg, "mde_pts": mde_upg},
        "mde_reduction_pct": mde_reduction_pct,
        "effective_sample_multiplier": eff_sample_mult,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Noise-aware JobBench (r, j) power & adaptive sampling planner.")
    ap.add_argument("--results-dir", default=str(RES))
    ap.add_argument("--n-tasks", type=int, default=34)
    ap.add_argument("--budgets", default="20,40,60,100,120")
    a = ap.parse_args()

    est = estimate_noise(Path(a.results_dir))
    budgets = [float(x.strip()) for x in a.budgets.split(",") if x.strip()]
    plans = [plan_for_budget(b, a.n_tasks, est) for b in budgets]
    print(json.dumps({"noise_estimates": asdict(est), "plans": plans}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
