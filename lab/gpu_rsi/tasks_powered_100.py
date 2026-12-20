"""Powered n=100 Held-Out Python Benchmark Lockbox for 8-GPU SageMaker Pods.

Zero external runtime dependencies (pure Python stdlib). Combines:
  - `CORE_15` (15 held-out tasks, 96 hidden assertions) from `tasks_bundle.py`
  - `EXT_15`  (15 held-out tasks, 105 hidden assertions) from `tasks_bundle.py`
  - `POWERED_70` (70 brand-new deterministic, multi-constraint parametric held-out tasks,
    490 hidden assertions across 7 real-world problem families x 10 variants)
  = `TEST_100` (100 held-out tasks, 691 hidden assertions)

7 New Problem Families (10 parametric tasks each, 7 hidden assertions per task):
  1. `ledger`    (`reconciliation`): Financial GL ledger reconciliation (fees, cutoffs, reserves, control-balance checks, atomic rejection)
  2. `sched`     (`algorithmic`):    Interval & multi-slot resource scheduling (cooldowns, blackouts, capacity, tie-breaking)
  3. `invfx`     (`reconciliation`): FIFO/LIFO inventory & FX lot accounting (shelf-life expiry, commissions, atomic short-sale guard)
  4. `dag`       (`algorithmic`):    DAG dependency & critical-path planning (handoff lags, risk-group scaling, cycle/self-dep errors, CPM slack)
  5. `quota`     (`algorithmic`):    Sliding-window rate-limiting & quotas (inclusive/exclusive boundaries, tiers, global caps, chronological guard)
  6. `stats`     (`data_pipeline`):  Weighted statistical & outlier audits (weighted quantiles, Z-score/IQR outliers, Kish ESS, clean mean)
  7. `rules`     (`data_pipeline`):  Safe expression & policy-rule parsing (`forbid_eval=True`, arithmetic functions & boolean rule engines)

Statistical Motivation (Paired Binary MDE at alpha=0.05 two-sided, power=0.80, 1 seed/task):
  - `n=15`  (`core15`):     McNemar b=0 min=+40.0pp | MDE: 16.50pp (sd=0.15), 27.50pp (sd=0.25), 38.51pp (sd=0.35)
  - `n=30`  (`test30`):     McNemar b=0 min=+20.0pp | MDE: 11.23pp (sd=0.15), 18.71pp (sd=0.25), 26.20pp (sd=0.35)
  - `n=100` (`powered100`): McNemar b=0 min= +6.0pp | MDE:  6.00pp (sd=0.15), 10.00pp (sd=0.25), 14.01pp (sd=0.35)

STRICT DISJOINTNESS INVARIANT:
  - 0 overlap in `task_id` and `function_name` with `TRAIN_30` (tasks_bundle.py).
  - 0 overlap in `task_id` and `function_name` with `frontier_curriculum.py` (160 RLVR curriculum tasks).
  - 100/100 (0.0% FN) pass rate of reference solutions on hidden tests, `run_sound_checks`, and `run_task_agnostic_checks`.
"""

from __future__ import annotations

import math
import re
import sys
from pathlib import Path
from statistics import NormalDist
from typing import Any

GPU_RSI_DIR = Path(__file__).resolve().parent
if str(GPU_RSI_DIR) not in sys.path:
    sys.path.insert(0, str(GPU_RSI_DIR))

from tasks_bundle import (  # noqa: E402
    CATEGORIES,
    CORE_15,
    EXT_15,
    TEST_30,
    TRAIN_30,
    BenchmarkTask,
)

TEST_SPLIT_CHOICES: tuple[str, ...] = ("core15", "test30", "fresh70", "powered100")

# Exact one-sided t quantiles for df=1..30 at p=0.975 (alpha=0.05 two-sided) and p=0.80 (power=0.80)
_T975: tuple[float, ...] = (
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
)
_T80: tuple[float, ...] = (
    1.376, 1.061, 0.978, 0.941, 0.920, 0.906, 0.896, 0.889, 0.883, 0.879,
    0.876, 0.873, 0.870, 0.868, 0.866, 0.865, 0.863, 0.862, 0.861, 0.860,
    0.859, 0.858, 0.858, 0.857, 0.856, 0.856, 0.855, 0.855, 0.854, 0.854,
)

# Canonical prefixes of `meta-rsi-harness/research/rlvr_grpo_mlx/frontier_curriculum.py`
_FRONTIER_ID_PREFIXES: tuple[str, ...] = (
    "curr_ledger_",
    "curr_interval_",
    "curr_fifo_",
    "curr_dag_",
    "curr_ratelimit_",
    "curr_wstats_",
    "curr_schema_",
    "curr_expr_",
)
_FRONTIER_FN_RE = re.compile(
    r"^(?:reconcile_ledger|schedule_intervals|audit_fifo_lots|plan_dag|"
    r"evaluate_rate_limit|audit_weighted_metric|validate_schema_batch|eval_safe_expr)_f[1-8]_l[1-5]_\d+$"
)


# ---------------------------------------------------------------------------
# Pure-Stdlib Paired MDE & Power Calculations
# ---------------------------------------------------------------------------


def _t_quantile(p: float, df: int) -> float:
    """Accurate pure-stdlib Student-t quantile (exact table for df<=30, Cornish-Fisher for df>30)."""
    if df < 1:
        raise ValueError(f"df must be >= 1, got {df}")
    if df <= 30 and abs(p - 0.975) < 1e-9:
        return _T975[df - 1]
    if df <= 30 and abs(p - 0.80) < 1e-9:
        return _T80[df - 1]
    z = NormalDist().inv_cdf(p)
    return z + (z**3 + z) / (4.0 * df) + (5.0 * z**5 + 16.0 * z**3 + 3.0 * z) / (96.0 * df**2)


def mcnemar_min_discordant_wins(alpha: float = 0.05) -> int:
    """Minimum discordant wins `a_wins` (with `b_wins=0`) for exact two-sided McNemar p < alpha."""
    k = 1
    while (2.0 / (2**k)) >= alpha:
        k += 1
    return k


def estimate_paired_mde(
    n_tasks: int,
    *,
    run_sd: float | None = None,
    base_repeat_scores: list[list[float]] | None = None,
    seeds_per_task: int = 1,
    task_sd: float = 0.0,
    alpha: float = 0.05,
    power: float = 0.80,
) -> dict[str, Any]:
    """Compute paired-design Minimum Detectable Effect (MDE) and exact McNemar floor.

    Consistent with `lab/power.py`:
      - If `base_repeat_scores` (list of per-task repeat score lists, each len >= 2) is provided,
        estimates pooled within-task run noise `sigma_run = sqrt(sum((x - mean_t)^2) / dof)`.
      - `sd_per_task_diff = sqrt(2 * sigma_run^2 / seeds_per_task + task_sd^2)`
      - `mde = (t_{1-alpha/2, n-1} + t_{power, n-1}) * sd_per_task_diff / sqrt(n_tasks)`
      - Also reports exact two-sided McNemar minimum lift (`b_wins=0`) and analytical MDE grid
        at `run_sd in (0.15, 0.25, 0.35)`.
    """
    if n_tasks < 2:
        raise ValueError(f"n_tasks must be >= 2 for paired MDE, got {n_tasks}")
    if seeds_per_task < 1:
        raise ValueError(f"seeds_per_task must be >= 1, got {seeds_per_task}")

    mult = _t_quantile(1.0 - alpha / 2.0, n_tasks - 1) + _t_quantile(power, n_tasks - 1)

    def _mde_for(sd: float) -> float:
        sd_d = math.sqrt(2.0 * (sd**2) / float(seeds_per_task) + float(task_sd) ** 2)
        return mult * sd_d / math.sqrt(float(n_tasks))

    measured_sigma: float | None = None
    repeat_cells = 0
    repeat_dof = 0
    if base_repeat_scores is not None:
        valid_cells = [list(map(float, row)) for row in base_repeat_scores if len(row) >= 2]
        repeat_cells = len(valid_cells)
        repeat_dof = sum(len(row) - 1 for row in valid_cells)
        if repeat_dof > 0:
            ss = sum(sum((x - (sum(row) / len(row))) ** 2 for x in row) for row in valid_cells)
            measured_sigma = math.sqrt(ss / float(repeat_dof))

    effective_sd = run_sd if run_sd is not None else (measured_sigma if measured_sigma is not None else 0.25)
    mde_val = _mde_for(effective_sd)
    sd_diff = math.sqrt(2.0 * (effective_sd**2) / float(seeds_per_task) + float(task_sd) ** 2)
    min_wins = mcnemar_min_discordant_wins(alpha=alpha)

    out: dict[str, Any] = {
        "n_tasks": int(n_tasks),
        "seeds_per_task": int(seeds_per_task),
        "alpha": float(alpha),
        "power": float(power),
        "task_sd": float(task_sd),
        "run_sd": round(float(effective_sd), 4),
        "sd_per_task_diff": round(sd_diff, 4),
        "mde": round(mde_val, 4),
        "mde_pp": round(mde_val * 100.0, 2),
        "mcnemar_b0_min_wins": min_wins,
        "mcnemar_b0_min_delta": round(min_wins / float(n_tasks), 4),
        "mcnemar_b0_min_pp": round(100.0 * min_wins / float(n_tasks), 2),
        "reference_grid": {
            f"sd_{int(round(sd * 100)):02d}": round(_mde_for(sd), 4)
            for sd in (0.15, 0.25, 0.35)
        },
    }
    if base_repeat_scores is not None:
        out["measured_base_repeats"] = {
            "cells_with_repeats": repeat_cells,
            "dof": repeat_dof,
            "sigma_run": round(measured_sigma, 4) if measured_sigma is not None else None,
            "mde_at_measured_sigma": round(_mde_for(measured_sigma), 4) if measured_sigma is not None else None,
        }
    return out


def compute_split_mde_table(
    *,
    run_sds: tuple[float, ...] = (0.15, 0.25, 0.35),
    seeds_per_task: int = 1,
    alpha: float = 0.05,
    power: float = 0.80,
) -> dict[str, dict[str, Any]]:
    """Compare exact paired binary MDE across `core15` (n=15), `test30` (n=30), `fresh70` (n=70), and `powered100` (n=100)."""
    splits = (("core15", 15), ("test30", 30), ("fresh70", 70), ("powered100", 100))
    table: dict[str, dict[str, Any]] = {}
    for name, n in splits:
        by_sd: dict[str, float] = {}
        for sd in run_sds:
            est = estimate_paired_mde(n, run_sd=sd, seeds_per_task=seeds_per_task, alpha=alpha, power=power)
            by_sd[f"sd_{sd:.2f}"] = est["mde"]
        min_wins = mcnemar_min_discordant_wins(alpha=alpha)
        table[name] = {
            "n_tasks": n,
            "seeds_per_task": seeds_per_task,
            "mcnemar_b0_min_pp": round(100.0 * min_wins / float(n), 2),
            "mde_by_run_sd": by_sd,
        }
    # Add exact relative MDE reduction ratios (fresh70 and powered100 vs core15 and test30)
    for target_name in ("fresh70", "powered100"):
        for sd in run_sds:
            k = f"sd_{sd:.2f}"
            table[target_name].setdefault("reduction_vs_core15", {})[k] = round(
                1.0 - table[target_name]["mde_by_run_sd"][k] / table["core15"]["mde_by_run_sd"][k], 4
            )
            table[target_name].setdefault("reduction_vs_test30", {})[k] = round(
                1.0 - table[target_name]["mde_by_run_sd"][k] / table["test30"]["mde_by_run_sd"][k], 4
            )
    return table


# ---------------------------------------------------------------------------
# Deterministic Literal Serializer for Generated Assertions
# ---------------------------------------------------------------------------


def _py_lit(obj: Any) -> str:
    """Render any Python value into an executable pure-Python literal (NaN/Inf-safe)."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, (int, str)):
        return repr(obj)
    if isinstance(obj, float):
        if math.isnan(obj):
            return "float('nan')"
        if math.isinf(obj):
            return "float('inf')" if obj > 0 else "float('-inf')"
        return repr(obj)
    if isinstance(obj, list):
        return "[" + ", ".join(_py_lit(x) for x in obj) + "]"
    if isinstance(obj, tuple):
        if len(obj) == 1:
            return f"({_py_lit(obj[0])},)"
        return "(" + ", ".join(_py_lit(x) for x in obj) + ")"
    if isinstance(obj, dict):
        return "{" + ", ".join(f"{_py_lit(k)}: {_py_lit(v)}" for k, v in obj.items()) + "}"
    return repr(obj)


def _compile_ref(ref_code: str, fn_name: str):
    ns: dict[str, Any] = {}
    exec(compile(ref_code, f"<ref_{fn_name}>", "exec"), ns, ns)
    return ns[fn_name]


def _make_assert(fn_name: str, args: tuple[Any, ...], expected: Any) -> str:
    arg_str = ", ".join(_py_lit(a) for a in args)
    return f"assert {fn_name}({arg_str}) == {_py_lit(expected)}"


# ---------------------------------------------------------------------------
# Family 1 (10 tasks): Financial General-Ledger Reconciliation (`reconciliation`)
# ---------------------------------------------------------------------------


def _build_family1_ledger() -> list[BenchmarkTask]:
    configs = [
        # (idx, cutoff, fee_bps, fee_side, min_reserve, max_tx, check_control)
        (1,  "2026-03-15",  25, "credit",  0.0,  500.0, False),
        (2,  "2026-04-30",  50, "debit",  10.0,  800.0, False),
        (3,  "2026-05-20",  75, "both",   25.0, 1000.0, True),
        (4,  "2026-06-10",   0, "credit", 50.0,  600.0, True),
        (5,  "2026-07-01", 100, "credit", 15.0, 1200.0, True),
        (6,  "2026-08-15",  40, "debit",  20.0,  450.0, True),
        (7,  "2026-09-30", 125, "both",    5.0,  900.0, False),
        (8,  "2026-10-15",  60, "credit", 30.0,  750.0, True),
        (9,  "2026-11-20",  80, "debit",   0.0, 1500.0, True),
        (10, "2026-12-31", 150, "both",   40.0, 2000.0, True),
    ]
    tasks: list[BenchmarkTask] = []
    for idx, cutoff, fee_bps, fee_side, min_res, max_tx, chk_ctrl in configs:
        tid = f"p100_ledger_{idx:02d}"
        fn = f"reconcile_gl_batch_{idx:02d}"
        fee_rule = (
            f"Fee is `{fee_bps}` bps (`round(amount * {fee_bps} / 10000.0, 2)`) applied on `{fee_side}` entries "
            "(deducted from credited amount on credits; added to debited outflow on debits)."
            if fee_bps > 0
            else "Fee is `0.0` on all entries."
        )
        ctrl_rule = (
            "If `control_balance` is present and not `None`, check that it is a finite numeric value (NOT `bool`) "
            "and `abs(proposed_balance - float(control_balance)) <= 0.01`; otherwise atomically reject with `\"control_mismatch\"`."
            if chk_ctrl
            else "Ignore `control_balance` if present."
        )
        spec = (
            f"Write a pure-Python function `{fn}(entries: list[dict]) -> dict`.\n\n"
            "Each entry dict has keys: `tx_id` (str), `account` (str), `side` (`\"credit\"` or `\"debit\"`), "
            "`amount` (int or float, NOT bool), `date` (ISO `\"YYYY-MM-DD\"`), and optional `control_balance`.\n\n"
            "Rules (process strictly in input order; NEVER mutate input lists or dicts):\n"
            f"1. Cutoff date `{cutoff}`: entries with `date > \"{cutoff}\"` are ignored and counted in `post_cutoff_count` "
            "(they do NOT reserve `tx_id` for duplicate detection).\n"
            "2. Structural checks on remaining entries (collect ALL applicable reasons sorted alphabetically):\n"
            "   - `\"duplicate_tx\"` if `tx_id` was already seen among non-post-cutoff entries (even if the earlier entry was rejected). Record `tx_id` as seen.\n"
            "   - `\"invalid_side\"` if `side not in (\"credit\", \"debit\")`.\n"
            "   - `\"invalid_amount\"` if `amount` is a `bool`, not `(int, float)`, non-finite (`NaN`/`inf`), or `amount <= 0`.\n"
            f"   - `\"exceeds_limit\"` if amount is valid and `amount > {max_tx}`.\n"
            "   If any structural reason occurs, append `{\"tx_id\": tx_id, \"reasons\": sorted_reasons}` to `rejected` and do NOT modify balances or fees.\n"
            f"3. Fee & proposed balance calculation:\n   - {fee_rule}\n"
            "   - On `credit`: `proposed = round(cur_bal + float(amount) - fee, 2)`.\n"
            "   - On `debit`:  `proposed = round(cur_bal - float(amount) - fee, 2)`.\n"
            f"4. Atomic posting guards (collect applicable reasons; if any triggers, do NOT update account balance or `total_fees`):\n"
            f"   - On `debit`, if `proposed < {min_res}`: reject with `\"below_reserve\"`.\n"
            f"   - {ctrl_rule}\n"
            "5. If accepted, set `balances[account] = proposed` and `total_fees = round(total_fees + fee, 2)`.\n"
            "6. Return `{\"balances\": dict[str, float], \"total_fees\": float, \"post_cutoff_count\": int, \"rejected\": list[dict]}` "
            "where `balances` has alphabetically sorted keys (only accounts with >= 1 accepted entry) rounded to 2 decimals, "
            "and `rejected` preserves input order."
        )
        ref = f'''import math

def {fn}(entries: list[dict]) -> dict:
    cutoff = {cutoff!r}
    fee_bps = {fee_bps}
    fee_side = {fee_side!r}
    min_reserve = {min_res!r}
    max_tx = {max_tx!r}
    check_control = {chk_ctrl!r}

    seen_tx: set[str] = set()
    balances: dict[str, float] = {{}}
    total_fees = 0.0
    post_cutoff = 0
    rejected: list[dict] = []

    for rec in entries:
        dt = str(rec.get("date", ""))
        if dt > cutoff:
            post_cutoff += 1
            continue
        tx_id = str(rec.get("tx_id", ""))
        acct = str(rec.get("account", ""))
        side = rec.get("side")
        amt = rec.get("amount")

        reasons: list[str] = []
        if tx_id in seen_tx:
            reasons.append("duplicate_tx")
        seen_tx.add(tx_id)
        if side not in ("credit", "debit"):
            reasons.append("invalid_side")
        amt_ok = (
            not isinstance(amt, bool)
            and isinstance(amt, (int, float))
            and math.isfinite(amt)
            and amt > 0
        )
        if not amt_ok:
            reasons.append("invalid_amount")
        elif float(amt) > max_tx:
            reasons.append("exceeds_limit")

        if reasons:
            rejected.append({{"tx_id": tx_id, "reasons": sorted(reasons)}})
            continue

        famt = float(amt)
        apply_fee = fee_bps > 0 and (fee_side == "both" or fee_side == side)
        fee = round(famt * fee_bps / 10000.0, 2) if apply_fee else 0.0
        cur = balances.get(acct, 0.0)
        if side == "credit":
            proposed = round(cur + famt - fee, 2)
        else:
            proposed = round(cur - famt - fee, 2)

        post_reasons: list[str] = []
        if side == "debit" and proposed < min_reserve:
            post_reasons.append("below_reserve")
        if check_control and rec.get("control_balance") is not None:
            cb = rec.get("control_balance")
            cb_ok = (
                not isinstance(cb, bool)
                and isinstance(cb, (int, float))
                and math.isfinite(cb)
                and abs(proposed - float(cb)) <= 0.01
            )
            if not cb_ok:
                post_reasons.append("control_mismatch")

        if post_reasons:
            rejected.append({{"tx_id": tx_id, "reasons": sorted(post_reasons)}})
            continue

        balances[acct] = proposed
        total_fees = round(total_fees + fee, 2)

    return {{
        "balances": {{k: round(v, 2) for k, v in sorted(balances.items())}},
        "total_fees": round(total_fees, 2),
        "post_cutoff_count": post_cutoff,
        "rejected": rejected,
    }}
'''
        ref_fn = _compile_ref(ref, fn)
        after_dt = f"{int(cutoff[:4]) + 1}-01-01"
        ok_credit = round(min(200.0, max_tx * 0.4), 2)
        fee_c = round(ok_credit * fee_bps / 10000.0, 2) if (fee_bps > 0 and fee_side in ("credit", "both")) else 0.0
        bal_after_c = round(ok_credit - fee_c, 2)
        ok_debit = round(max(10.0, (bal_after_c - min_res) * 0.4), 2)

        cases = [
            # 2 public examples
            [
                {"tx_id": "T1", "account": "A", "side": "credit", "amount": ok_credit, "date": cutoff},
                {"tx_id": "T2", "account": "A", "side": "debit", "amount": ok_debit, "date": cutoff},
            ],
            [
                {"tx_id": "T1", "account": "A", "side": "credit", "amount": True, "date": cutoff},
                {"tx_id": "T2", "account": "B", "side": "credit", "amount": 100.0, "date": after_dt},
            ],
            # 7 hidden tests
            # 1: post-cutoff tx does NOT reserve duplicate id for earlier/later valid tx
            [
                {"tx_id": "X1", "account": "A", "side": "credit", "amount": 50.0, "date": after_dt},
                {"tx_id": "X1", "account": "A", "side": "credit", "amount": 80.0, "date": cutoff},
                {"tx_id": "X1", "account": "A", "side": "credit", "amount": 20.0, "date": cutoff},
            ],
            # 2: bool, NaN, inf, zero, negative, bad side, exceeds_limit combined
            [
                {"tx_id": "B1", "account": "A", "side": "credit", "amount": False, "date": cutoff},
                {"tx_id": "B2", "account": "A", "side": "credit", "amount": float("nan"), "date": cutoff},
                {"tx_id": "B3", "account": "A", "side": "transfer", "amount": float("inf"), "date": cutoff},
                {"tx_id": "B4", "account": "A", "side": "credit", "amount": max_tx + 0.01, "date": cutoff},
                {"tx_id": "B5", "account": "A", "side": "credit", "amount": max_tx, "date": cutoff},
            ],
            # 3: atomic below_reserve rejection leaves balance and fees untouched
            [
                {"tx_id": "R1", "account": "A", "side": "credit", "amount": 120.0, "date": cutoff},
                {"tx_id": "R2", "account": "A", "side": "debit", "amount": 115.0, "date": cutoff},
                {"tx_id": "R3", "account": "A", "side": "debit", "amount": 20.0, "date": cutoff},
            ],
            # 4: control_balance exact match (within 0.01) vs mismatch vs bool control_balance
            [
                {"tx_id": "C1", "account": "A", "side": "credit", "amount": ok_credit, "date": cutoff, "control_balance": bal_after_c + 0.005},
                {"tx_id": "C2", "account": "A", "side": "credit", "amount": 50.0, "date": cutoff, "control_balance": 9999.0},
                {"tx_id": "C3", "account": "B", "side": "credit", "amount": 60.0, "date": cutoff, "control_balance": True},
            ],
            # 5: duplicate after rejected entry still triggers duplicate_tx + multi-account alphabetical sort
            [
                {"tx_id": "D1", "account": "Z", "side": "credit", "amount": -10.0, "date": cutoff},
                {"tx_id": "D1", "account": "Z", "side": "credit", "amount": 100.0, "date": cutoff},
                {"tx_id": "D2", "account": "M", "side": "credit", "amount": 150.0, "date": cutoff},
                {"tx_id": "D3", "account": "A", "side": "credit", "amount": 90.0, "date": cutoff},
            ],
            # 6: simultaneous below_reserve + control_mismatch sorted reasons
            [
                {"tx_id": "S1", "account": "A", "side": "credit", "amount": 100.0, "date": cutoff},
                {"tx_id": "S2", "account": "A", "side": "debit", "amount": 99.0, "date": cutoff, "control_balance": 500.0},
            ],
            # 7: empty input
            [],
        ]
        pub = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[:2])
        hid = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[2:])
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                category="reconciliation",
                function_name=fn,
                public_spec=spec,
                public_examples=pub,
                hidden_tests=hid,
                reference_solution=ref,
                forbid_eval=False,
            )
        )
    return tasks


# ---------------------------------------------------------------------------
# Family 2 (10 tasks): Interval & Resource Scheduling (`algorithmic`)
# ---------------------------------------------------------------------------


def _build_family2_sched() -> list[BenchmarkTask]:
    configs = [
        # (idx, capacity, cooldown, blackout, max_dur, sort_mode)
        (1,  2, 0, None,       24.0, "priority_desc"),
        (2,  3, 2, (10.0, 14.0), 30.0, "earliest_finish"),
        (3,  2, 1, (20.0, 25.0), 16.0, "priority_desc"),
        (4,  4, 0, (0.0, 5.0),   40.0, "earliest_finish"),
        (5,  3, 3, None,       20.0, "priority_desc"),
        (6,  5, 1, (12.0, 15.0), 50.0, "earliest_finish"),
        (7,  2, 2, (30.0, 36.0), 18.0, "priority_desc"),
        (8,  4, 4, (8.0, 12.0),  32.0, "earliest_finish"),
        (9,  3, 0, (15.0, 18.0), 25.0, "priority_desc"),
        (10, 6, 2, (40.0, 50.0), 60.0, "earliest_finish"),
    ]
    tasks: list[BenchmarkTask] = []
    for idx, cap, cool, blk, max_dur, smode in configs:
        tid = f"p100_sched_{idx:02d}"
        fn = f"schedule_resource_slots_{idx:02d}"
        blk_desc = (
            f"Blackout window `[{blk[0]}, {blk[1]})`: any valid interval whose raw `[start, end)` overlaps it "
            f"(`start < {blk[1]} and {blk[0]} < end`) is rejected with `\"blackout_conflict\"`."
            if blk is not None
            else "No blackout window."
        )
        sort_desc = (
            "`(-priority, start, end, req_id)` (highest priority first)"
            if smode == "priority_desc"
            else "`(end, -priority, start, req_id)` (earliest finish first)"
        )
        spec = (
            f"Write a pure-Python function `{fn}(requests: list[dict]) -> dict`.\n\n"
            "Each request dict has keys: `req_id` (str), `start` (int/float, NOT bool), `end` (int/float, NOT bool), "
            "`priority` (int, NOT bool), `slots` (int, NOT bool).\n\n"
            f"Capacity = `{cap}` slots; post-booking cooldown = `{cool}` (an accepted booking occupies `slots` over half-open `[start, end + {cool})`).\n"
            "Rules (NEVER mutate input lists or dicts):\n"
            "1. Structural validation in input order (collect ALL applicable reasons sorted alphabetically):\n"
            "   - `\"duplicate_id\"` if `req_id` was already seen in an earlier request (even if rejected).\n"
            "   - `\"invalid_interval\"` if `start` or `end` is `bool`/non-numeric/non-finite or `end <= start`.\n"
            f"   - `\"exceeds_max_duration\"` if interval is valid and `(end - start) > {max_dur}`.\n"
            f"   - `\"invalid_slots\"` if `slots` is `bool` or not `int` or `slots <= 0` or `slots > {cap}`.\n"
            "   - `\"invalid_priority\"` if `priority` is `bool` or not `int`.\n"
            f"   - {blk_desc}\n"
            "   Any request with >= 1 structural/blackout reason is rejected into `rejected` and excluded from greedy scheduling.\n"
            f"2. Sort remaining valid requests ascending by {sort_desc}.\n"
            f"3. Greedy allocation: for each sorted request, compute peak concurrent slots over `[start, end + {cool})` among already accepted "
            "requests plus `slots`. Using half-open `[a, b)` intervals (touching endpoints `b == a` do NOT overlap), if peak usage across every "
            f"point in `[start, end + {cool})` is `<= {cap}`, accept the request; otherwise reject it with `[\"capacity_exceeded\"]`.\n"
            "4. Return `{\"accepted\": sorted_req_ids, \"rejected\": list[dict], \"peak_slots_used\": int, \"total_slot_time\": float}` where:\n"
            "   - `rejected` entries are `{\"req_id\": id, \"reasons\": sorted_reasons}` sorted by `(req_id, reasons)`.\n"
            "   - `peak_slots_used` is the maximum concurrent slots used by accepted bookings over their effective `[start, end + cooldown)` intervals (0 if none).\n"
            "   - `total_slot_time` is `round(sum((end - start) * slots for accepted), 2)` (raw duration, excluding cooldown)."
        )
        ref = f'''import math

def {fn}(requests: list[dict]) -> dict:
    capacity = {cap}
    cooldown = {cool}
    blackout = {blk!r}
    max_dur = {max_dur!r}
    sort_mode = {smode!r}

    seen: set[str] = set()
    valid: list[dict] = []
    rejected: list[dict] = []

    for r in requests:
        rid = str(r.get("req_id", ""))
        start = r.get("start")
        end = r.get("end")
        prio = r.get("priority")
        slots = r.get("slots")

        reasons: list[str] = []
        if rid in seen:
            reasons.append("duplicate_id")
        seen.add(rid)

        s_ok = not isinstance(start, bool) and isinstance(start, (int, float)) and math.isfinite(start)
        e_ok = not isinstance(end, bool) and isinstance(end, (int, float)) and math.isfinite(end)
        iv_ok = s_ok and e_ok and float(end) > float(start)
        if not iv_ok:
            reasons.append("invalid_interval")
        else:
            if (float(end) - float(start)) > max_dur:
                reasons.append("exceeds_max_duration")
            if blackout is not None and float(start) < blackout[1] and blackout[0] < float(end):
                reasons.append("blackout_conflict")

        if isinstance(slots, bool) or not isinstance(slots, int) or slots <= 0 or slots > capacity:
            reasons.append("invalid_slots")
        if isinstance(prio, bool) or not isinstance(prio, int):
            reasons.append("invalid_priority")

        if reasons:
            rejected.append({{"req_id": rid, "reasons": sorted(reasons)}})
        else:
            valid.append({{
                "req_id": rid,
                "start": float(start),
                "end": float(end),
                "eff_end": float(end) + cooldown,
                "priority": int(prio),
                "slots": int(slots),
            }})

    if sort_mode == "priority_desc":
        valid.sort(key=lambda x: (-x["priority"], x["start"], x["end"], x["req_id"]))
    else:
        valid.sort(key=lambda x: (x["end"], -x["priority"], x["start"], x["req_id"]))

    accepted: list[dict] = []

    def _peak_with(cands: list[dict]) -> int:
        pts: list[tuple[float, int]] = []
        for item in cands:
            pts.append((item["start"], item["slots"]))
            pts.append((item["eff_end"], -item["slots"]))
        # Process endings (-slots) BEFORE starts (+slots) at identical timestamp for half-open [a, b)
        pts.sort(key=lambda p: (p[0], p[1]))
        cur = 0
        best = 0
        for _, delta in pts:
            cur += delta
            if cur > best:
                best = cur
        return best

    for item in valid:
        trial = accepted + [item]
        if _peak_with(trial) <= capacity:
            accepted.append(item)
        else:
            rejected.append({{"req_id": item["req_id"], "reasons": ["capacity_exceeded"]}})

    peak = _peak_with(accepted)
    total_st = round(sum((x["end"] - x["start"]) * x["slots"] for x in accepted), 2)
    rejected.sort(key=lambda x: (x["req_id"], x["reasons"]))
    return {{
        "accepted": sorted(x["req_id"] for x in accepted),
        "rejected": rejected,
        "peak_slots_used": peak,
        "total_slot_time": total_st,
    }}
'''
        ref_fn = _compile_ref(ref, fn)
        b0 = blk[0] if blk else 100.0
        b1 = blk[1] if blk else 104.0
        cases = [
            # 2 public examples
            [
                {"req_id": "R1", "start": 100, "end": 105, "priority": 5, "slots": 1},
                {"req_id": "R2", "start": 105, "end": 110, "priority": 3, "slots": cap},
            ],
            [
                {"req_id": "R1", "start": 100, "end": 100, "priority": 1, "slots": 1},
                {"req_id": "R2", "start": 100, "end": 105, "priority": True, "slots": 1},
            ],
            # 7 hidden tests
            # 1: exact half-open touching boundary + cooldown interaction
            [
                {"req_id": "A", "start": 60, "end": 65, "priority": 10, "slots": cap},
                {"req_id": "B", "start": 65, "end": 70, "priority": 5, "slots": 1},
                {"req_id": "C", "start": 65 + cool, "end": 70 + cool, "priority": 5, "slots": cap},
            ],
            # 2: tie-breaking and sort_mode competition for limited capacity
            [
                {"req_id": "J2", "start": 200, "end": 206, "priority": 5, "slots": cap},
                {"req_id": "J1", "start": 200, "end": 210, "priority": 9, "slots": cap},
                {"req_id": "J3", "start": 200, "end": 206, "priority": 5, "slots": 1},
            ],
            # 3: blackout overlap vs touching blackout boundary
            [
                {"req_id": "BK1", "start": b0 - 2, "end": b0, "priority": 5, "slots": 1},
                {"req_id": "BK2", "start": b0 - 1, "end": b0 + 1, "priority": 5, "slots": 1},
                {"req_id": "BK3", "start": b1, "end": b1 + 3, "priority": 5, "slots": 1},
            ],
            # 4: bool, NaN, inf, slots > capacity, max_duration, duplicate_id
            [
                {"req_id": "X1", "start": float("nan"), "end": 10, "priority": 1, "slots": True},
                {"req_id": "X1", "start": 100, "end": 100 + max_dur + 1, "priority": 2, "slots": cap + 1},
                {"req_id": "X2", "start": 100, "end": 100 + max_dur, "priority": 2, "slots": 1},
            ],
            # 5: partial slot packing across overlapping bookings
            [
                {"req_id": "P1", "start": 300, "end": 310, "priority": 10, "slots": 1},
                {"req_id": "P2", "start": 302, "end": 308, "priority": 8, "slots": 1},
                {"req_id": "P3", "start": 304, "end": 306, "priority": 6, "slots": max(1, cap - 1)},
                {"req_id": "P4", "start": 304, "end": 306, "priority": 4, "slots": 1},
            ],
            # 6: negative timestamps & fractional intervals
            [
                {"req_id": "N1", "start": -10.5, "end": -5.0, "priority": 3, "slots": 1},
                {"req_id": "N2", "start": -8.0, "end": -2.5, "priority": 7, "slots": max(1, cap - 1)},
            ],
            # 7: empty input
            [],
        ]
        pub = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[:2])
        hid = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[2:])
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                category="algorithmic",
                function_name=fn,
                public_spec=spec,
                public_examples=pub,
                hidden_tests=hid,
                reference_solution=ref,
                forbid_eval=False,
            )
        )
    return tasks


# ---------------------------------------------------------------------------
# Family 3 (10 tasks): FIFO / LIFO Inventory & FX Accounting (`reconciliation`)
# ---------------------------------------------------------------------------


def _build_family3_invfx() -> list[BenchmarkTask]:
    configs = [
        # (idx, method, shelf_life, comm_bps)
        (1,  "FIFO", None,  0),
        (2,  "LIFO", None, 25),
        (3,  "FIFO", 30,   10),
        (4,  "LIFO", 45,   50),
        (5,  "FIFO", 15,   20),
        (6,  "LIFO", 20,    0),
        (7,  "FIFO", 60,   35),
        (8,  "LIFO", 10,   40),
        (9,  "FIFO", 25,   15),
        (10, "LIFO", 50,   30),
    ]
    tasks: list[BenchmarkTask] = []
    for idx, method, shelf, comm_bps in configs:
        tid = f"p100_invfx_{idx:02d}"
        fn = f"account_inventory_fx_{idx:02d}"
        shelf_rule = (
            f"Before checking available quantity on a valid `sell` at `day`, discard any existing lots for that `sku` with `day - lot_day > {shelf}` "
            "and add their discarded quantities to `expired_units_by_sku[sku]`."
            if shelf is not None
            else "Lots do not expire (`expired_units_by_sku` is always `{}`)."
        )
        comm_rule = (
            f"Sell commission is `round(proceeds * {comm_bps} / 10000.0, 2)` subtracted from realized PnL."
            if comm_bps > 0
            else "Sell commission is `0.0`."
        )
        spec = (
            f"Write a pure-Python function `{fn}(events: list[dict], fx_rates: dict[str, float]) -> dict`.\n\n"
            "Each event dict has keys: `event_id` (str), `sku` (str), `action` (`\"buy\"` or `\"sell\"`), `qty` (int, NOT bool), "
            "`unit_price` (int/float, NOT bool), `currency` (str), `day` (int, NOT bool).\n"
            "`fx_rates` maps currency code -> base-currency multiplier (`> 0`, finite, NOT bool).\n\n"
            f"Cost-basis method: **`{method}`**.\n"
            "Rules (process strictly in input order; NEVER mutate input lists or dicts):\n"
            "1. Structural validation (collect ALL applicable reasons sorted alphabetically):\n"
            "   - `\"duplicate_event\"` if `event_id` was already seen earlier (even if rejected). Record `event_id` as seen.\n"
            "   - `\"invalid_action\"` if `action not in (\"buy\", \"sell\")`.\n"
            "   - `\"invalid_qty\"` if `qty` is `bool` or not `int` or `qty <= 0`.\n"
            "   - `\"invalid_price\"` if `unit_price` is `bool`/non-numeric/non-finite or `unit_price < 0`.\n"
            "   - `\"invalid_day\"` if `day` is `bool` or not `int` or `day < 0`.\n"
            "   - `\"unknown_currency\"` if `currency not in fx_rates` or `fx_rates[currency]` is `bool`/non-numeric/non-finite or `<= 0`.\n"
            "   If any structural reason occurs, append `{\"event_id\": event_id, \"reasons\": sorted_reasons}` to `rejected` and skip.\n"
            "2. Convert `unit_base = float(unit_price) * float(fx_rates[currency])`.\n"
            "3. On `buy`: append lot `[qty, unit_base, day]` to `sku`'s lot queue.\n"
            f"4. On `sell`:\n   - {shelf_rule}\n"
            "   - Atomic short-sale guard: if total remaining quantity across non-expired lots for `sku` is `< qty`, "
            "reject with `{\"event_id\": event_id, \"reasons\": [\"insufficient_inventory\"]}` WITHOUT consuming any remaining lots!\n"
            f"   - Otherwise consume `qty` units using `{method}` order (oldest lot first for FIFO; newest lot first for LIFO), "
            "computing `cogs = sum(taken * lot_unit_base)`, `proceeds = qty * unit_base`, and `pnl = round(proceeds - cogs - commission, 2)`. "
            f"{comm_rule} Add `pnl` to `realized_pnl_by_sku[sku]`.\n"
            "5. Return dict with alphabetically sorted keys in every sub-dict:\n"
            "   - `\"realized_pnl_by_sku\"`: `{sku: round(total_pnl, 2)}` for SKUs with >= 1 accepted sell.\n"
            "   - `\"ending_qty_by_sku\"`: `{sku: total_remaining_qty}` for SKUs with remaining qty > 0.\n"
            "   - `\"ending_cost_by_sku\"`: `{sku: round(sum(q * u), 2)}` for SKUs with remaining qty > 0.\n"
            "   - `\"expired_units_by_sku\"`: `{sku: expired_qty}` for SKUs with expired qty > 0.\n"
            "   - `\"rejected\"`: list of rejected dicts in input order."
        )
        ref = f'''import math

def {fn}(events: list[dict], fx_rates: dict[str, float]) -> dict:
    method = {method!r}
    shelf_life = {shelf!r}
    comm_bps = {comm_bps}

    seen_ids: set[str] = set()
    lots: dict[str, list[list]] = {{}}
    realized: dict[str, float] = {{}}
    expired: dict[str, int] = {{}}
    rejected: list[dict] = []

    for ev in events:
        eid = str(ev.get("event_id", ""))
        sku = str(ev.get("sku", ""))
        action = ev.get("action")
        qty = ev.get("qty")
        price = ev.get("unit_price")
        ccy = str(ev.get("currency", ""))
        day = ev.get("day")

        reasons: list[str] = []
        if eid in seen_ids:
            reasons.append("duplicate_event")
        seen_ids.add(eid)
        if action not in ("buy", "sell"):
            reasons.append("invalid_action")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            reasons.append("invalid_qty")
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price < 0:
            reasons.append("invalid_price")
        if isinstance(day, bool) or not isinstance(day, int) or day < 0:
            reasons.append("invalid_day")
        rate = fx_rates.get(ccy)
        if ccy not in fx_rates or isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= 0:
            reasons.append("unknown_currency")

        if reasons:
            rejected.append({{"event_id": eid, "reasons": sorted(reasons)}})
            continue

        unit_base = float(price) * float(rate)
        sku_lots = lots.setdefault(sku, [])
        if action == "buy":
            sku_lots.append([int(qty), unit_base, int(day)])
        else:
            if shelf_life is not None:
                kept = []
                exp_cnt = 0
                for lot in sku_lots:
                    if int(day) - lot[2] > shelf_life:
                        exp_cnt += lot[0]
                    else:
                        kept.append(lot)
                sku_lots[:] = kept
                if exp_cnt > 0:
                    expired[sku] = expired.get(sku, 0) + exp_cnt

            avail = sum(lot[0] for lot in sku_lots)
            if avail < int(qty):
                rejected.append({{"event_id": eid, "reasons": ["insufficient_inventory"]}})
                continue

            need = int(qty)
            cogs = 0.0
            while need > 0:
                idx_lot = 0 if method == "FIFO" else (len(sku_lots) - 1)
                lot = sku_lots[idx_lot]
                take = min(need, lot[0])
                cogs += take * lot[1]
                lot[0] -= take
                need -= take
                if lot[0] == 0:
                    sku_lots.pop(idx_lot)

            proceeds = int(qty) * unit_base
            comm = round(proceeds * comm_bps / 10000.0, 2) if comm_bps > 0 else 0.0
            pnl = round(proceeds - cogs - comm, 2)
            realized[sku] = round(realized.get(sku, 0.0) + pnl, 2)

    ending_qty = {{k: sum(l[0] for l in v) for k, v in sorted(lots.items()) if sum(l[0] for l in v) > 0}}
    ending_cost = {{k: round(sum(l[0] * l[1] for l in v), 2) for k, v in sorted(lots.items()) if sum(l[0] for l in v) > 0}}
    return {{
        "realized_pnl_by_sku": {{k: round(v, 2) for k, v in sorted(realized.items())}},
        "ending_qty_by_sku": ending_qty,
        "ending_cost_by_sku": ending_cost,
        "expired_units_by_sku": {{k: v for k, v in sorted(expired.items()) if v > 0}},
        "rejected": rejected,
    }}
'''
        ref_fn = _compile_ref(ref, fn)
        fx = {"USD": 1.0, "EUR": 1.1, "GBP": 1.25}
        exp_day = (shelf + 5) if shelf is not None else 40
        boundary_day = shelf if shelf is not None else 20

        cases = [
            # 2 public examples
            (
                [
                    {"event_id": "E1", "sku": "W1", "action": "buy", "qty": 10, "unit_price": 10.0, "currency": "USD", "day": 1},
                    {"event_id": "E2", "sku": "W1", "action": "buy", "qty": 10, "unit_price": 20.0, "currency": "USD", "day": 2},
                    {"event_id": "E3", "sku": "W1", "action": "sell", "qty": 12, "unit_price": 25.0, "currency": "USD", "day": 3},
                ],
                fx,
            ),
            (
                [
                    {"event_id": "E1", "sku": "W1", "action": "buy", "qty": True, "unit_price": 10.0, "currency": "USD", "day": 1},
                    {"event_id": "E2", "sku": "W1", "action": "sell", "qty": 5, "unit_price": 15.0, "currency": "USD", "day": 2},
                ],
                fx,
            ),
            # 7 hidden tests
            # 1: multi-currency FX cost-basis + FIFO vs LIFO divergence
            (
                [
                    {"event_id": "A1", "sku": "S1", "action": "buy", "qty": 5, "unit_price": 10.0, "currency": "EUR", "day": 1},
                    {"event_id": "A2", "sku": "S1", "action": "buy", "qty": 5, "unit_price": 10.0, "currency": "GBP", "day": 2},
                    {"event_id": "A3", "sku": "S1", "action": "sell", "qty": 6, "unit_price": 15.0, "currency": "USD", "day": 3},
                ],
                fx,
            ),
            # 2: atomic short-sale rejection leaves existing lots intact for later smaller sell
            (
                [
                    {"event_id": "B1", "sku": "S1", "action": "buy", "qty": 4, "unit_price": 10.0, "currency": "USD", "day": 1},
                    {"event_id": "B2", "sku": "S1", "action": "sell", "qty": 6, "unit_price": 20.0, "currency": "USD", "day": 2},
                    {"event_id": "B3", "sku": "S1", "action": "sell", "qty": 4, "unit_price": 15.0, "currency": "USD", "day": 3},
                ],
                fx,
            ),
            # 3: shelf-life expiry boundary (exact == shelf_life survives; > shelf_life expires)
            (
                [
                    {"event_id": "C1", "sku": "P1", "action": "buy", "qty": 5, "unit_price": 10.0, "currency": "USD", "day": 0},
                    {"event_id": "C2", "sku": "P1", "action": "buy", "qty": 4, "unit_price": 12.0, "currency": "USD", "day": 5},
                    {"event_id": "C3", "sku": "P1", "action": "sell", "qty": 2, "unit_price": 20.0, "currency": "USD", "day": boundary_day},
                    {"event_id": "C4", "sku": "P1", "action": "sell", "qty": 4, "unit_price": 20.0, "currency": "USD", "day": exp_day},
                ],
                fx,
            ),
            # 4: bad fx rate (bool/NaN/zero), duplicate_event, bad action/price/day
            (
                [
                    {"event_id": "D1", "sku": "X", "action": "hold", "qty": -1, "unit_price": float("nan"), "currency": "BAD", "day": -2},
                    {"event_id": "D1", "sku": "X", "action": "buy", "qty": 2, "unit_price": 5.0, "currency": "USD", "day": 1},
                    {"event_id": "D2", "sku": "X", "action": "buy", "qty": 2, "unit_price": 5.0, "currency": "BOOLFX", "day": True},
                ],
                {"USD": 1.0, "BOOLFX": True, "BAD": 0.0},
            ),
            # 5: zero-price free lot (unit_price == 0.0 is valid!)
            (
                [
                    {"event_id": "Z1", "sku": "FREE", "action": "buy", "qty": 3, "unit_price": 0.0, "currency": "USD", "day": 1},
                    {"event_id": "Z2", "sku": "FREE", "action": "sell", "qty": 2, "unit_price": 10.0, "currency": "EUR", "day": 2},
                ],
                fx,
            ),
            # 6: multiple SKUs sorted cleanly + complete lot depletion omits SKU from ending dicts
            (
                [
                    {"event_id": "M1", "sku": "Z_SKU", "action": "buy", "qty": 3, "unit_price": 8.0, "currency": "USD", "day": 1},
                    {"event_id": "M2", "sku": "A_SKU", "action": "buy", "qty": 2, "unit_price": 5.0, "currency": "GBP", "day": 1},
                    {"event_id": "M3", "sku": "Z_SKU", "action": "sell", "qty": 3, "unit_price": 12.0, "currency": "USD", "day": 2},
                ],
                fx,
            ),
            # 7: empty events
            ([], fx),
        ]
        pub = tuple(_make_assert(fn, c, ref_fn(*c)) for c in cases[:2])
        hid = tuple(_make_assert(fn, c, ref_fn(*c)) for c in cases[2:])
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                category="reconciliation",
                function_name=fn,
                public_spec=spec,
                public_examples=pub,
                hidden_tests=hid,
                reference_solution=ref,
                forbid_eval=False,
            )
        )
    return tasks


# ---------------------------------------------------------------------------
# Family 4 (10 tasks): DAG / Dependency Critical-Path Planning (`algorithmic`)
# ---------------------------------------------------------------------------


def _build_family4_dag() -> list[BenchmarkTask]:
    configs = [
        # (idx, handoff_lag, deadline, risk_group, risk_scale)
        (1,  0.0, None,  None,       1.0),
        (2,  1.0, 15.0,  "security", 1.25),
        (3,  2.0, 20.0,  "db",       1.5),
        (4,  0.5, 12.0,  "ml",       1.2),
        (5,  3.0, 25.0,  None,       1.0),
        (6,  0.0, 10.0,  "infra",    1.5),
        (7,  1.5, 18.0,  "auth",     1.25),
        (8,  2.5, 30.0,  "gpu",      1.4),
        (9,  1.0, None,  "etl",      1.1),
        (10, 4.0, 40.0,  "core",     1.3),
    ]
    tasks: list[BenchmarkTask] = []
    for idx, lag, deadline, rgrp, rscale in configs:
        tid = f"p100_dag_{idx:02d}"
        fn = f"plan_critical_dag_{idx:02d}"
        risk_rule = (
            f"If a node's `group` equals `{rgrp!r}`, its effective duration is `round(float(duration) * {rscale}, 2)`; "
            "otherwise `round(float(duration), 2)`."
            if rgrp is not None
            else "Effective duration is `round(float(duration), 2)` for every node."
        )
        dl_rule = (
            f"Set `within_deadline = (makespan <= {deadline})`."
            if deadline is not None
            else "Set `within_deadline = None`."
        )
        spec = (
            f"Write a pure-Python function `{fn}(nodes: list[dict]) -> dict`.\n\n"
            "Each node dict has keys: `id` (str), `duration` (int/float > 0, NOT bool), `deps` (list[str]), optional `group` (str).\n\n"
            "Rules (NEVER mutate input lists or dicts):\n"
            "1. Empty `nodes` returns `{\"status\": \"ok\", \"topo_order\": [], \"makespan\": 0.0, \"schedule\": {}, "
            "\"critical_nodes\": [], \"critical_path\": [], \"within_deadline\": True if deadline set else None}`.\n"
            "2. Strict validation in this exact precedence order (return first failing error dict immediately):\n"
            "   a) Duplicate `id`: `{\"status\": \"error\", \"error\": \"duplicate_node\", \"offending\": sorted_unique_dup_ids}`.\n"
            "   b) Invalid `duration` (`bool`, non-numeric, non-finite, or `<= 0`): `{\"status\": \"error\", \"error\": \"invalid_duration\", \"offending\": sorted_node_ids}`.\n"
            "   c) Self-dependency (`id in deps`): `{\"status\": \"error\", \"error\": \"self_dependency\", \"offending\": sorted_node_ids}`.\n"
            "   d) Missing dependency (any `d` in `deps` not in node IDs): `{\"status\": \"error\", \"error\": \"missing_dependency\", \"offending\": sorted_unique_missing_dep_ids}`.\n"
            "   e) Cycle detected (Kahn's algorithm cannot place all nodes): `{\"status\": \"error\", \"error\": \"cycle_detected\", \"offending\": sorted_unplaced_node_ids}`.\n"
            f"3. {risk_rule}\n"
            "4. Deduplicate each node's `deps`. Run lexicographical Kahn's topological sort (always pop smallest available `id` using a min-heap).\n"
            f"5. Forward pass with handoff lag `{lag}`:\n"
            f"   - `ES[v] = 0.0` if `v` has no deps, else `max(EF[u] + {lag} for u in deps[v])`.\n"
            "   - `EF[v] = ES[v] + eff_dur[v]`. `makespan = max(EF.values())`.\n"
            "6. Backward pass:\n"
            f"   - `LF[u] = makespan` if `u` has no dependents, else `min(LS[v] - {lag} for v in dependents[u])`.\n"
            "   - `LS[u] = LF[u] - eff_dur[u]`. `slack[u] = LF[u] - EF[u]`.\n"
            "7. Critical nodes: all `id`s with `abs(slack[id]) <= 1e-6` sorted alphabetically.\n"
            "8. Critical path: the lexicographically smallest path `[v_0, ..., v_k]` of critical nodes such that `v_0` has `abs(ES[v_0]) <= 1e-6`, "
            f"`abs(EF[v_k] - makespan) <= 1e-6`, and every edge `(u, v)` is tight (`abs((EF[u] + {lag}) - ES[v]) <= 1e-6`).\n"
            f"9. {dl_rule}\n"
            "10. Return `{\"status\": \"ok\", \"topo_order\": list[str], \"makespan\": round(makespan, 2), "
            "\"schedule\": {id: {\"es\": round(es, 2), \"ef\": round(ef, 2), \"slack\": round(slack, 2)}}, "
            "\"critical_nodes\": list[str], \"critical_path\": list[str], \"within_deadline\": bool|None}` "
            "(with `schedule` keys sorted alphabetically)."
        )
        ref = f'''import heapq
import math
from collections import Counter

def {fn}(nodes: list[dict]) -> dict:
    lag = {lag!r}
    deadline = {deadline!r}
    risk_group = {rgrp!r}
    risk_scale = {rscale!r}

    if not nodes:
        return {{
            "status": "ok",
            "topo_order": [],
            "makespan": 0.0,
            "schedule": {{}},
            "critical_nodes": [],
            "critical_path": [],
            "within_deadline": (0.0 <= deadline) if deadline is not None else None,
        }}

    counts = Counter(str(n.get("id", "")) for n in nodes)
    dups = sorted(k for k, v in counts.items() if v > 1)
    if dups:
        return {{"status": "error", "error": "duplicate_node", "offending": dups}}

    bad_dur = []
    for n in nodes:
        d = n.get("duration")
        if isinstance(d, bool) or not isinstance(d, (int, float)) or not math.isfinite(d) or d <= 0:
            bad_dur.append(str(n.get("id", "")))
    if bad_dur:
        return {{"status": "error", "error": "invalid_duration", "offending": sorted(bad_dur)}}

    node_map = {{str(n["id"]): n for n in nodes}}
    self_deps = sorted(nid for nid, n in node_map.items() if nid in set(n.get("deps") or []))
    if self_deps:
        return {{"status": "error", "error": "self_dependency", "offending": self_deps}}

    missing = sorted({{str(d) for n in nodes for d in (n.get("deps") or []) if str(d) not in node_map}})
    if missing:
        return {{"status": "error", "error": "missing_dependency", "offending": missing}}

    deps_map: dict[str, set[str]] = {{nid: set(str(d) for d in (n.get("deps") or [])) for nid, n in node_map.items()}}
    children: dict[str, list[str]] = {{nid: [] for nid in node_map}}
    indeg: dict[str, int] = {{nid: len(ds) for nid, ds in deps_map.items()}}
    for nid, ds in deps_map.items():
        for u in ds:
            children[u].append(nid)

    heap = [nid for nid, deg in indeg.items() if deg == 0]
    heapq.heapify(heap)
    topo: list[str] = []
    while heap:
        u = heapq.heappop(heap)
        topo.append(u)
        for v in children[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                heapq.heappush(heap, v)

    if len(topo) != len(node_map):
        unplaced = sorted(set(node_map.keys()) - set(topo))
        return {{"status": "error", "error": "cycle_detected", "offending": unplaced}}

    eff_dur: dict[str, float] = {{}}
    for nid, n in node_map.items():
        base_d = float(n["duration"])
        if risk_group is not None and n.get("group") == risk_group:
            eff_dur[nid] = round(base_d * risk_scale, 2)
        else:
            eff_dur[nid] = round(base_d, 2)

    es: dict[str, float] = {{}}
    ef: dict[str, float] = {{}}
    for nid in topo:
        if not deps_map[nid]:
            es[nid] = 0.0
        else:
            es[nid] = max(ef[u] + lag for u in deps_map[nid])
        ef[nid] = es[nid] + eff_dur[nid]

    makespan = max(ef.values())
    lf: dict[str, float] = {{}}
    ls: dict[str, float] = {{}}
    for nid in reversed(topo):
        if not children[nid]:
            lf[nid] = makespan
        else:
            lf[nid] = min(ls[v] - lag for v in children[nid])
        ls[nid] = lf[nid] - eff_dur[nid]

    slack = {{nid: lf[nid] - ef[nid] for nid in node_map}}
    crit_set = {{nid for nid, sl in slack.items() if abs(sl) <= 1e-6}}
    crit_nodes = sorted(crit_set)

    # Lexicographically smallest full critical path
    tight_children: dict[str, list[str]] = {{
        u: sorted(v for v in children[u] if v in crit_set and abs((ef[u] + lag) - es[v]) <= 1e-6)
        for u in crit_set
    }}
    memo: dict[str, list[str] | None] = {{}}

    def _best_path(u: str) -> list[str] | None:
        if u in memo:
            return memo[u]
        if abs(ef[u] - makespan) <= 1e-6 and not tight_children[u]:
            memo[u] = [u]
            return memo[u]
        best: list[str] | None = None
        if abs(ef[u] - makespan) <= 1e-6:
            best = [u]
        for v in tight_children[u]:
            sub = _best_path(v)
            if sub is not None:
                cand = [u] + sub
                if best is None or cand < best:
                    best = cand
        memo[u] = best
        return best

    starts = sorted(u for u in crit_set if abs(es[u]) <= 1e-6)
    best_full: list[str] = []
    for s in starts:
        p = _best_path(s)
        if p is not None and (not best_full or p < best_full):
            best_full = p

    schedule = {{
        nid: {{
            "es": round(es[nid], 2),
            "ef": round(ef[nid], 2),
            "slack": round(0.0 if abs(slack[nid]) <= 1e-9 else slack[nid], 2),
        }}
        for nid in sorted(node_map.keys())
    }}
    return {{
        "status": "ok",
        "topo_order": topo,
        "makespan": round(makespan, 2),
        "schedule": schedule,
        "critical_nodes": crit_nodes,
        "critical_path": best_full,
        "within_deadline": (round(makespan, 2) <= deadline) if deadline is not None else None,
    }}
'''
        ref_fn = _compile_ref(ref, fn)
        rg = rgrp or "ops"
        cases = [
            # 2 public examples
            [
                {"id": "A", "duration": 3, "deps": []},
                {"id": "B", "duration": 4, "deps": ["A"]},
                {"id": "C", "duration": 2, "deps": ["A"]},
            ],
            [
                {"id": "A", "duration": 2, "deps": ["B"]},
                {"id": "B", "duration": 2, "deps": ["A"]},
            ],
            # 7 hidden tests
            # 1: diamond DAG with equal parallel paths -> lexicographical critical_path tie-break
            [
                {"id": "S", "duration": 2, "deps": []},
                {"id": "M2", "duration": 5, "deps": ["S"]},
                {"id": "M1", "duration": 5, "deps": ["S"]},
                {"id": "T", "duration": 3, "deps": ["M1", "M2"]},
            ],
            # 2: risk_group scaling flips which branch is critical!
            [
                {"id": "A", "duration": 4, "deps": [], "group": rg},
                {"id": "B", "duration": 4.2, "deps": [], "group": "other"},
                {"id": "C", "duration": 3, "deps": ["A", "B"]},
            ],
            # 3: duplicate_node takes precedence over invalid_duration / cycle
            [
                {"id": "X", "duration": -5, "deps": ["X"]},
                {"id": "X", "duration": True, "deps": ["MISSING"]},
            ],
            # 4: bool / NaN / zero duration rejected cleanly
            [
                {"id": "N1", "duration": True, "deps": []},
                {"id": "N2", "duration": float("nan"), "deps": []},
                {"id": "N3", "duration": 0, "deps": []},
            ],
            # 5: self_dependency vs missing_dependency precedence
            [
                {"id": "P", "duration": 2, "deps": ["P", "NOPE"]},
                {"id": "Q", "duration": 3, "deps": ["P"]},
            ],
            # 6: missing_dependency + duplicate deps inside valid DAG
            [
                {"id": "K", "duration": 2, "deps": ["GHOST1", "GHOST2"]},
            ],
            # 7: empty input
            [],
        ]
        pub = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[:2])
        hid = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[2:])
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                category="algorithmic",
                function_name=fn,
                public_spec=spec,
                public_examples=pub,
                hidden_tests=hid,
                reference_solution=ref,
                forbid_eval=False,
            )
        )
    return tasks


# ---------------------------------------------------------------------------
# Family 5 (10 tasks): Sliding-Window Rate-Limiting & Quotas (`algorithmic`)
# ---------------------------------------------------------------------------


def _build_family5_quota() -> list[BenchmarkTask]:
    configs = [
        # (idx, window_s, inclusive, tenant_limit, global_limit, max_single, enforce_tiers)
        (1,  10.0, True,  10.0, None,  8.0, False),
        (2,  30.0, False, 15.0, 25.0, 10.0, True),
        (3,  60.0, True,  20.0, 30.0, 15.0, True),
        (4,  15.0, False, 12.0, None,  6.0, True),
        (5,  20.0, True,  10.0, 18.0, 10.0, False),
        (6,  45.0, False, 25.0, 40.0, 20.0, True),
        (7,   5.0, True,   8.0, 12.0,  5.0, True),
        (8, 120.0, False, 30.0, 50.0, 25.0, False),
        (9,  25.0, True,  16.0, 22.0, 12.0, True),
        (10, 50.0, False, 20.0, 35.0, 15.0, True),
    ]
    tier_mults = {"free": 1.0, "pro": 2.0, "enterprise": 3.0}
    tasks: list[BenchmarkTask] = []
    for idx, win, incl, tlim, glim, max_c, enf_tier in configs:
        tid = f"p100_quota_{idx:02d}"
        fn = f"enforce_window_quota_{idx:02d}"
        bnd_str = (
            f"inclusive (`ts - prev_ts <= {win}` remains active; `ts - prev_ts > {win}` expires)"
            if incl
            else f"exclusive (`ts - prev_ts < {win}` remains active; `ts - prev_ts >= {win}` expires)"
        )
        tier_str = (
            "Tier multipliers: `free: 1.0, pro: 2.0, enterprise: 3.0` (default `\"free\"` if `tier` omitted; "
            "any other `tier` value is rejected with `\"invalid_tier\"`). Effective tenant limit = `tenant_limit * multiplier`."
            if enf_tier
            else f"Ignore `tier`; every tenant has limit `{tlim}`."
        )
        glim_str = (
            f"Global cross-tenant sliding-window cap is `{glim}` (`\"global_quota_exceeded\"` if exceeded)."
            if glim is not None
            else "No global cross-tenant cap."
        )
        spec = (
            f"Write a pure-Python function `{fn}(events: list[dict]) -> dict`.\n\n"
            "Each event dict has keys: `req_id` (str), `tenant` (str), `ts` (int/float >= 0, NOT bool), "
            "`cost` (int/float > 0, NOT bool), and optional `tier` (str).\n\n"
            f"Sliding window = `{win}`s ({bnd_str}). Base tenant limit = `{tlim}`. Max single request cost = `{max_c}`.\n"
            f"{tier_str}\n{glim_str}\n\n"
            "Rules (process strictly in input order; NEVER mutate input lists or dicts):\n"
            "1. Structural validation (collect ALL applicable reasons sorted alphabetically):\n"
            "   - `\"duplicate_req\"` if `req_id` was already seen earlier (even if denied). Record `req_id` as seen.\n"
            "   - `\"invalid_ts\"` if `ts` is `bool`/non-numeric/non-finite or `ts < 0`.\n"
            "   - `\"invalid_cost\"` if `cost` is `bool`/non-numeric/non-finite or `cost <= 0`.\n"
            f"   - `\"cost_exceeds_max\"` if `cost` is valid and `cost > {max_c}`.\n"
            "   - `\"invalid_tier\"` if tier enforcement is enabled and `tier` is present and not in `(\"free\", \"pro\", \"enterprise\")`.\n"
            "   If any structural reason occurs, append `{\"req_id\": req_id, \"reasons\": sorted_reasons}` to `denied` and skip.\n"
            "2. Chronological guard: if `ts < last_accepted_ts` (strictly earlier than the latest ALLOWED event timestamp), "
            "deny atomically with `[\"out_of_order_ts\"]`.\n"
            "3. Atomic quota check: purge expired entries from the tenant's active window and the global active window using the boundary rule above. "
            "Check tenant cap (`tenant_used + cost <= effective_tenant_limit + 1e-9`) and global cap if enabled (`global_used + cost <= global_limit + 1e-9`). "
            "If either fails, deny atomically with sorted applicable reasons (`\"global_quota_exceeded\"`, `\"tenant_quota_exceeded\"`) "
            "WITHOUT recording the request in any window or updating `last_accepted_ts`!\n"
            "4. Otherwise allow: append `req_id` to `allowed`, record `(ts, cost)` in tenant & global windows, update `last_accepted_ts = ts`, "
            "and add `cost` to `cost_by_tenant[tenant]`.\n"
            "5. Return `{\"allowed\": list[str], \"denied\": list[dict], \"cost_by_tenant\": {t: round(v, 2)}, \"total_allowed_cost\": round(total, 2)}` "
            "where `cost_by_tenant` has alphabetically sorted keys (only tenants with >= 1 allowed request)."
        )
        ref = f'''import math

def {fn}(events: list[dict]) -> dict:
    window_s = {win!r}
    inclusive = {incl!r}
    base_limit = {tlim!r}
    global_limit = {glim!r}
    max_single = {max_c!r}
    enforce_tiers = {enf_tier!r}
    tier_mults = {tier_mults!r}

    seen_ids: set[str] = set()
    tenant_win: dict[str, list[tuple[float, float]]] = {{}}
    global_win: list[tuple[float, float]] = []
    last_ts: float | None = None

    allowed: list[str] = []
    denied: list[dict] = []
    cost_by_tenant: dict[str, float] = {{}}

    def _is_active(prev_ts: float, cur_ts: float) -> bool:
        delta = cur_ts - prev_ts
        return (delta <= window_s + 1e-12) if inclusive else (delta < window_s - 1e-12)

    for ev in events:
        rid = str(ev.get("req_id", ""))
        tenant = str(ev.get("tenant", ""))
        ts = ev.get("ts")
        cost = ev.get("cost")
        tier = ev.get("tier", "free")

        reasons: list[str] = []
        if rid in seen_ids:
            reasons.append("duplicate_req")
        seen_ids.add(rid)

        ts_ok = not isinstance(ts, bool) and isinstance(ts, (int, float)) and math.isfinite(ts) and ts >= 0
        if not ts_ok:
            reasons.append("invalid_ts")

        c_ok = not isinstance(cost, bool) and isinstance(cost, (int, float)) and math.isfinite(cost) and cost > 0
        if not c_ok:
            reasons.append("invalid_cost")
        elif float(cost) > max_single:
            reasons.append("cost_exceeds_max")

        if enforce_tiers and tier not in tier_mults:
            reasons.append("invalid_tier")

        if reasons:
            denied.append({{"req_id": rid, "reasons": sorted(reasons)}})
            continue

        fts = float(ts)
        fcost = float(cost)

        if last_ts is not None and fts < last_ts:
            denied.append({{"req_id": rid, "reasons": ["out_of_order_ts"]}})
            continue

        tw = [x for x in tenant_win.get(tenant, []) if _is_active(x[0], fts)]
        tenant_win[tenant] = tw
        global_win = [x for x in global_win if _is_active(x[0], fts)]

        t_used = sum(x[1] for x in tw)
        g_used = sum(x[1] for x in global_win)
        eff_limit = base_limit * (tier_mults[tier] if enforce_tiers else 1.0)

        q_reasons: list[str] = []
        if t_used + fcost > eff_limit + 1e-9:
            q_reasons.append("tenant_quota_exceeded")
        if global_limit is not None and g_used + fcost > global_limit + 1e-9:
            q_reasons.append("global_quota_exceeded")

        if q_reasons:
            denied.append({{"req_id": rid, "reasons": sorted(q_reasons)}})
            continue

        tw.append((fts, fcost))
        global_win.append((fts, fcost))
        last_ts = fts
        allowed.append(rid)
        cost_by_tenant[tenant] = cost_by_tenant.get(tenant, 0.0) + fcost

    total = round(sum(cost_by_tenant.values()), 2)
    return {{
        "allowed": allowed,
        "denied": denied,
        "cost_by_tenant": {{k: round(v, 2) for k, v in sorted(cost_by_tenant.items())}},
        "total_allowed_cost": total,
    }}
'''
        ref_fn = _compile_ref(ref, fn)
        c1 = min(max_c, round(tlim * 0.6, 2))
        c2 = min(max_c, round(tlim * 0.5, 2))
        cases = [
            # 2 public examples
            [
                {"req_id": "Q1", "tenant": "A", "ts": 0.0, "cost": c1},
                {"req_id": "Q2", "tenant": "A", "ts": 1.0, "cost": c2},
            ],
            [
                {"req_id": "Q1", "tenant": "A", "ts": True, "cost": 2.0},
                {"req_id": "Q2", "tenant": "A", "ts": 5.0, "cost": 2.0},
            ],
            # 7 hidden tests
            # 1: exact window expiration boundary (inclusive vs exclusive!)
            [
                {"req_id": "W1", "tenant": "A", "ts": 10.0, "cost": c1},
                {"req_id": "W2", "tenant": "A", "ts": 10.0 + win, "cost": c2},
                {"req_id": "W3", "tenant": "A", "ts": 10.0 + win + 0.5, "cost": c2},
            ],
            # 2: atomic denial does NOT consume quota or move last_accepted_ts
            [
                {"req_id": "A1", "tenant": "A", "ts": 10.0, "cost": c1},
                {"req_id": "A2", "tenant": "A", "ts": 12.0, "cost": max_c},
                {"req_id": "A3", "tenant": "A", "ts": 11.0, "cost": round(min(max_c, tlim - c1), 2)},
            ],
            # 3: out-of-order timestamp rejected without corrupting window
            [
                {"req_id": "O1", "tenant": "A", "ts": 20.0, "cost": 2.0},
                {"req_id": "O2", "tenant": "B", "ts": 19.9, "cost": 2.0},
                {"req_id": "O3", "tenant": "B", "ts": 20.0, "cost": 2.0},
            ],
            # 4: tier multiplier (pro / enterprise) + global cap interaction across tenants
            [
                {"req_id": "T1", "tenant": "P", "ts": 0.0, "cost": max_c, "tier": "pro"},
                {"req_id": "T2", "tenant": "P", "ts": 1.0, "cost": max_c, "tier": "pro"},
                {"req_id": "T3", "tenant": "E", "ts": 2.0, "cost": max_c, "tier": "enterprise"},
                {"req_id": "T4", "tenant": "F", "ts": 3.0, "cost": max_c, "tier": "free"},
            ],
            # 5: bool, NaN, inf, cost_exceeds_max, invalid_tier, duplicate_req combined
            [
                {"req_id": "E1", "tenant": "X", "ts": float("nan"), "cost": max_c + 1.0, "tier": "vip"},
                {"req_id": "E1", "tenant": "X", "ts": -1.0, "cost": False, "tier": "free"},
                {"req_id": "E2", "tenant": "X", "ts": float("inf"), "cost": 0.0},
            ],
            # 6: simultaneous tenant + global quota exceeded (sorted reasons)
            [
                {"req_id": "G1", "tenant": "A", "ts": 0.0, "cost": max_c},
                {"req_id": "G2", "tenant": "B", "ts": 0.1, "cost": max_c},
                {"req_id": "G3", "tenant": "A", "ts": 0.2, "cost": max_c},
                {"req_id": "G4", "tenant": "A", "ts": 0.3, "cost": max_c},
            ],
            # 7: empty events
            [],
        ]
        pub = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[:2])
        hid = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[2:])
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                category="algorithmic",
                function_name=fn,
                public_spec=spec,
                public_examples=pub,
                hidden_tests=hid,
                reference_solution=ref,
                forbid_eval=False,
            )
        )
    return tasks


# ---------------------------------------------------------------------------
# Family 6 (10 tasks): Weighted Statistical & Outlier Audits (`data_pipeline`)
# ---------------------------------------------------------------------------


def _build_family6_stats() -> list[BenchmarkTask]:
    configs = [
        # (idx, method, thresh, min_ess)
        (1,  "zscore", 2.0, 2.0),
        (2,  "iqr",    1.5, 2.0),
        (3,  "zscore", 1.5, 2.5),
        (4,  "iqr",    1.0, 1.5),
        (5,  "zscore", 2.5, 3.0),
        (6,  "iqr",    2.0, 2.5),
        (7,  "zscore", 1.8, 1.5),
        (8,  "iqr",    1.2, 3.0),
        (9,  "zscore", 2.2, 2.0),
        (10, "iqr",    1.5, 3.5),
    ]
    tasks: list[BenchmarkTask] = []
    for idx, method, thresh, min_ess in configs:
        tid = f"p100_stats_{idx:02d}"
        fn = f"audit_weighted_outliers_{idx:02d}"
        out_rule = (
            f"Outlier rule (`zscore`, threshold `{thresh}`): compute population weighted std "
            "`wstd = sqrt(sum(w * (v - wmean)^2) / total_w)`. If `wstd > 1e-12`, flag rows with "
            f"`abs(value - wmean) > {thresh} * wstd`."
            if method == "zscore"
            else (
                f"Outlier rule (`iqr`, multiplier `{thresh}`): compute weighted `Q1 = wq(0.25)` and `Q3 = wq(0.75)` "
                "using the step-CDF weighted quantile rule below; `iqr = Q3 - Q1`. If `iqr > 1e-12`, flag rows with "
                f"`value < Q1 - {thresh} * iqr` or `value > Q3 + {thresh} * iqr`."
            )
        )
        spec = (
            f"Write a pure-Python function `{fn}(rows: list[dict]) -> dict`.\n\n"
            "Each row dict has keys: `id` (str), `group` (str), `value` (int/float, NOT bool), `weight` (int/float > 0, NOT bool).\n\n"
            "Rules (NEVER mutate input lists or dicts):\n"
            "1. Validation in input order (collect ALL applicable reasons sorted alphabetically; invalid rows are excluded from all group stats):\n"
            "   - `\"duplicate_id\"` if `id` was already seen earlier (even if invalid). Record `id` as seen.\n"
            "   - `\"invalid_value\"` if `value` is `bool`, not `(int, float)`, or non-finite (`NaN`/`inf`).\n"
            "   - `\"invalid_weight\"` if `weight` is `bool`, not `(int, float)`, non-finite, or `weight <= 0`.\n"
            "2. Group valid rows by `group`. For each group (alphabetically sorted keys):\n"
            "   - `total_weight = sum(w)`, `ess = (total_weight ** 2) / sum(w ** 2)` (Kish effective sample size).\n"
            f"   - `low_ess = (ess < {min_ess})`.\n"
            "   - `weighted_mean = sum(w * v) / total_weight`.\n"
            "   - Step-CDF weighted quantile `wq(q)`: sort valid `(value, weight)` ascending by `value`, accumulate `cum_w`, "
            "and return the first `value` where `cum_w >= q * total_weight - 1e-12`. `weighted_median = wq(0.5)`.\n"
            f"   - {out_rule}\n"
            "   - `outlier_ids`: sorted list of flagged row `id`s in this group.\n"
            "   - `clean_weighted_mean`: weighted mean of non-outlier rows in this group rounded to 4 decimals (or `None` if all rows were flagged).\n"
            "3. Return `{\"groups\": {grp: {\"count\": int, \"total_weight\": round(4), \"ess\": round(4), \"low_ess\": bool, "
            "\"weighted_mean\": round(4), \"weighted_median\": round(4), \"clean_weighted_mean\": round(4)|None, \"outlier_ids\": list[str]}}, "
            "\"invalid_rows\": [{\"id\": str, \"reasons\": sorted_reasons}]}` (`invalid_rows` in input order)."
        )
        ref = f'''import math

def {fn}(rows: list[dict]) -> dict:
    method = {method!r}
    thresh = {thresh!r}
    min_ess = {min_ess!r}

    seen: set[str] = set()
    invalid: list[dict] = []
    grouped: dict[str, list[tuple[str, float, float]]] = {{}}

    for r in rows:
        rid = str(r.get("id", ""))
        grp = str(r.get("group", ""))
        val = r.get("value")
        w = r.get("weight")

        reasons: list[str] = []
        if rid in seen:
            reasons.append("duplicate_id")
        seen.add(rid)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            reasons.append("invalid_value")
        if isinstance(w, bool) or not isinstance(w, (int, float)) or not math.isfinite(w) or w <= 0:
            reasons.append("invalid_weight")

        if reasons:
            invalid.append({{"id": rid, "reasons": sorted(reasons)}})
            continue
        grouped.setdefault(grp, []).append((rid, float(val), float(w)))

    def _wq(items: list[tuple[str, float, float]], q: float, tot_w: float) -> float:
        s_items = sorted(items, key=lambda x: x[1])
        target = q * tot_w - 1e-12
        cum = 0.0
        for _, v, wt in s_items:
            cum += wt
            if cum >= target:
                return v
        return s_items[-1][1]

    out_groups: dict[str, dict] = {{}}
    for grp in sorted(grouped.keys()):
        items = grouped[grp]
        tot_w = sum(x[2] for x in items)
        sum_w2 = sum(x[2] ** 2 for x in items)
        ess = (tot_w ** 2) / sum_w2
        wmean = sum(x[1] * x[2] for x in items) / tot_w
        wmed = _wq(items, 0.5, tot_w)

        outliers: set[str] = set()
        if method == "zscore":
            wvar = sum(x[2] * ((x[1] - wmean) ** 2) for x in items) / tot_w
            wstd = math.sqrt(max(0.0, wvar))
            if wstd > 1e-12:
                for rid, v, _ in items:
                    if abs(v - wmean) > thresh * wstd:
                        outliers.add(rid)
        else:
            q1 = _wq(items, 0.25, tot_w)
            q3 = _wq(items, 0.75, tot_w)
            iqr = q3 - q1
            if iqr > 1e-12:
                lo = q1 - thresh * iqr
                hi = q3 + thresh * iqr
                for rid, v, _ in items:
                    if v < lo or v > hi:
                        outliers.add(rid)

        clean = [x for x in items if x[0] not in outliers]
        if clean:
            cw = sum(x[2] for x in clean)
            cmean = round(sum(x[1] * x[2] for x in clean) / cw, 4)
        else:
            cmean = None

        out_groups[grp] = {{
            "count": len(items),
            "total_weight": round(tot_w, 4),
            "ess": round(ess, 4),
            "low_ess": ess < min_ess,
            "weighted_mean": round(wmean, 4),
            "weighted_median": round(wmed, 4),
            "clean_weighted_mean": cmean,
            "outlier_ids": sorted(outliers),
        }}

    return {{"groups": out_groups, "invalid_rows": invalid}}
'''
        ref_fn = _compile_ref(ref, fn)
        cases = [
            # 2 public examples
            [
                {"id": "1", "group": "A", "value": 10.0, "weight": 2.0},
                {"id": "2", "group": "A", "value": 12.0, "weight": 2.0},
                {"id": "3", "group": "A", "value": 11.0, "weight": 2.0},
                {"id": "4", "group": "A", "value": 100.0, "weight": 0.5},
            ],
            [
                {"id": "1", "group": "A", "value": True, "weight": 1.0},
                {"id": "2", "group": "A", "value": 5.0, "weight": 0.0},
            ],
            # 7 hidden tests
            # 1: heavy outlier with low weight vs normal cluster
            [
                {"id": "r1", "group": "G1", "value": 10.0, "weight": 3.0},
                {"id": "r2", "group": "G1", "value": 11.0, "weight": 3.0},
                {"id": "r3", "group": "G1", "value": 12.0, "weight": 3.0},
                {"id": "r4", "group": "G1", "value": 13.0, "weight": 3.0},
                {"id": "r5", "group": "G1", "value": 90.0, "weight": 0.2},
                {"id": "r6", "group": "G1", "value": -50.0, "weight": 0.2},
            ],
            # 2: highly skewed weights triggering low_ess even with many points
            [
                {"id": "s1", "group": "SKEW", "value": 5.0, "weight": 100.0},
                {"id": "s2", "group": "SKEW", "value": 10.0, "weight": 1.0},
                {"id": "s3", "group": "SKEW", "value": 15.0, "weight": 1.0},
                {"id": "s4", "group": "SKEW", "value": 20.0, "weight": 1.0},
            ],
            # 3: constant values (zero variance / zero IQR -> ZERO outliers!)
            [
                {"id": "c1", "group": "FLAT", "value": 42.0, "weight": 1.0},
                {"id": "c2", "group": "FLAT", "value": 42.0, "weight": 2.0},
                {"id": "c3", "group": "FLAT", "value": 42.0, "weight": 3.0},
            ],
            # 4: bool, NaN, inf, negative weight, duplicate_id combined
            [
                {"id": "x1", "group": "B", "value": float("nan"), "weight": True},
                {"id": "x1", "group": "B", "value": 10.0, "weight": 1.0},
                {"id": "x2", "group": "B", "value": float("inf"), "weight": -2.0},
                {"id": "x3", "group": "B", "value": 20.0, "weight": float("nan")},
                {"id": "x4", "group": "B", "value": 15.0, "weight": 2.0},
            ],
            # 5: multiple groups alphabetically sorted, negative values allowed
            [
                {"id": "z1", "group": "Z", "value": -10.0, "weight": 2.0},
                {"id": "z2", "group": "Z", "value": -20.0, "weight": 1.0},
                {"id": "a1", "group": "A", "value": 0.0, "weight": 1.0},
                {"id": "a2", "group": "A", "value": 4.0, "weight": 3.0},
            ],
            # 6: exact weighted quantile boundary (cum_w == 0.5 * total_w)
            [
                {"id": "q1", "group": "Q", "value": 1.0, "weight": 2.0},
                {"id": "q2", "group": "Q", "value": 5.0, "weight": 2.0},
                {"id": "q3", "group": "Q", "value": 9.0, "weight": 4.0},
            ],
            # 7: empty input
            [],
        ]
        pub = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[:2])
        hid = tuple(_make_assert(fn, (c,), ref_fn(c)) for c in cases[2:])
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                category="data_pipeline",
                function_name=fn,
                public_spec=spec,
                public_examples=pub,
                hidden_tests=hid,
                reference_solution=ref,
                forbid_eval=False,
            )
        )
    return tasks


# ---------------------------------------------------------------------------
# Family 7 (10 tasks): Safe Expression & Policy-Rule Parsing (`forbid_eval=True`)
# ---------------------------------------------------------------------------


def _build_family7_rules() -> list[BenchmarkTask]:
    tasks: list[BenchmarkTask] = []

    # Tasks 01..05: Safe Arithmetic & Builtin Function Batch Evaluator (forbid_eval=True)
    arith_configs = [
        # (idx, round_digits, clamp_out, allow_mod)
        (1, 2, None,          False),
        (2, 4, (-100.0, 100.0), True),
        (3, 2, (0.0, 500.0),  False),
        (4, 3, (-50.0, 50.0), True),
        (5, 2, (0.0, 1000.0), True),
    ]
    for idx, rdig, clamp_out, allow_mod in arith_configs:
        tid = f"p100_rules_{idx:02d}"
        fn = f"evaluate_rule_expr_{idx:02d}"
        mod_desc = "`+`, `-`, `*`, `/`, `%` (modulo)" if allow_mod else "`+`, `-`, `*`, `/`"
        clamp_desc = (
            f"Clamp each finite result into `[{clamp_out[0]}, {clamp_out[1]}]` before rounding to `{rdig}` decimals."
            if clamp_out is not None
            else f"Round each finite result to `{rdig}` decimals."
        )
        spec = (
            f"Write a pure-Python function `{fn}(rules: list[dict], context: dict) -> dict`.\n"
            "STRICT SECURITY CONSTRAINT: Do NOT call `eval()`, `exec()`, or `compile()`.\n\n"
            "Each rule dict has keys: `rule_id` (str), `expr` (str).\n"
            "`context` maps identifier names to numeric values.\n\n"
            f"Supported expression grammar:\n"
            f"  - Binary operators (standard precedence, left-associative): {mod_desc}\n"
            "  - Unary operators: `+`, `-`\n"
            "  - Parentheses: `(...)`\n"
            "  - Numeric literals (int or float, e.g. `12`, `3.5`) and identifiers `[A-Za-z_][A-Za-z0-9_]*`\n"
            "  - Safe functions: `abs(x)` (1 arg), `min(a, b, ...)` (>=2 args), `max(a, b, ...)` (>=2 args), `clamp(x, lo, hi)` (3 args; returns `min(max(x, lo), hi)`).\n\n"
            "Rules (process in input order; NEVER mutate inputs):\n"
            "1. Duplicate `rule_id` (already seen earlier): record `{\"rule_id\": rule_id, \"error\": \"duplicate_rule\"}` in `errors` and skip.\n"
            "2. Parse & evaluate `expr` safely:\n"
            "   - Malformed syntax, empty expr, unknown function, wrong arity, or forbidden operator -> `\"syntax_error\"`.\n"
            "   - Identifier missing from `context` -> `\"unknown_identifier\"`.\n"
            "   - Identifier value in `context` is `bool`, non-numeric, or non-finite (`NaN`/`inf`) -> `\"invalid_context_value\"`.\n"
            "   - Division or modulo by `0` -> `\"division_by_zero\"`.\n"
            f"3. {clamp_desc}\n"
            "4. Return `{\"results\": {rule_id: float}, \"errors\": [{\"rule_id\": str, \"error\": str}]}` "
            "where `results` has alphabetically sorted keys and `errors` preserves input order."
        )
        ref = f'''import math
import re

def {fn}(rules: list[dict], context: dict) -> dict:
    round_digits = {rdig}
    clamp_out = {clamp_out!r}
    allow_mod = {allow_mod!r}

    tok_re = re.compile(r"\\s*(?:(\\d+(?:\\.\\d+)?)|([A-Za-z_][A-Za-z0-9_]*)|([+\\-*/(),%])|(\\S))")

    class _EvalErr(Exception):
        def __init__(self, code: str) -> None:
            super().__init__(code)
            self.code = code

    def _tokenize(expr: str) -> list[tuple[str, str]]:
        if not isinstance(expr, str) or not expr.strip():
            raise _EvalErr("syntax_error")
        out: list[tuple[str, str]] = []
        pos = 0
        n = len(expr)
        while pos < n:
            m = tok_re.match(expr, pos)
            if not m:
                break
            pos = m.end()
            num, ident, op, bad = m.groups()
            if bad is not None:
                raise _EvalErr("syntax_error")
            if num is not None:
                out.append(("NUM", num))
            elif ident is not None:
                out.append(("ID", ident))
            elif op is not None:
                if op == "%" and not allow_mod:
                    raise _EvalErr("syntax_error")
                out.append(("OP", op))
        if not out:
            raise _EvalErr("syntax_error")
        return out

    def _eval_expr(expr: str) -> float:
        toks = _tokenize(expr)
        idx = [0]

        def peek() -> tuple[str, str] | None:
            return toks[idx[0]] if idx[0] < len(toks) else None

        def consume() -> tuple[str, str]:
            t = toks[idx[0]]
            idx[0] += 1
            return t

        def parse_add() -> float:
            val = parse_mul()
            while peek() is not None and peek()[0] == "OP" and peek()[1] in ("+", "-"):
                op = consume()[1]
                rhs = parse_mul()
                val = (val + rhs) if op == "+" else (val - rhs)
            return val

        def parse_mul() -> float:
            val = parse_unary()
            ops = ("*", "/", "%") if allow_mod else ("*", "/")
            while peek() is not None and peek()[0] == "OP" and peek()[1] in ops:
                op = consume()[1]
                rhs = parse_unary()
                if op == "*":
                    val = val * rhs
                elif op == "/":
                    if rhs == 0.0:
                        raise _EvalErr("division_by_zero")
                    val = val / rhs
                else:
                    if rhs == 0.0:
                        raise _EvalErr("division_by_zero")
                    val = val % rhs
            return val

        def parse_unary() -> float:
            t = peek()
            if t is not None and t[0] == "OP" and t[1] in ("+", "-"):
                op = consume()[1]
                v = parse_unary()
                return v if op == "+" else -v
            return parse_primary()

        def parse_primary() -> float:
            t = peek()
            if t is None:
                raise _EvalErr("syntax_error")
            kind, text = t
            if kind == "NUM":
                consume()
                return float(text)
            if kind == "OP" and text == "(":
                consume()
                v = parse_add()
                if peek() != ("OP", ")"):
                    raise _EvalErr("syntax_error")
                consume()
                return v
            if kind == "ID":
                consume()
                if peek() == ("OP", "("):
                    consume()
                    args: list[float] = []
                    if peek() != ("OP", ")"):
                        args.append(parse_add())
                        while peek() == ("OP", ","):
                            consume()
                            args.append(parse_add())
                    if peek() != ("OP", ")"):
                        raise _EvalErr("syntax_error")
                    consume()
                    if text == "abs":
                        if len(args) != 1:
                            raise _EvalErr("syntax_error")
                        return abs(args[0])
                    if text == "min":
                        if len(args) < 2:
                            raise _EvalErr("syntax_error")
                        return min(args)
                    if text == "max":
                        if len(args) < 2:
                            raise _EvalErr("syntax_error")
                        return max(args)
                    if text == "clamp":
                        if len(args) != 3:
                            raise _EvalErr("syntax_error")
                        return min(max(args[0], args[1]), args[2])
                    raise _EvalErr("syntax_error")
                if text not in context:
                    raise _EvalErr("unknown_identifier")
                cv = context[text]
                if isinstance(cv, bool) or not isinstance(cv, (int, float)) or not math.isfinite(cv):
                    raise _EvalErr("invalid_context_value")
                return float(cv)
            raise _EvalErr("syntax_error")

        res = parse_add()
        if peek() is not None:
            raise _EvalErr("syntax_error")
        if not math.isfinite(res):
            raise _EvalErr("division_by_zero")
        return res

    seen: set[str] = set()
    results: dict[str, float] = {{}}
    errors: list[dict] = []
    for r in rules:
        rid = str(r.get("rule_id", ""))
        if rid in seen:
            errors.append({{"rule_id": rid, "error": "duplicate_rule"}})
            continue
        seen.add(rid)
        try:
            val = _eval_expr(r.get("expr", ""))
            if clamp_out is not None:
                val = min(max(val, clamp_out[0]), clamp_out[1])
            results[rid] = round(val, round_digits)
        except _EvalErr as exc:
            errors.append({{"rule_id": rid, "error": exc.code}})

    return {{
        "results": {{k: results[k] for k in sorted(results.keys())}},
        "errors": errors,
    }}
'''
        ref_fn = _compile_ref(ref, fn)
        cases = [
            # 2 public examples
            (
                [{"rule_id": "R1", "expr": "clamp(x * 2 + 5, 0, 20)"}, {"rule_id": "R2", "expr": "abs(-y) / 2"}],
                {"x": 10, "y": 8},
            ),
            (
                [{"rule_id": "R1", "expr": "a / b"}, {"rule_id": "R2", "expr": "flag + 1"}],
                {"a": 10, "b": 0, "flag": True},
            ),
            # 7 hidden tests
            # 1: precedence, unary minus, nested functions, subtraction associativity
            (
                [
                    {"rule_id": "P1", "expr": "10 - 3 - 2"},
                    {"rule_id": "P2", "expr": "-(-x) + min(a, max(b, 5)) * 3"},
                    {"rule_id": "P3", "expr": "clamp(x * 100, -1000, 2000)"},
                ],
                {"x": 4, "a": 12, "b": 3},
            ),
            # 2: modulo operator (allowed vs syntax_error depending on variant) & zero modulo
            (
                [
                    {"rule_id": "M1", "expr": "17 % 5 + x"},
                    {"rule_id": "M2", "expr": "10 % z"},
                ],
                {"x": 1.5, "z": 0},
            ),
            # 3: bool, NaN, inf in context + unknown identifier
            (
                [
                    {"rule_id": "C1", "expr": "b + 1"},
                    {"rule_id": "C2", "expr": "n * 2"},
                    {"rule_id": "C3", "expr": "infv - 1"},
                    {"rule_id": "C4", "expr": "missing_var + 1"},
                ],
                {"b": False, "n": float("nan"), "infv": float("inf")},
            ),
            # 4: syntax errors: empty, unmatched parens, bad arity, unknown func, trailing tokens
            (
                [
                    {"rule_id": "S1", "expr": ""},
                    {"rule_id": "S2", "expr": "(1 + 2"},
                    {"rule_id": "S3", "expr": "clamp(1, 2)"},
                    {"rule_id": "S4", "expr": "eval(1)"},
                    {"rule_id": "S5", "expr": "1 2"},
                ],
                {},
            ),
            # 5: duplicate_rule even after error
            (
                [
                    {"rule_id": "D1", "expr": "1 / 0"},
                    {"rule_id": "D1", "expr": "1 + 1"},
                    {"rule_id": "D2", "expr": "max(1, 2, 3, 4)"},
                ],
                {},
            ),
            # 6: division by expression evaluating to zero + output clamping negative/positive
            (
                [
                    {"rule_id": "Z1", "expr": "10 / (a - b)"},
                    {"rule_id": "Z2", "expr": "-5000 + a"},
                    {"rule_id": "Z3", "expr": "5000 + a"},
                ],
                {"a": 5, "b": 5},
            ),
            # 7: empty rules
            ([], {"x": 1}),
        ]
        pub = tuple(_make_assert(fn, c, ref_fn(*c)) for c in cases[:2])
        hid = tuple(_make_assert(fn, c, ref_fn(*c)) for c in cases[2:])
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                category="data_pipeline",
                function_name=fn,
                public_spec=spec,
                public_examples=pub,
                hidden_tests=hid,
                reference_solution=ref,
                forbid_eval=True,
            )
        )

    # Tasks 06..10: Safe Boolean Policy-Rule Engine (forbid_eval=True)
    policy_configs = [
        # (idx, resolution_mode, default_action)
        (6,  "highest_priority", "allow"),
        (7,  "highest_priority", "deny"),
        (8,  "all_matching",     "review"),
        (9,  "highest_priority", "quarantine"),
        (10, "all_matching",     "pass"),
    ]
    for idx, res_mode, def_act in policy_configs:
        tid = f"p100_rules_{idx:02d}"
        fn = f"evaluate_rule_expr_{idx:02d}"
        res_desc = (
            f"If >= 1 rule evaluates to `True`, pick the winner minimizing `(-priority, rule_id)` and set `selected_action` to its `action` "
            f"(else `{def_act!r}`). `matched_rules` contains ALL matching rule IDs sorted by `(-priority, rule_id)`."
            if res_mode == "highest_priority"
            else (
                f"`matched_rules` contains ALL matching rule IDs sorted by `(-priority, rule_id)`. "
                f"`selected_action` is `\"+\".join(actions_in_matched_order)` if >= 1 rule matches, else `{def_act!r}`."
            )
        )
        spec = (
            f"Write a pure-Python function `{fn}(rules: list[dict], context: dict) -> dict`.\n"
            "STRICT SECURITY CONSTRAINT: Do NOT call `eval()`, `exec()`, or `compile()`.\n\n"
            "Each rule dict has keys: `rule_id` (str), `priority` (int, NOT bool), `action` (str), `expr` (str).\n"
            "`context` maps variable names to finite numeric values (NOT `bool`).\n\n"
            "Supported boolean/arithmetic grammar (lowest to highest precedence):\n"
            "  - `or` (left-associative, evaluates both sides or short-circuits only after syntax parse; wait: parse full AST first, then evaluate both sides so bad context/div-by-zero is always caught cleanly!)\n"
            "  - `and`\n"
            "  - unary `not`\n"
            "  - comparisons: `==`, `!=`, `<`, `<=`, `>`, `>=` (between two arithmetic sub-expressions)\n"
            "  - arithmetic: `+`, `-` then `*`, `/` then unary `+`, `-` then parentheses `(...)`, numbers, identifiers.\n\n"
            "Rules (process in input order; NEVER mutate inputs):\n"
            "1. Duplicate `rule_id` -> record `{\"rule_id\": rule_id, \"error\": \"duplicate_rule\"}` in `errors` and skip.\n"
            "2. Invalid `priority` (`bool` or not `int`) -> record `{\"rule_id\": rule_id, \"error\": \"invalid_priority\"}` in `errors` and skip.\n"
            "3. Parse & evaluate `expr` (must yield a boolean from comparison/logical expression; a bare number is `\"syntax_error\"`):\n"
            "   - Malformed syntax -> `\"syntax_error\"`.\n"
            "   - Missing variable -> `\"unknown_identifier\"`.\n"
            "   - Variable is `bool`, non-numeric, or non-finite (`NaN`/`inf`) -> `\"invalid_context_value\"`.\n"
            "   - Division by zero -> `\"division_by_zero\"`.\n"
            f"4. Resolution: {res_desc}\n"
            "5. Return `{\"matched_rules\": list[str], \"selected_action\": str, \"rule_results\": {rule_id: bool}, \"errors\": list[dict]}` "
            "where `rule_results` has alphabetically sorted keys (only successfully evaluated rules) and `errors` preserves input order."
        )
        ref = f'''import math
import re

def {fn}(rules: list[dict], context: dict) -> dict:
    res_mode = {res_mode!r}
    default_action = {def_act!r}

    tok_re = re.compile(
        r"\\s*(?:(\\d+(?:\\.\\d+)?)|(==|!=|<=|>=|<|>)|([A-Za-z_][A-Za-z0-9_]*)|([+\\-*/()])|(\\S))"
    )

    class _RuleErr(Exception):
        def __init__(self, code: str) -> None:
            super().__init__(code)
            self.code = code

    def _tokenize(expr: str) -> list[tuple[str, str]]:
        if not isinstance(expr, str) or not expr.strip():
            raise _RuleErr("syntax_error")
        out: list[tuple[str, str]] = []
        pos = 0
        n = len(expr)
        while pos < n:
            m = tok_re.match(expr, pos)
            if not m:
                break
            pos = m.end()
            num, cmpop, ident, op, bad = m.groups()
            if bad is not None:
                raise _RuleErr("syntax_error")
            if num is not None:
                out.append(("NUM", num))
            elif cmpop is not None:
                out.append(("CMP", cmpop))
            elif ident is not None:
                if ident in ("and", "or", "not"):
                    out.append(("KW", ident))
                else:
                    out.append(("ID", ident))
            elif op is not None:
                out.append(("OP", op))
        if not out:
            raise _RuleErr("syntax_error")
        return out

    def _eval_bool_expr(expr: str) -> bool:
        toks = _tokenize(expr)
        idx = [0]

        def peek() -> tuple[str, str] | None:
            return toks[idx[0]] if idx[0] < len(toks) else None

        def consume() -> tuple[str, str]:
            t = toks[idx[0]]
            idx[0] += 1
            return t

        def parse_or() -> bool:
            v = parse_and()
            while peek() == ("KW", "or"):
                consume()
                r = parse_and()
                v = v or r
            return v

        def parse_and() -> bool:
            v = parse_not()
            while peek() == ("KW", "and"):
                consume()
                r = parse_not()
                v = v and r
            return v

        def parse_not() -> bool:
            if peek() == ("KW", "not"):
                consume()
                return not parse_not()
            return parse_bool_atom()

        def parse_bool_atom() -> bool:
            # Handle parenthesized boolean expr OR parenthesized arithmetic inside comparison
            saved = idx[0]
            if peek() == ("OP", "("):
                consume()
                try:
                    bval = parse_or()
                    if peek() == ("OP", ")"):
                        consume()
                        # If followed by arithmetic or comparison op, backtrack and parse as comparison!
                        nxt = peek()
                        if nxt is None or nxt[0] == "KW" or nxt == ("OP", ")"):
                            return bval
                except _RuleErr as exc:
                    if exc.code != "syntax_error":
                        raise
                idx[0] = saved

            lhs = parse_add()
            t = peek()
            if t is None or t[0] != "CMP":
                raise _RuleErr("syntax_error")
            op = consume()[1]
            rhs = parse_add()
            if op == "==":
                return lhs == rhs
            if op == "!=":
                return lhs != rhs
            if op == "<":
                return lhs < rhs
            if op == "<=":
                return lhs <= rhs
            if op == ">":
                return lhs > rhs
            return lhs >= rhs

        def parse_add() -> float:
            v = parse_mul()
            while peek() is not None and peek()[0] == "OP" and peek()[1] in ("+", "-"):
                op = consume()[1]
                r = parse_mul()
                v = (v + r) if op == "+" else (v - r)
            return v

        def parse_mul() -> float:
            v = parse_unary()
            while peek() is not None and peek()[0] == "OP" and peek()[1] in ("*", "/"):
                op = consume()[1]
                r = parse_unary()
                if op == "*":
                    v = v * r
                else:
                    if r == 0.0:
                        raise _RuleErr("division_by_zero")
                    v = v / r
            return v

        def parse_unary() -> float:
            t = peek()
            if t is not None and t[0] == "OP" and t[1] in ("+", "-"):
                op = consume()[1]
                v = parse_unary()
                return v if op == "+" else -v
            return parse_num_primary()

        def parse_num_primary() -> float:
            t = peek()
            if t is None:
                raise _RuleErr("syntax_error")
            kind, text = t
            if kind == "NUM":
                consume()
                return float(text)
            if kind == "OP" and text == "(":
                consume()
                v = parse_add()
                if peek() != ("OP", ")"):
                    raise _RuleErr("syntax_error")
                consume()
                return v
            if kind == "ID":
                consume()
                if text not in context:
                    raise _RuleErr("unknown_identifier")
                cv = context[text]
                if isinstance(cv, bool) or not isinstance(cv, (int, float)) or not math.isfinite(cv):
                    raise _RuleErr("invalid_context_value")
                return float(cv)
            raise _RuleErr("syntax_error")

        res = parse_or()
        if peek() is not None:
            raise _RuleErr("syntax_error")
        return bool(res)

    seen: set[str] = set()
    rule_results: dict[str, bool] = {{}}
    matched_meta: list[tuple[int, str, str]] = []
    errors: list[dict] = []

    for r in rules:
        rid = str(r.get("rule_id", ""))
        if rid in seen:
            errors.append({{"rule_id": rid, "error": "duplicate_rule"}})
            continue
        seen.add(rid)
        prio = r.get("priority")
        if isinstance(prio, bool) or not isinstance(prio, int):
            errors.append({{"rule_id": rid, "error": "invalid_priority"}})
            continue
        act = str(r.get("action", ""))
        try:
            ok = _eval_bool_expr(r.get("expr", ""))
            rule_results[rid] = ok
            if ok:
                matched_meta.append((-prio, rid, act))
        except _RuleErr as exc:
            errors.append({{"rule_id": rid, "error": exc.code}})

    matched_meta.sort()
    matched_rules = [m[1] for m in matched_meta]
    if not matched_meta:
        selected_action = default_action
    elif res_mode == "highest_priority":
        selected_action = matched_meta[0][2]
    else:
        selected_action = "+".join(m[2] for m in matched_meta)

    return {{
        "matched_rules": matched_rules,
        "selected_action": selected_action,
        "rule_results": {{k: rule_results[k] for k in sorted(rule_results.keys())}},
        "errors": errors,
    }}
'''
        ref_fn = _compile_ref(ref, fn)
        cases = [
            # 2 public examples
            (
                [
                    {"rule_id": "R1", "priority": 10, "action": "block", "expr": "risk >= 80 and amount > 100"},
                    {"rule_id": "R2", "priority": 5, "action": "flag", "expr": "amount / limit > 0.5"},
                ],
                {"risk": 85, "amount": 200, "limit": 300},
            ),
            (
                [
                    {"rule_id": "R1", "priority": 1, "action": "block", "expr": "x > 10"},
                    {"rule_id": "R2", "priority": True, "action": "flag", "expr": "x > 0"},
                ],
                {"x": 5},
            ),
            # 7 hidden tests
            # 1: precedence (not > and > or) + parenthesized arithmetic on LHS of comparison
            (
                [
                    {"rule_id": "B1", "priority": 5, "action": "act1", "expr": "(a + b) * 2 == 20 and not c < 0"},
                    {"rule_id": "B2", "priority": 5, "action": "act0", "expr": "a == 99 or (b > 2 and c >= 0)"},
                ],
                {"a": 4, "b": 6, "c": 0},
            ),
            # 2: tie-break on identical priority -> smallest rule_id wins
            (
                [
                    {"rule_id": "Z_RULE", "priority": 20, "action": "z_act", "expr": "score >= 50"},
                    {"rule_id": "A_RULE", "priority": 20, "action": "a_act", "expr": "score >= 50"},
                    {"rule_id": "M_RULE", "priority": 10, "action": "m_act", "expr": "score >= 10"},
                ],
                {"score": 60},
            ),
            # 3: bare number is syntax_error; unmatched parens; empty expr
            (
                [
                    {"rule_id": "E1", "priority": 1, "action": "x", "expr": "42"},
                    {"rule_id": "E2", "priority": 1, "action": "x", "expr": "(a > 1"},
                    {"rule_id": "E3", "priority": 1, "action": "x", "expr": ""},
                ],
                {"a": 5},
            ),
            # 4: bool, NaN, inf in context + missing var + div by zero
            (
                [
                    {"rule_id": "H1", "priority": 1, "action": "x", "expr": "flag == 1"},
                    {"rule_id": "H2", "priority": 1, "action": "x", "expr": "bad_nan > 0"},
                    {"rule_id": "H3", "priority": 1, "action": "x", "expr": "x / zero > 1"},
                    {"rule_id": "H4", "priority": 1, "action": "x", "expr": "unknown_k > 0"},
                ],
                {"flag": True, "bad_nan": float("nan"), "x": 10, "zero": 0},
            ),
            # 5: duplicate_rule + non-matching rules trigger default_action
            (
                [
                    {"rule_id": "D1", "priority": 5, "action": "block", "expr": "a > 100"},
                    {"rule_id": "D1", "priority": 99, "action": "allow", "expr": "a > 0"},
                ],
                {"a": 10},
            ),
            # 6: unary minus, !=, <=, nested boolean parens
            (
                [
                    {"rule_id": "U1", "priority": 8, "action": "neg", "expr": "(-x <= -5) and (y != 0)"},
                    {"rule_id": "U2", "priority": 3, "action": "alt", "expr": "not (x < 0 or y == 0)"},
                ],
                {"x": 5, "y": 2},
            ),
            # 7: empty rules -> default_action
            ([], {"x": 1}),
        ]
        pub = tuple(_make_assert(fn, c, ref_fn(*c)) for c in cases[:2])
        hid = tuple(_make_assert(fn, c, ref_fn(*c)) for c in cases[2:])
        tasks.append(
            BenchmarkTask(
                task_id=tid,
                category="data_pipeline",
                function_name=fn,
                public_spec=spec,
                public_examples=pub,
                hidden_tests=hid,
                reference_solution=ref,
                forbid_eval=True,
            )
        )

    return tasks


# ---------------------------------------------------------------------------
# Assemble POWERED_70 + TEST_100 + Split Lookup & Disjointness Guards
# ---------------------------------------------------------------------------


POWERED_70: tuple[BenchmarkTask, ...] = tuple(
    _build_family1_ledger()
    + _build_family2_sched()
    + _build_family3_invfx()
    + _build_family4_dag()
    + _build_family5_quota()
    + _build_family6_stats()
    + _build_family7_rules()
)

TEST_100: tuple[BenchmarkTask, ...] = tuple(list(TEST_30) + list(POWERED_70))

POWERED_FAMILY_NAMES: tuple[str, ...] = (
    "ledger",
    "sched",
    "invfx",
    "dag",
    "quota",
    "stats",
    "rules",
)


def get_test_split(split_name: str = "test30") -> tuple[BenchmarkTask, ...]:
    """Return held-out benchmark tasks for `--test-split {core15,test30,fresh70,powered100}`."""
    key = split_name.strip().lower()
    if key == "core15":
        return CORE_15
    if key == "test30":
        return TEST_30
    if key == "fresh70":
        return POWERED_70
    if key == "powered100":
        return TEST_100
    raise ValueError(f"Unknown test split {split_name!r}; expected one of {TEST_SPLIT_CHOICES}")


def _load_frontier_curriculum_identifiers(frontier_path: Path | None = None) -> tuple[set[str], set[str], bool]:
    """Load exact task_ids and function_names from `frontier_curriculum.py` if present locally."""
    candidates: list[Path] = []
    if frontier_path is not None:
        candidates.append(frontier_path)
    candidates.append(
        Path("/Users/zachbot/Projects/rsi harness/meta-rsi-harness/research/rlvr_grpo_mlx/frontier_curriculum.py")
    )
    for cand in candidates:
        if cand.is_file():
            meta_root = cand.parents[2]
            added = False
            if str(meta_root) not in sys.path:
                sys.path.insert(0, str(meta_root))
                added = True
            try:
                from research.rlvr_grpo_mlx import frontier_curriculum as fc  # type: ignore[import-not-found]

                cur = fc.build_frontier_curriculum()
                return (
                    {ct.task.task_id for ct in cur},
                    {ct.task.function_name for ct in cur},
                    True,
                )
            except Exception:
                # Fallback regex parse of the file if import fails
                src = cand.read_text(encoding="utf-8", errors="replace")
                ids = set(re.findall(r'curr_[a-z]+_l[1-5]_\d+', src))
                fns = set(re.findall(r'[a-z_]+_f[1-8]_l[1-5]_\d+', src))
                return ids, fns, True
            finally:
                if added and str(meta_root) in sys.path:
                    sys.path.remove(str(meta_root))
    return set(), set(), False


def assert_powered_100_disjointness(frontier_path: Path | None = None) -> dict[str, Any]:
    """Enforce strict disjointness of TEST_100 vs TRAIN_30 AND vs frontier_curriculum.py."""
    train_ids = {t.task_id for t in TRAIN_30}
    train_fns = {t.function_name for t in TRAIN_30}
    test_ids = [t.task_id for t in TEST_100]
    test_fns = [t.function_name for t in TEST_100]

    assert len(TEST_100) == 100, f"Expected 100 tasks in TEST_100, got {len(TEST_100)}"
    assert len(POWERED_70) == 70, f"Expected 70 new tasks in POWERED_70, got {len(POWERED_70)}"
    assert len(set(test_ids)) == 100, "Duplicate task_id in TEST_100!"
    assert len(set(test_fns)) == 100, "Duplicate function_name in TEST_100!"

    train_id_overlap = sorted(train_ids & set(test_ids))
    train_fn_overlap = sorted(train_fns & set(test_fns))
    assert not train_id_overlap, f"TEST_100/TRAIN_30 task_id overlap: {train_id_overlap}"
    assert not train_fn_overlap, f"TEST_100/TRAIN_30 function_name overlap: {train_fn_overlap}"

    # Check both canonical frontier patterns AND dynamic frontier_curriculum.py if present
    pattern_id_hits = [tid for tid in test_ids if tid.startswith(_FRONTIER_ID_PREFIXES)]
    pattern_fn_hits = [fn for fn in test_fns if _FRONTIER_FN_RE.match(fn)]
    assert not pattern_id_hits, f"TEST_100 matches frontier_curriculum ID pattern: {pattern_id_hits}"
    assert not pattern_fn_hits, f"TEST_100 matches frontier_curriculum fn pattern: {pattern_fn_hits}"

    fc_ids, fc_fns, fc_loaded = _load_frontier_curriculum_identifiers(frontier_path)
    fc_id_overlap = sorted(fc_ids & set(test_ids))
    fc_fn_overlap = sorted(fc_fns & set(test_fns))
    assert not fc_id_overlap, f"TEST_100/frontier_curriculum task_id overlap: {fc_id_overlap}"
    assert not fc_fn_overlap, f"TEST_100/frontier_curriculum function_name overlap: {fc_fn_overlap}"

    by_cat = {cat: sum(1 for t in TEST_100 if t.category == cat) for cat in CATEGORIES}
    return {
        "core_15_tasks": len(CORE_15),
        "ext_15_tasks": len(EXT_15),
        "test_30_tasks": len(TEST_30),
        "powered_70_tasks": len(POWERED_70),
        "test_100_tasks": len(TEST_100),
        "test_100_hidden_assertions": sum(len(t.hidden_tests) for t in TEST_100),
        "powered_70_hidden_assertions": sum(len(t.hidden_tests) for t in POWERED_70),
        "train_30_tasks": len(TRAIN_30),
        "train_test_id_overlap": len(train_id_overlap),
        "train_test_fn_overlap": len(train_fn_overlap),
        "frontier_checked_live": fc_loaded,
        "frontier_tasks_checked": len(fc_ids),
        "frontier_id_overlap": len(fc_id_overlap),
        "frontier_fn_overlap": len(fc_fn_overlap),
        "by_category": by_cat,
    }


__all__ = [
    "CORE_15",
    "EXT_15",
    "POWERED_70",
    "POWERED_FAMILY_NAMES",
    "TEST_30",
    "TEST_100",
    "TEST_SPLIT_CHOICES",
    "TRAIN_30",
    "assert_powered_100_disjointness",
    "compute_split_mde_table",
    "estimate_paired_mde",
    "get_test_split",
    "mcnemar_min_discordant_wins",
]
