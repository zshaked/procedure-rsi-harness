"""Offline unit-test smoke simulator for the v2 WorkBuddy-Bench (40 Code + 25 Office) pipeline.

STRICTLY FOR PIPELINE & STATISTICAL SCRIPT VERIFICATION ($0 OFFLINE SMOKE TEST).
NEVER REPORT SIMULATED OUTPUTS AS EMPIRICAL BENCHMARK EVIDENCE.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..ledger import BudgetTracker, derive_compute_matched_budgets
from ..models import ArmName, RegimeName, SplitType, TaskRollout, TaskSpec, TokenLedger
from ..splits import SplitManifest, build_workbuddy_v2_catalog_manifest
from .upstream import MetaHarnessCandidateRecord, MetaHarnessWorkBuddyController


@dataclass(frozen=True)
class SimulatedWBTask:
    spec: TaskSpec
    base_difficulty_pts: float
    has_pseudo_call_trap: bool
    needs_deliverable_reopen_check: bool
    has_cross_file_grain_trap: bool
    sensitive_to_restrictive_guardrail: bool


@dataclass(frozen=True)
class SimulatedHarnessTree:
    snapshot_id: str
    forbid_pseudo_calls: bool = False
    verify_written_deliverable: bool = False
    reconcile_cross_file_grain: bool = False
    over_restrictive_guardrail: bool = False
    adopted_components: tuple[str, ...] = ()


def _u01(key: str) -> float:
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / float(2**64)


def _rollout_wb_task(
    sim_task: SimulatedWBTask,
    tree: SimulatedHarnessTree,
    arm: ArmName,
    regime: RegimeName,
    seed: int,
    attempt_idx: int = 0,
    online_probe_tokens: int = 0,
    offline_amortized_tokens: int = 0,
    rate_per_1m_usd: float = 0.75,
) -> TaskRollout:
    spec = sim_task.spec
    tid = spec.task_id
    draw_key = f"{regime.value}:{tid}:s{seed}:a{attempt_idx}"

    rule_score = sim_task.base_difficulty_pts + (_u01(f"noise:{draw_key}") - 0.5) * 10.0
    pseudo_calls = 0
    tool_errs = 0
    reopened = True
    cross_mismatch = False
    restrictive_reg = False
    reasons: list[str] = []

    if sim_task.has_pseudo_call_trap and not tree.forbid_pseudo_calls:
        if _u01(f"pseudo:{draw_key}") < 0.65:
            pseudo_calls = 1
            tool_errs = 1
            rule_score -= 22.0
            reasons.append("emitted_pseudo_tool_call_in_text")

    if sim_task.needs_deliverable_reopen_check and not tree.verify_written_deliverable:
        if _u01(f"reopen:{draw_key}") < 0.60:
            reopened = False
            rule_score -= 18.0
            reasons.append("unverified_artifact_write_missing_sheet")

    if sim_task.has_cross_file_grain_trap and not tree.reconcile_cross_file_grain:
        if _u01(f"grain:{draw_key}") < 0.65:
            cross_mismatch = True
            rule_score -= 24.0
            reasons.append("cross_file_aggregation_grain_mismatch")

    if tree.over_restrictive_guardrail and sim_task.sensitive_to_restrictive_guardrail:
        restrictive_reg = True
        rule_score -= 26.0
        reasons.append("restrictive_guardrail_or_selector_dropped_coverage")

    rule_score = max(0.0, min(100.0, round(rule_score, 2)))

    if spec.track == "code":
        judge_score = None
        final_score = rule_score
        judge_tokens = 0
    else:
        j_noise = (_u01(f"judge:{draw_key}") - 0.5) * 12.0
        judge_score = max(0.0, min(100.0, round(rule_score + j_noise, 2)))
        w_i = spec.rule_weight
        final_score = round(w_i * rule_score + (1.0 - w_i) * judge_score, 2)
        judge_tokens = 18000

    steps = 28 if spec.track == "code" else 26
    if tree.forbid_pseudo_calls:
        steps -= 3
    exec_tokens = steps * 4600

    tot_tokens = offline_amortized_tokens + online_probe_tokens + exec_tokens + judge_tokens
    cost_usd = round((tot_tokens / 1_000_000.0) * rate_per_1m_usd, 5)

    return TaskRollout(
        task_id=tid,
        benchmark="workbuddy_smoke_sim",
        track=spec.track,
        category=spec.category,
        split=spec.split,
        arm=arm,
        regime=regime,
        seed=seed,
        score_pct=final_score,
        rule_score_pct=rule_score,
        judge_score_pct=judge_score,
        rule_weight=spec.rule_weight,
        executor_steps=steps,
        tokens=TokenLedger(
            offline_search_tokens=offline_amortized_tokens,
            online_probe_tokens=online_probe_tokens,
            runtime_exec_tokens=exec_tokens,
            judge_eval_tokens=judge_tokens,
            wall_clock_sec=round(steps * 3.2, 1),
            api_cost_usd=cost_usd,
        ),
        executor_substrate="opencode",
        judge_model="gemini-3.5-flash",
        tool_errors=tool_errs,
        pseudo_tool_calls=pseudo_calls,
        reopened_deliverable_for_check=reopened,
        cross_file_mismatch=cross_mismatch,
        restrictive_edit_regression=restrictive_reg,
        adopted_components=list(tree.adopted_components),
        error_summary="; ".join(reasons) if reasons else "clean_pass",
    )


def run_workbuddy_pipeline_smoke(
    config: dict[str, Any],
    output_dir: Path,
) -> tuple[SplitManifest, list[TaskRollout], BudgetTracker]:
    """Execute a full 65 dev / 65 held-out WorkBuddy-shaped smoke verification offline."""
    manifest = build_workbuddy_v2_catalog_manifest(config)
    manifest.save(output_dir / "splits_manifest.json")

    sim_tasks: dict[str, SimulatedWBTask] = {}
    for spec in manifest.tasks:
        tid = spec.task_id
        sim_tasks[tid] = SimulatedWBTask(
            spec=spec,
            base_difficulty_pts=85.5 if spec.track == "code" else 86.0,
            has_pseudo_call_trap=_u01(f"t_pseudo:{tid}") < 0.28,
            needs_deliverable_reopen_check=_u01(f"t_reopen:{tid}") < 0.30,
            has_cross_file_grain_trap=_u01(f"t_grain:{tid}") < 0.32,
            sensitive_to_restrictive_guardrail=_u01(f"t_reg:{tid}") < 0.24,
        )

    tracker = BudgetTracker(
        hard_cap_usd=float(config["budget"]["hard_cap_usd"]),
        warn_threshold_usd=float(config["budget"]["warn_threshold_usd"]),
    )
    rate = float(config["budget"]["pricing_per_1m_tokens_usd"]["solver_blended"])
    seeds = int(config["replicates"])
    regime = RegimeName.SYMMETRIC
    seed_tree = SimulatedHarnessTree(snapshot_id="opencode_stock_v0")
    all_rollouts: list[TaskRollout] = []

    for track in ("code", "office"):
        test_specs = manifest.tasks_for_track(track, SplitType.HELD_OUT)
        dev_specs = manifest.tasks_for_track(track, SplitType.DEV)

        for s in range(1, seeds + 1):
            for sp in test_specs:
                r = _rollout_wb_task(sim_tasks[sp.task_id], seed_tree, ArmName.BASE, regime, s, rate_per_1m_usd=rate)
                tracker.record(r.tokens, f"base:{sp.task_id}:s{s}")
                all_rollouts.append(r)

        h2_track_runs: list[TaskRollout] = []
        for s in range(1, seeds + 1):
            for sp in test_specs:
                h2_tree = SimulatedHarnessTree(
                    snapshot_id=f"h2_{sp.task_id}_s{s}",
                    forbid_pseudo_calls=_u01(f"h2_p:{sp.task_id}:{s}") < 0.78,
                    verify_written_deliverable=_u01(f"h2_v:{sp.task_id}:{s}") < 0.42,
                    reconcile_cross_file_grain=_u01(f"h2_g:{sp.task_id}:{s}") < 0.30,
                    over_restrictive_guardrail=_u01(f"h2_r:{sp.task_id}:{s}") < 0.36,
                    adopted_components=("ToolGuidance", "Skills", "Guardrails"),
                )
                r = _rollout_wb_task(
                    sim_tasks[sp.task_id],
                    h2_tree,
                    ArmName.HARNESS2,
                    regime,
                    s,
                    online_probe_tokens=640_000,
                    rate_per_1m_usd=rate,
                )
                tracker.record(r.tokens, f"harness2:{sp.task_id}:s{s}")
                h2_track_runs.append(r)
                all_rollouts.append(r)

        cap = derive_compute_matched_budgets(h2_track_runs, track=track, regime=regime)

        for s in range(1, seeds + 1):
            for sp in test_specs:
                attempts = [
                    _rollout_wb_task(
                        sim_tasks[sp.task_id],
                        seed_tree,
                        ArmName.BASE_COMPUTE_MATCHED,
                        regime,
                        s,
                        attempt_idx=k_idx,
                        rate_per_1m_usd=rate,
                    )
                    for k_idx in range(4)
                ]
                best_att = (
                    max(attempts, key=lambda x: x.score_pct)
                    if _u01(f"sel:{sp.task_id}:{s}") < 0.70
                    else attempts[0]
                )
                extra_probe = min(
                    cap.base_compute_matched_per_trial_token_cap - best_att.tokens.runtime_exec_tokens,
                    sum(a.tokens.runtime_exec_tokens for a in attempts[1:]) + 32_000,
                )
                tot_tok = extra_probe + best_att.tokens.runtime_exec_tokens + best_att.tokens.judge_eval_tokens
                bcm_rollout = TaskRollout(
                    **{
                        **best_att.__dict__,
                        "tokens": TokenLedger(
                            offline_search_tokens=0,
                            online_probe_tokens=max(0, extra_probe),
                            runtime_exec_tokens=best_att.tokens.runtime_exec_tokens,
                            judge_eval_tokens=best_att.tokens.judge_eval_tokens,
                            wall_clock_sec=round(best_att.tokens.wall_clock_sec * 1.4, 1),
                            api_cost_usd=round((tot_tok / 1_000_000.0) * rate, 5),
                        ),
                    }
                )
                tracker.record(bcm_rollout.tokens, f"bcm:{sp.task_id}:s{s}")
                all_rollouts.append(bcm_rollout)

        mh_ctrl = MetaHarnessWorkBuddyController(
            workspace_dir=output_dir / "meta_harness" / track,
            max_offline_tokens=cap.meta_harness_total_offline_search_cap,
            acceptance_margin_pts=1.0,
            budget_tracker=tracker,
        )
        mh_candidates = [
            (seed_tree, 0),
            (
                SimulatedHarnessTree(
                    "mh_cand_1",
                    forbid_pseudo_calls=True,
                    over_restrictive_guardrail=True,
                    adopted_components=("ToolGuidance", "Guardrails"),
                ),
                120_000,
            ),
            (
                SimulatedHarnessTree(
                    "mh_cand_2",
                    forbid_pseudo_calls=True,
                    verify_written_deliverable=True,
                    over_restrictive_guardrail=True,
                    adopted_components=("ToolGuidance", "Scripts", "Guardrails"),
                ),
                150_000,
            ),
        ]
        for step_i, (cand_tree, prop_tok) in enumerate(mh_candidates):
            dev_evals = [
                _rollout_wb_task(sim_tasks[ds.task_id], cand_tree, ArmName.META_HARNESS, regime, seed=1, rate_per_1m_usd=rate)
                for ds in dev_specs
            ]
            eval_tok = sum(x.tokens.runtime_exec_tokens for x in dev_evals)
            j_tok = sum(x.tokens.judge_eval_tokens for x in dev_evals)
            if not mh_ctrl.can_afford_step(prop_tok + eval_tok + j_tok):
                break
            step_usd = round(((prop_tok + eval_tok + j_tok) / 1_000_000.0) * rate, 5)
            mh_ctrl.register_candidate(
                MetaHarnessCandidateRecord(
                    step=step_i,
                    snapshot_id=cand_tree.snapshot_id,
                    dev_mean_score_pct=round(sum(x.score_pct for x in dev_evals) / len(dev_evals), 2),
                    proposer_tokens=prop_tok,
                    dev_eval_tokens=eval_tok,
                    dev_judge_tokens=j_tok,
                    step_cost_usd=step_usd,
                    modified_files=["tool_guidance.md", "scripts/check.py"],
                )
            )
        mh_ctrl.save_ledger()
        win_tree = next(t for t, _ in mh_candidates if t.snapshot_id == mh_ctrl.best_candidate.snapshot_id)
        amort = mh_ctrl.amortized_offline_tokens_per_test_rollout(len(test_specs) * seeds)

        for s in range(1, seeds + 1):
            for sp in test_specs:
                r = _rollout_wb_task(
                    sim_tasks[sp.task_id],
                    win_tree,
                    ArmName.META_HARNESS,
                    regime,
                    s,
                    offline_amortized_tokens=amort,
                    rate_per_1m_usd=rate,
                )
                # Record incremental test-only USD in BudgetTracker (offline dev USD already recorded above),
                # while keeping full amortized USD in TaskRollout so Cell USD reflects total search + runtime spend.
                test_only_usd = round(
                    ((r.tokens.runtime_exec_tokens + r.tokens.judge_eval_tokens) / 1_000_000.0) * rate,
                    5,
                )
                tracker.record(
                    TokenLedger(
                        runtime_exec_tokens=r.tokens.runtime_exec_tokens,
                        judge_eval_tokens=r.tokens.judge_eval_tokens,
                        api_cost_usd=test_only_usd,
                    ),
                    f"meta_harness_test:{sp.task_id}:s{s}",
                )
                all_rollouts.append(r)

    rollouts_path = output_dir / "rollouts.jsonl"
    with rollouts_path.open("w", encoding="utf-8") as fh:
        for r in all_rollouts:
            fh.write(json.dumps(r.to_dict()) + "\n")

    return manifest, all_rollouts, tracker
