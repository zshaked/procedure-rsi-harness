"""Four-bucket token & USD ledger, hard dollar circuit breaker, and per-track Pareto table."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean, pstdev
from typing import Any, Iterable

from .models import ArmName, RegimeName, SplitType, TaskRollout, TokenLedger


class BudgetCapExceededError(RuntimeError):
    """Raised immediately when cumulative spend (including probes and judge) hits hard_cap_usd."""


class BudgetTracker:
    """Enforces a hard cumulative USD cap across all execution, probe, search, and judge calls."""

    def __init__(self, hard_cap_usd: float, warn_threshold_usd: float | None = None) -> None:
        if hard_cap_usd <= 0:
            raise ValueError("hard_cap_usd must be positive.")
        self.hard_cap_usd = float(hard_cap_usd)
        self.warn_threshold_usd = (
            float(warn_threshold_usd)
            if warn_threshold_usd is not None
            else round(0.80 * hard_cap_usd, 2)
        )
        self.spent_usd: float = 0.0
        self.spent_offline_tokens: int = 0
        self.spent_online_probe_tokens: int = 0
        self.spent_runtime_tokens: int = 0
        self.spent_judge_tokens: int = 0
        self.warnings_emitted: int = 0

    @property
    def remaining_usd(self) -> float:
        return max(0.0, round(self.hard_cap_usd - self.spent_usd, 4))

    def record(self, ledger: TokenLedger, label: str = "") -> None:
        projected = round(self.spent_usd + ledger.api_cost_usd, 6)
        if projected > self.hard_cap_usd + 1e-9:
            raise BudgetCapExceededError(
                f"Hard USD budget cap (${self.hard_cap_usd:.2f}) exceeded during '{label}': "
                f"spent=${self.spent_usd:.2f} + step=${ledger.api_cost_usd:.2f} = ${projected:.2f}."
            )
        self.spent_usd = projected
        self.spent_offline_tokens += ledger.offline_search_tokens
        self.spent_online_probe_tokens += ledger.online_probe_tokens
        self.spent_runtime_tokens += ledger.runtime_exec_tokens
        self.spent_judge_tokens += ledger.judge_eval_tokens
        if self.spent_usd >= self.warn_threshold_usd:
            self.warnings_emitted += 1


@dataclass(frozen=True)
class PreRunCostRow:
    """Estimated token and USD spend for one (regime, track, arm) cell prior to execution."""

    regime: str
    track: str
    arm: str
    held_out_tasks: int
    seeds: int
    estimated_total_tokens_m: float
    estimated_judge_tokens_m: float
    estimated_cost_usd: float


def estimate_sweep_cost_table(config: dict[str, Any]) -> tuple[list[PreRunCostRow], float]:
    """Estimate token and dollar spend per cell (including Harness2 internal probes & judge)."""
    seeds = int(config["replicates"])
    pricing = config["budget"]["pricing_per_1m_tokens_usd"]
    solver_rate = float(pricing["solver_blended"])
    improver_rate = float(pricing["improver_blended"])
    judge_rate = float(pricing["judge_blended"])

    rows: list[PreRunCostRow] = []
    grand_total = 0.0

    # Per-rollout empirical token assumptions for WorkBuddy-Bench (~25-30 steps/rollout)
    exec_tok_per_rollout = 0.135  # 135k tokens (in Millions) per solver rollout
    h2_probe_tok_per_task_seed = 0.780  # 2k probes + 2 editors + composer + reflector
    bcm_extra_tok_per_task_seed = 0.460  # 3 extra Best-of-4 rollouts + anonymized selector
    judge_tok_per_office_eval = 0.018  # Gemini 3.5 Flash rubric/evidence check

    for regime_name, r_cfg in config["regimes"].items():
        if not r_cfg.get("enabled", True):
            continue
        imp_mult = 1.0 if regime_name == "symmetric" else 6.0
        for track_name, t_cfg in config["workbuddy"]["tracks"].items():
            n_test = int(t_cfg["held_out_tasks"])
            n_trials = n_test * seeds
            is_office = track_name == "office"
            judge_m = round(n_trials * (judge_tok_per_office_eval if is_office else 0.0), 3)

            for arm in config["arms"]:
                if arm == ArmName.BASE.value:
                    solver_m = n_trials * exec_tok_per_rollout
                    imp_m = 0.0
                elif arm == ArmName.HARNESS2.value:
                    solver_m = n_trials * (exec_tok_per_rollout * 3.0)
                    imp_m = n_trials * (h2_probe_tok_per_task_seed - exec_tok_per_rollout * 2.0)
                elif arm == ArmName.BASE_COMPUTE_MATCHED.value:
                    solver_m = n_trials * (exec_tok_per_rollout + bcm_extra_tok_per_task_seed)
                    imp_m = 0.0
                elif arm == ArmName.META_HARNESS.value:
                    # Matched to Harness2 probe spend + frozen test rollouts
                    solver_m = n_trials * (exec_tok_per_rollout * 2.5)
                    imp_m = n_trials * 0.42
                    judge_m = round(judge_m * 1.5, 3) if is_office else 0.0
                else:
                    raise ValueError(f"Unknown arm: {arm}")

                tot_m = round(solver_m + imp_m + judge_m, 2)
                cost = round(
                    solver_m * solver_rate
                    + imp_m * (improver_rate * imp_mult)
                    + judge_m * judge_rate,
                    2,
                )
                grand_total += cost
                rows.append(
                    PreRunCostRow(
                        regime=regime_name,
                        track=track_name,
                        arm=arm,
                        held_out_tasks=n_test,
                        seeds=seeds,
                        estimated_total_tokens_m=tot_m,
                        estimated_judge_tokens_m=judge_m,
                        estimated_cost_usd=cost,
                    )
                )

    return rows, round(grand_total, 2)


@dataclass(frozen=True)
class ComputeMatchedBudget:
    """Derived token caps matching Base-Compute-Matched and Meta-Harness to Harness2 spend."""

    track: str
    regime: RegimeName
    held_out_task_count: int
    seeds: int
    harness2_mean_online_probe_tokens: float
    harness2_mean_agent_online_tokens: float
    base_compute_matched_per_trial_token_cap: int
    meta_harness_total_offline_search_cap: int


def derive_compute_matched_budgets(
    harness2_held_out_rollouts: Iterable[TaskRollout],
    track: str,
    regime: RegimeName,
) -> ComputeMatchedBudget:
    filtered = [
        r
        for r in harness2_held_out_rollouts
        if r.track == track
        and r.regime == regime
        and r.arm == ArmName.HARNESS2
        and r.split == SplitType.HELD_OUT
    ]
    if not filtered:
        raise ValueError(
            f"No held-out Harness2 rollouts found for track={track}, regime={regime.value}."
        )
    unique_tasks = len({r.task_id for r in filtered})
    unique_seeds = len({r.seed for r in filtered})
    mean_probe = mean(r.tokens.online_probe_tokens for r in filtered)
    mean_agent_online = mean(r.tokens.agent_online_tokens for r in filtered)

    return ComputeMatchedBudget(
        track=track,
        regime=regime,
        held_out_task_count=unique_tasks,
        seeds=unique_seeds,
        harness2_mean_online_probe_tokens=round(mean_probe, 1),
        harness2_mean_agent_online_tokens=round(mean_agent_online, 1),
        base_compute_matched_per_trial_token_cap=int(round(mean_agent_online)),
        meta_harness_total_offline_search_cap=int(round(mean_probe * len(filtered))),
    )


@dataclass(frozen=True)
class TrackArmSummaryRow:
    """Per-track (Code vs Office strictly separated) performance & 4-bucket cost summary."""

    benchmark: str
    track: str
    regime: RegimeName
    arm: ArmName
    n_tasks: int
    n_seeds: int
    mean_score_pct: float
    seed_sd_pct: float
    mean_rule_score_pct: float
    mean_judge_score_pct: float | None
    mean_steps: float
    mean_offline_amortized_tokens: float
    mean_online_probe_tokens: float
    mean_runtime_exec_tokens: float
    mean_judge_eval_tokens: float
    mean_total_tokens: float
    total_cell_cost_usd: float
    on_total_compute_pareto: bool = False
    on_runtime_compute_pareto: bool = False


def summarize_per_track_pareto(rollouts: Iterable[TaskRollout]) -> list[TrackArmSummaryRow]:
    """Summarize Code and Office separately (never pooling heterogeneous graders)."""
    held = [r for r in rollouts if r.split == SplitType.HELD_OUT]
    grouped: dict[tuple[str, str, RegimeName, ArmName], list[TaskRollout]] = {}
    for r in held:
        grouped.setdefault((r.benchmark, r.track, r.regime, r.arm), []).append(r)

    draft: list[TrackArmSummaryRow] = []
    for (benchmark, track, regime, arm), items in sorted(
        grouped.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2].value, kv[0][3].value)
    ):
        seed_buckets: dict[int, list[float]] = {}
        for r in items:
            seed_buckets.setdefault(r.seed, []).append(r.score_pct)
        seed_means = [mean(v) for v in seed_buckets.values()]
        judge_vals = [r.judge_score_pct for r in items if r.judge_score_pct is not None]

        m_off = mean(r.tokens.offline_search_tokens for r in items)
        m_probe = mean(r.tokens.online_probe_tokens for r in items)
        m_run = mean(r.tokens.runtime_exec_tokens for r in items)
        m_judge = mean(r.tokens.judge_eval_tokens for r in items)

        draft.append(
            TrackArmSummaryRow(
                benchmark=benchmark,
                track=track,
                regime=regime,
                arm=arm,
                n_tasks=len({r.task_id for r in items}),
                n_seeds=len(seed_buckets),
                mean_score_pct=round(mean(r.score_pct for r in items), 2),
                seed_sd_pct=round(pstdev(seed_means) if len(seed_means) > 1 else 0.0, 2),
                mean_rule_score_pct=round(mean(r.rule_score_pct for r in items), 2),
                mean_judge_score_pct=(
                    round(mean(judge_vals), 2) if judge_vals else None
                ),
                mean_steps=round(mean(r.executor_steps for r in items), 1),
                mean_offline_amortized_tokens=round(m_off, 1),
                mean_online_probe_tokens=round(m_probe, 1),
                mean_runtime_exec_tokens=round(m_run, 1),
                mean_judge_eval_tokens=round(m_judge, 1),
                mean_total_tokens=round(m_off + m_probe + m_run + m_judge, 1),
                total_cell_cost_usd=round(sum(r.tokens.api_cost_usd for r in items), 3),
            )
        )

    final: list[TrackArmSummaryRow] = []
    slices: dict[tuple[str, str, RegimeName], list[TrackArmSummaryRow]] = {}
    for row in draft:
        slices.setdefault((row.benchmark, row.track, row.regime), []).append(row)

    for _, slice_rows in slices.items():
        for row in slice_rows:
            dom_total = any(
                o.arm != row.arm
                and o.mean_total_tokens <= row.mean_total_tokens
                and o.mean_score_pct >= row.mean_score_pct
                and (
                    o.mean_total_tokens < row.mean_total_tokens
                    or o.mean_score_pct > row.mean_score_pct
                )
                for o in slice_rows
            )
            dom_run = any(
                o.arm != row.arm
                and o.mean_runtime_exec_tokens <= row.mean_runtime_exec_tokens
                and o.mean_score_pct >= row.mean_score_pct
                and (
                    o.mean_runtime_exec_tokens < row.mean_runtime_exec_tokens
                    or o.mean_score_pct > row.mean_score_pct
                )
                for o in slice_rows
            )
            d = dict(row.__dict__)
            d["on_total_compute_pareto"] = not dom_total
            d["on_runtime_compute_pareto"] = not dom_run
            final.append(TrackArmSummaryRow(**d))

    return sorted(
        final, key=lambda r: (r.benchmark, r.track, r.regime.value, r.mean_total_tokens)
    )
