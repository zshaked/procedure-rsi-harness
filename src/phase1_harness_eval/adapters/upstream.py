"""Adapters for google-research/harness2 (--bench wb), Tencent/workbuddy-bench, and Meta-Harness."""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..ledger import BudgetTracker
from ..models import ArmName, RegimeName, SplitType, TaskRollout, TokenLedger


@dataclass(frozen=True)
class CommandPlan:
    arm: ArmName
    regime: RegimeName
    track: str
    description: str
    cwd: str
    env_overrides: dict[str, str]
    commands: list[str]


class Harness2WorkBuddyAdapter:
    """Adapter for google-research/harness2 on WorkBuddy-Bench (--bench wb --subset code|office)."""

    def __init__(self, repo_root: Path, runs_base_dir: Path) -> None:
        self.repo_root = repo_root
        self.runs_base_dir = runs_base_dir

    def build_env(
        self,
        regime: RegimeName,
        solver_model: str,
        improver_model: str,
        judge_model: str,
        track: str,
        seed: int,
    ) -> dict[str, str]:
        if judge_model != "gemini-3.5-flash":
            raise ValueError(
                f"v2 protocol pins HARNESS2_JUDGE_MODEL='gemini-3.5-flash' for comparability "
                f"with Harness2 Table 1; got '{judge_model}'."
            )
        run_dir = (
            self.runs_base_dir
            / "wb"
            / track
            / regime.value
            / f"seed_{seed}"
        )
        effective_improver = "" if regime == RegimeName.SYMMETRIC else improver_model
        return {
            "HARNESS2_SOLVER_MODEL": solver_model,
            "HARNESS2_IMPROVER_MODEL": effective_improver,
            "HARNESS2_JUDGE_MODEL": judge_model,
            "HARNESS2_RUNS_DIR": str(run_dir),
        }

    def plan_sweep(
        self,
        track: str,
        regime: RegimeName,
        solver_model: str,
        improver_model: str,
        judge_model: str = "gemini-3.5-flash",
        seed: int = 1,
        k: int = 1,
        mode: str = "parallel",
        executor_substrate: str = "opencode",
    ) -> CommandPlan:
        if track not in {"code", "office"}:
            raise ValueError(f"Phase 1 v2 restricts WorkBuddy tracks to code|office; got {track}")
        if executor_substrate != "opencode":
            raise ValueError(
                f"Phase 1 v2 pins executor_substrate='opencode' across all 4 arms; got {executor_substrate}"
            )
        env = self.build_env(
            regime=regime,
            solver_model=solver_model,
            improver_model=improver_model,
            judge_model=judge_model,
            track=track,
            seed=seed,
        )
        arg_str = (
            f"--bench wb --subset {shlex.quote(track)} "
            f"--k {int(k)} --mode {shlex.quote(mode)}"
        )
        cmds = [
            "harness2-check --bench wb",
            f"harness2 {arg_str} --dry-run",
            f"harness2 {arg_str}",
            f"harness2-judge {arg_str}",
            f"harness2-report {arg_str}",
        ]
        return CommandPlan(
            arm=ArmName.HARNESS2,
            regime=regime,
            track=track,
            description=f"Harness2 (wb/{track}, k={k}, {regime.value}, seed={seed}, opencode)",
            cwd=str(self.repo_root),
            env_overrides=env,
            commands=cmds,
        )

    @staticmethod
    def parse_rollout_record(
        record_path: Path,
        track: str,
        category: str,
        split: SplitType,
        regime: RegimeName,
        seed: int,
        budget_tracker: BudgetTracker | None = None,
    ) -> TaskRollout:
        """Parse Harness2 task output + verifier score.json into 4-bucket TaskRollout."""
        raw = json.loads(record_path.read_text(encoding="utf-8"))
        rule_w = 1.0 if track == "code" else float(raw.get("rule_weight", 0.85))
        rule_pct = float(raw.get("rule_score_pct", raw.get("score_pct", 0.0)))
        judge_pct = (
            None
            if track == "code"
            else float(raw.get("judge_score_pct", raw.get("score_pct", 0.0)))
        )
        score_pct = (
            rule_pct
            if judge_pct is None
            else round(rule_w * rule_pct + (1.0 - rule_w) * judge_pct, 2)
        )

        usage = raw.get("token_usage", {})
        # Count ALL internal Harness2 steps: reference + 2k INV/DOM editors + 2k probes + compose + reflect + selector
        probe_tokens = sum(
            int(usage.get(key, 0))
            for key in (
                "reference_rollout_tokens",
                "propose_inv_tokens",
                "propose_dom_tokens",
                "probe_inv_tokens",
                "probe_dom_tokens",
                "compose_tokens",
                "selector_tokens",
                "reflect_tokens",
            )
        )
        exec_tokens = int(usage.get("final_execution_tokens", 0))
        judge_tokens = 0 if track == "code" else int(usage.get("judge_eval_tokens", 0))

        ledger = TokenLedger(
            offline_search_tokens=0,
            online_probe_tokens=probe_tokens,
            runtime_exec_tokens=exec_tokens,
            judge_eval_tokens=judge_tokens,
            wall_clock_sec=float(raw.get("wall_clock_sec", 0.0)),
            api_cost_usd=float(raw.get("api_cost_usd", 0.0)),
        )
        if budget_tracker is not None:
            budget_tracker.record(ledger, label=f"harness2:{track}:{raw['task_id']}:s{seed}")

        return TaskRollout(
            task_id=str(raw["task_id"]),
            benchmark="workbuddy",
            track=track,
            category=category,
            split=split,
            arm=ArmName.HARNESS2,
            regime=regime,
            seed=seed,
            score_pct=score_pct,
            rule_score_pct=rule_pct,
            judge_score_pct=judge_pct,
            rule_weight=rule_w,
            executor_steps=int(raw.get("steps", 0)),
            tokens=ledger,
            executor_substrate="opencode",
            judge_model="gemini-3.5-flash",
            tool_errors=int(raw.get("tool_errors", 0)),
            adopted_components=list(raw.get("adopted_components", [])),
            trajectory_path=str(record_path),
            error_summary=str(raw.get("error_summary", "")),
        )


class WorkBuddyHarborAdapter:
    """Harbor job planner for Base and Base-Compute-Matched (Best-of-k with anonymized selector)."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root

    def render_job_yaml(
        self,
        model_ref: str,
        track: str,
        task_ids: list[str],
        executor_substrate: str = "opencode",
        judge_model: str = "gemini-3.5-flash",
        best_of_k: int = 1,
    ) -> str:
        if executor_substrate != "opencode":
            raise ValueError("Phase 1 v2 pins executor_substrate='opencode'.")
        tasks_yaml = "\n".join(f"  - {tid}" for tid in task_ids)
        return (
            f"model: {model_ref}\n"
            f"harness: opencode/stock\n"
            f"judge_model: {judge_model}\n"
            f"best_of_k: {int(best_of_k)}\n"
            f"anonymized_selector: {'true' if best_of_k > 1 else 'false'}\n"
            f"dataset: datasets/wb-bench-{track}-v1.0/tasks\n"
            f"task_filter:\n{tasks_yaml}\n"
        )

    def plan_job(
        self,
        job_slug: str,
        arm: ArmName,
        regime: RegimeName,
        track: str,
    ) -> CommandPlan:
        return CommandPlan(
            arm=arm,
            regime=regime,
            track=track,
            description=f"WorkBuddy Harbor job {job_slug} ({arm.value}, {regime.value}, opencode)",
            cwd=str(self.repo_root),
            env_overrides={"WB_JUDGE_MODEL": "gemini-3.5-flash"},
            commands=[
                f"uv run ./scripts/run.sh --job {shlex.quote(job_slug)} --dry-run",
                f"uv run ./scripts/run.sh --job {shlex.quote(job_slug)}",
            ],
        )


@dataclass
class MetaHarnessCandidateRecord:
    step: int
    snapshot_id: str
    dev_mean_score_pct: float
    proposer_tokens: int
    dev_eval_tokens: int
    dev_judge_tokens: int
    step_cost_usd: float
    modified_files: list[str]

    @property
    def step_offline_tokens(self) -> int:
        return self.proposer_tokens + self.dev_eval_tokens + self.dev_judge_tokens


class MetaHarnessWorkBuddyController:
    """Offline dev-half search matching Harness2 Appendix C & stanford-iris-lab/meta-harness.

    Accepts a candidate as the new frontier ONLY if it beats the current frontier on the 65-task
    training half by at least `acceptance_margin_pts` (default 1.0 pt = 0.01 on [0,1], matching
    Harness2 Appendix C!). Every candidate, accepted or rejected, stays in lessons history.
    """

    def __init__(
        self,
        workspace_dir: Path,
        max_offline_tokens: int,
        acceptance_margin_pts: float = 1.0,
        budget_tracker: BudgetTracker | None = None,
    ) -> None:
        if max_offline_tokens <= 0:
            raise ValueError("max_offline_tokens must be positive.")
        self.workspace_dir = workspace_dir
        self.max_offline_tokens = max_offline_tokens
        self.acceptance_margin_pts = float(acceptance_margin_pts)
        self.budget_tracker = budget_tracker
        self.history: list[MetaHarnessCandidateRecord] = []
        self._best_index: int = 0

    @property
    def spent_offline_tokens(self) -> int:
        return sum(c.step_offline_tokens for c in self.history)

    @property
    def best_candidate(self) -> MetaHarnessCandidateRecord:
        if not self.history:
            raise RuntimeError("No seed candidate registered.")
        return self.history[self._best_index]

    def can_afford_step(self, estimated_tokens: int) -> bool:
        return (self.spent_offline_tokens + estimated_tokens) <= self.max_offline_tokens

    def register_candidate(self, record: MetaHarnessCandidateRecord) -> bool:
        if self.spent_offline_tokens + record.step_offline_tokens > self.max_offline_tokens:
            raise RuntimeError(
                f"Meta-Harness offline token cap exceeded ({record.snapshot_id})."
            )
        if self.budget_tracker is not None:
            self.budget_tracker.record(
                TokenLedger(
                    offline_search_tokens=record.proposer_tokens + record.dev_eval_tokens,
                    judge_eval_tokens=record.dev_judge_tokens,
                    api_cost_usd=record.step_cost_usd,
                ),
                label=f"meta_harness_dev:{record.snapshot_id}",
            )
        is_seed = len(self.history) == 0
        beats_by_margin = (not is_seed) and (
            record.dev_mean_score_pct
            >= self.best_candidate.dev_mean_score_pct + self.acceptance_margin_pts - 1e-9
        )
        self.history.append(record)
        if is_seed or beats_by_margin:
            self._best_index = len(self.history) - 1
            return True
        return False

    def amortized_offline_tokens_per_test_rollout(self, total_test_rollouts: int) -> int:
        if total_test_rollouts <= 0:
            raise ValueError("total_test_rollouts must be positive.")
        return int(round(self.spent_offline_tokens / total_test_rollouts))

    def save_ledger(self) -> Path:
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        out = self.workspace_dir / "meta_harness_dev_ledger.json"
        out.write_text(
            json.dumps(
                {
                    "max_offline_tokens": self.max_offline_tokens,
                    "spent_offline_tokens": self.spent_offline_tokens,
                    "acceptance_margin_pts": self.acceptance_margin_pts,
                    "selected_snapshot": self.best_candidate.snapshot_id if self.history else None,
                    "candidates": [c.__dict__ for c in self.history],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return out
