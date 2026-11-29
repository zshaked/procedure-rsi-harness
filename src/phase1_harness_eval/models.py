"""Core schemas and frozen taxonomies for Phase 1 v2 WorkBuddy-Bench evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ArmName(str, Enum):
    BASE = "base"
    BASE_COMPUTE_MATCHED = "base_compute_matched"
    HARNESS2 = "harness2"
    META_HARNESS = "meta_harness"


class RegimeName(str, Enum):
    SYMMETRIC = "symmetric"
    ASYMMETRIC = "asymmetric"


class SplitType(str, Enum):
    DEV = "dev"
    HELD_OUT = "held_out"


class FailureCluster(str, Enum):
    PSEUDO_OR_MALFORMED_TOOL_CALL = "pseudo_or_malformed_tool_call"
    UNVERIFIED_DELIVERABLE_WRITE = "unverified_deliverable_write"
    CROSS_FILE_STATE_OR_GRAIN_MISMATCH = "cross_file_state_or_grain_mismatch"
    ARTIFACT_SHAPE_OR_CONFORMANCE_VIOLATION = "artifact_shape_or_conformance_violation"
    STALE_OR_CONFLICTING_SOURCE_SELECTION = "stale_or_conflicting_source_selection"
    TURN_OR_CONTEXT_BUDGET_EXHAUSTION = "turn_or_context_budget_exhaustion"
    RESTRICTIVE_EDIT_OR_SELECTOR_REGRESSION = "restrictive_edit_or_selector_regression"
    ONE_OFF_REASONING = "one_off_reasoning"


class HarnessLever(str, Enum):
    DETERMINISTIC_VALIDATOR_OR_SCRIPT = "deterministic_validator_or_script"
    TOOL_WRAPPER_OR_SCHEMA = "tool_wrapper_or_schema"
    RETRIEVAL_OR_MEMORY_CONTRACT = "retrieval_or_memory_contract"
    SUBAGENT_OR_INTENT_ROUTER = "subagent_or_intent_router"
    ON_DEMAND_SKILL = "on_demand_skill"
    PROMPT_GUARDRAIL = "prompt_guardrail"
    NONE_MODEL_BOUND = "none_model_bound"


CLUSTER_TO_DEFAULT_LEVER: dict[FailureCluster, HarnessLever] = {
    FailureCluster.PSEUDO_OR_MALFORMED_TOOL_CALL: HarnessLever.TOOL_WRAPPER_OR_SCHEMA,
    FailureCluster.UNVERIFIED_DELIVERABLE_WRITE: HarnessLever.DETERMINISTIC_VALIDATOR_OR_SCRIPT,
    FailureCluster.CROSS_FILE_STATE_OR_GRAIN_MISMATCH: HarnessLever.DETERMINISTIC_VALIDATOR_OR_SCRIPT,
    FailureCluster.ARTIFACT_SHAPE_OR_CONFORMANCE_VIOLATION: HarnessLever.TOOL_WRAPPER_OR_SCHEMA,
    FailureCluster.STALE_OR_CONFLICTING_SOURCE_SELECTION: HarnessLever.RETRIEVAL_OR_MEMORY_CONTRACT,
    FailureCluster.TURN_OR_CONTEXT_BUDGET_EXHAUSTION: HarnessLever.SUBAGENT_OR_INTENT_ROUTER,
    FailureCluster.RESTRICTIVE_EDIT_OR_SELECTOR_REGRESSION: HarnessLever.DETERMINISTIC_VALIDATOR_OR_SCRIPT,
    FailureCluster.ONE_OFF_REASONING: HarnessLever.NONE_MODEL_BOUND,
}


@dataclass(frozen=True)
class TokenLedger:
    """Four-bucket token & USD ledger counting offline search, online probes, runtime, and judge."""

    offline_search_tokens: int = 0
    online_probe_tokens: int = 0
    runtime_exec_tokens: int = 0
    judge_eval_tokens: int = 0
    wall_clock_sec: float = 0.0
    api_cost_usd: float = 0.0

    def __post_init__(self) -> None:
        if any(
            v < 0
            for v in (
                self.offline_search_tokens,
                self.online_probe_tokens,
                self.runtime_exec_tokens,
                self.judge_eval_tokens,
            )
        ):
            raise ValueError("Token counts cannot be negative.")
        if self.api_cost_usd < 0:
            raise ValueError("api_cost_usd cannot be negative.")

    @property
    def total_tokens(self) -> int:
        return (
            self.offline_search_tokens
            + self.online_probe_tokens
            + self.runtime_exec_tokens
            + self.judge_eval_tokens
        )

    @property
    def agent_online_tokens(self) -> int:
        """Online tokens spent by executor + editor/selector before grading."""
        return self.online_probe_tokens + self.runtime_exec_tokens


@dataclass(frozen=True)
class TaskSpec:
    """Canonical task metadata for WorkBuddy-Bench (Code / Office) or unit-test sandboxes."""

    task_id: str
    benchmark: str
    track: str  # "code" or "office" (reported strictly separately!)
    category: str  # metadata.role on Code; metadata.category on Office
    split: SplitType
    rule_weight: float = 1.0  # 1.0 on Code; [0.70, 0.95] on Office
    source_path: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["split"] = self.split.value
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TaskSpec:
        return cls(
            task_id=str(data["task_id"]),
            benchmark=str(data["benchmark"]),
            track=str(data["track"]),
            category=str(data["category"]),
            split=SplitType(data["split"]),
            rule_weight=float(data.get("rule_weight", 1.0)),
            source_path=str(data.get("source_path", "")),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class TaskRollout:
    """Normalized execution record on a 0-100 score scale matching Harness2 & WorkBuddy-Bench."""

    task_id: str
    benchmark: str
    track: str
    category: str
    split: SplitType
    arm: ArmName
    regime: RegimeName
    seed: int
    score_pct: float  # [0.0, 100.0] composite or hidden-test score
    rule_score_pct: float  # deterministic check score [0.0, 100.0]
    judge_score_pct: float | None  # None for Code; [0.0, 100.0] for Office
    rule_weight: float
    executor_steps: int
    tokens: TokenLedger
    executor_substrate: str = "opencode"
    judge_model: str = "gemini-3.5-flash"
    tool_errors: int = 0
    pseudo_tool_calls: int = 0
    reopened_deliverable_for_check: bool = True
    cross_file_mismatch: bool = False
    conformance_violation: bool = False
    stale_source_used: bool = False
    timed_out_or_turn_cap: bool = False
    restrictive_edit_regression: bool = False
    adopted_components: list[str] = field(default_factory=list)
    trajectory_path: str = ""
    error_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["split"] = self.split.value
        payload["arm"] = self.arm.value
        payload["regime"] = self.regime.value
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TaskRollout:
        tok = data["tokens"]
        j_raw = data.get("judge_score_pct")
        return cls(
            task_id=str(data["task_id"]),
            benchmark=str(data["benchmark"]),
            track=str(data["track"]),
            category=str(data["category"]),
            split=SplitType(data["split"]),
            arm=ArmName(data["arm"]),
            regime=RegimeName(data["regime"]),
            seed=int(data["seed"]),
            score_pct=float(data["score_pct"]),
            rule_score_pct=float(data.get("rule_score_pct", data["score_pct"])),
            judge_score_pct=float(j_raw) if j_raw is not None else None,
            rule_weight=float(data.get("rule_weight", 1.0)),
            executor_steps=int(data.get("executor_steps", 0)),
            tokens=TokenLedger(
                offline_search_tokens=int(tok.get("offline_search_tokens", 0)),
                online_probe_tokens=int(tok.get("online_probe_tokens", 0)),
                runtime_exec_tokens=int(tok.get("runtime_exec_tokens", 0)),
                judge_eval_tokens=int(tok.get("judge_eval_tokens", 0)),
                wall_clock_sec=float(tok.get("wall_clock_sec", 0.0)),
                api_cost_usd=float(tok.get("api_cost_usd", 0.0)),
            ),
            executor_substrate=str(data.get("executor_substrate", "opencode")),
            judge_model=str(data.get("judge_model", "gemini-3.5-flash")),
            tool_errors=int(data.get("tool_errors", 0)),
            pseudo_tool_calls=int(data.get("pseudo_tool_calls", 0)),
            reopened_deliverable_for_check=bool(
                data.get("reopened_deliverable_for_check", True)
            ),
            cross_file_mismatch=bool(data.get("cross_file_mismatch", False)),
            conformance_violation=bool(data.get("conformance_violation", False)),
            stale_source_used=bool(data.get("stale_source_used", False)),
            timed_out_or_turn_cap=bool(data.get("timed_out_or_turn_cap", False)),
            restrictive_edit_regression=bool(
                data.get("restrictive_edit_regression", False)
            ),
            adopted_components=list(data.get("adopted_components", [])),
            trajectory_path=str(data.get("trajectory_path", "")),
            error_summary=str(data.get("error_summary", "")),
        )
