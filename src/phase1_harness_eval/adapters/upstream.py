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

    @staticmethod
    def split_file_path(track: str) -> str:
        return f"splits/wb_{track}.json"

    def plan_split(self, track: str, split_seed: int = 42) -> list[str]:
        """Harness2's own stratified 50/50 partition (scripts/split_tasks.py, default seed 42).

        split_tasks.py refuses to overwrite, so the command is guarded. The resulting file is the
        published-style split; import it with `phase1-eval build-splits --harness2-split-dir`.
        """
        out = self.split_file_path(track)
        return [
            f"[ -f {shlex.quote(out)} ] || python scripts/split_tasks.py --bench wb "
            f"--subset {shlex.quote(track)} --seed {int(split_seed)} --output {shlex.quote(out)}"
        ]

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
        """One Harness2 namespace per (track, regime, seed), restricted to the test split.

        The same namespace yields BOTH arms: `harness2-judge --bases` scores the reference
        (unmodified-harness) executions -> Base arm; plain `harness2-judge` scores the adapted
        harness -> Harness2 arm. Base and Harness2 are therefore paired on identical tasks/seeds.
        Flags verified against google-research/harness2 cli/_common.py and cli/run_sweep.py.
        """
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
        ident = (
            f"--bench wb --subset {shlex.quote(track)} --substrate oc "
            f"--k {int(k)} --mode {shlex.quote(mode)} --seed {int(seed)}"
        )
        split = f"--split-file {shlex.quote(self.split_file_path(track))} --split test"
        cmds = [
            f"harness2-check --bench wb --subset {shlex.quote(track)} --substrate oc",
            f"harness2 {ident} {split} --dry-run",
            f"harness2 {ident} {split}",
            f"harness2-judge {ident} --bases",
            f"harness2-judge {ident}",
            f"harness2-report {ident}",
        ]
        return CommandPlan(
            arm=ArmName.HARNESS2,
            regime=regime,
            track=track,
            description=(
                f"Base + Harness2 (wb/{track}, k={k}, {regime.value}, seed={seed}, opencode; "
                "base from --bases on the same namespace)"
            ),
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
    """DEPRECATED in v2.1 -- not used by plan-commands.

    v2.0 planned Base and Base-Compute-Matched as WorkBuddy run.sh jobs with `best_of_k` and
    `anonymized_selector` fields. Neither field is known to exist in WorkBuddy's job format, and
    the job files were written outside the WorkBuddy repo, so an unrecognised field would have
    silently turned Best-of-4 into a second Base run. Base now comes from Harness2's
    `--bases`; Base-Compute-Matched needs its own runner (see NotImplementedArmPlanner).
    """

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


class NotImplementedArmPlanner:
    """Fail-closed placeholder for arms with no verified upstream runner.

    Neither google-research/harness2 (release checked: no best-of-k or Meta-Harness entry point)
    nor WorkBuddy-Bench ships a runner for these arms, so plan-commands emits a step that exits
    non-zero instead of a command that might silently run the wrong thing.
    """

    SPECS = {
        ArmName.BASE_COMPUTE_MATCHED: (
            "Base-Compute-Matched (Best-of-4): per test task, run the unmodified opencode harness "
            "4x (same R=4 rollouts Harness2 k=1 spends), then pick ONE deliverable with an "
            "anonymized selector that sees deliverables but no scores (reuse harness2.core."
            "selection.run_selection over the 4 base runs, with no harness edits). Token cap per "
            "task = Harness2 k=1 mean online tokens (ledger.derive_compute_matched_budgets)."
        ),
        ArmName.META_HARNESS: (
            "Meta-Harness: run stanford-iris-lab/meta-harness proposer search on the TRAIN split "
            "only (ground-truth scores allowed), offline token cap = Harness2 online probe spend "
            "(MetaHarnessWorkBuddyController enforces it), accept a candidate only if it beats "
            "the frontier by >= 1.0 pt, then freeze it and run the test split for each seed."
        ),
    }

    def plan(self, arm: ArmName, regime: RegimeName, track: str, seed: int) -> CommandPlan:
        spec = self.SPECS[arm]
        msg = f"NOT IMPLEMENTED: {arm.value} runner for wb/{track} seed {seed}. {spec}"
        return CommandPlan(
            arm=arm,
            regime=regime,
            track=track,
            description=f"{arm.value} (wb/{track}, {regime.value}, seed={seed}) -- runner missing",
            cwd=".",
            env_overrides={},
            commands=[f"echo {shlex.quote(msg)} >&2", "exit 2"],
        )
