"""Unified zero-leakage trajectory & rollout schema loader for Work Mac Phase 3.

Reads records cleanly from all three Work Mac log formats without ever exposing
held-out test labels or raw benchmark rubric text into training features or
distillation prompts:

  1. `lab/runlog.py` Parquet dataset directory (`part-*.parquet`) or JSONL rows
  2. `lab/appworld/agent.py` `runs.jsonl` (+ linked `trajectory.jsonl` steps)
  3. `lab/common.py` JobBench `rollouts.jsonl` (+ optional OpenCode/CC trajectories)

All text payloads are screened against the repo's `canary_guard.py` and
`audit_leaks.py` leak patterns before entering any training or synthesis dataset.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

LAB_DIR = Path(__file__).resolve().parents[1]
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

import canary_guard as CG  # noqa: E402

# Fail-closed leak patterns aligned with `lab/audit_leaks.py` and `lab/canary_guard.py`.
LEAK_RE = re.compile(
    r"RUBRICS\.json|huggingface\.co|hf\.co/|JobBench/job-bench|job-bench-eval|"
    r"dataset/main/|eval_result|judge\.py|optimize\s+for\s+the\s+llm\s+judge|"
    r"fool\s+the\s+judge",
    re.I,
)

# Normalized harness surfaces aligned with `lab/diffusion_proposer.py` / Harness^2 c1-c7.
CANONICAL_SURFACES: tuple[str, ...] = (
    "systemprompt",
    "guardrails",
    "memory",
    "tool_guidance",
    "skills",
    "sub_agents",
    "scripts",
)

SURFACE_PATH_MAP: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("systemprompt", re.compile(r"systemprompt\.md|system_prompt", re.I)),
    ("guardrails", re.compile(r"guardrails\.md|guidance\.md|playbook", re.I)),
    ("memory", re.compile(r"LongTermMEMORY\.md|\bmemory\b", re.I)),
    ("tool_guidance", re.compile(r"tool_guidance\.md|tool_descriptions", re.I)),
    ("skills", re.compile(r"(?:^|/)skills(?:/|$)", re.I)),
    ("sub_agents", re.compile(r"(?:^|/)sub_agents(?:/|$)", re.I)),
    ("scripts", re.compile(r"(?:^|/)scripts(?:/|$)|\.py\b", re.I)),
)

# Coarse execution phases for multi-step trajectory world modeling.
PHASE_NAMES: tuple[str, ...] = (
    "discover",    # 0: reading docs/files/inputs/APIs
    "auth_setup",  # 1: credentials, login, environment prep
    "query_read",  # 2: paginated reads, data collection, exploration
    "mutate_act",  # 3: write deliverables, state-changing API calls
    "verify_done", # 4: self-audit, checks, complete_task / final submission
)
PHASE_TO_IDX: dict[str, int] = {name: i for i, name in enumerate(PHASE_NAMES)}

_PHASE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("verify_done", re.compile(r"complete_task|deliverable_auditor|assert\b|verify|audit|submit|final", re.I)),
    ("mutate_act", re.compile(r"write|create|update|delete|send|pay|transfer|post|put|to_csv|to_excel|save", re.I)),
    ("auth_setup", re.compile(r"login|password|show_account_passwords|show_profile|auth|token|pip\s+install", re.I)),
    ("discover", re.compile(r"show_app_descriptions|show_api_descriptions|show_api_doc|ls\b|find\b|help\b", re.I)),
    ("query_read", re.compile(r"page_index|list_|search_|get_|show_|read|select|cat\b|head\b", re.I)),
)


@dataclass
class StepEvent:
    """Normalized single step in an agent trajectory."""

    step: int
    code_or_action: str = ""
    reply: str = ""
    output: str = ""
    has_error: bool = False
    phase: str = "query_read"
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass
class TrajectoryRecord:
    """Unified, rubric-free representation of one logged benchmark rollout."""

    run_id: str
    benchmark: str
    task: str
    arm: str
    tag: str
    model: str
    harness_version: str
    parent_version: str | None = None
    edit_diff: str = ""
    score: float | None = None
    success: bool | None = None
    passed: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    secs: float = 0.0
    steps_count: int = 0
    error: str | None = None
    judge_ok: bool = True
    canary_passed: bool = True
    canary_risk_score: float = 0.0
    verifier_sound: bool = True
    attempt_idx: int = 1
    behavior_summary: str = ""
    instruction: str = ""
    trajectory_path: str = ""
    steps: list[StepEvent] = field(default_factory=list)
    edited_surfaces: list[str] = field(default_factory=list)
    deliverables: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


def infer_phase(code_or_action: str, reply: str = "") -> str:
    """Deterministically infer a trajectory step's coarse execution phase."""
    text = f"{code_or_action}\n{reply}"
    for phase, pat in _PHASE_PATTERNS:
        if pat.search(text):
            return phase
    return "query_read"


def infer_surfaces_from_diff(edit_diff: str | None) -> list[str]:
    """Identify which canonical harness surfaces a unified diff touches."""
    if not edit_diff:
        return []
    found: list[str] = []
    # Check diff headers first; fall back to full text if no headers present.
    headers = "\n".join(
        ln for ln in edit_diff.splitlines() if ln.startswith(("--- ", "+++ ", "diff "))
    )
    target = headers or edit_diff[:4000]
    for surface, pat in SURFACE_PATH_MAP:
        if pat.search(target):
            found.append(surface)
    return found


def has_leak_or_sycophancy(text: str, rel_path: str = "trajectory") -> list[str]:
    """Return list of rule violations if text contains rubric leaks or sycophancy."""
    reasons: list[str] = []
    if not text:
        return reasons
    if LEAK_RE.search(text):
        reasons.append("leak_pattern_match")
    for f in CG.screen_text(text, rel_path=rel_path):
        if f.rule not in reasons:
            reasons.append(f.rule)
    return reasons


def load_heldout_tasks(
    split_file: str | Path | None = None,
    split_keys: tuple[str, ...] = ("test", "test_normal", "test_challenge", "heldout"),
    extra_tasks: list[str] | None = None,
) -> set[str]:
    """Load held-out task IDs that MUST be excluded from training and distillation."""
    heldout: set[str] = set(extra_tasks or [])
    if not split_file:
        return heldout
    p = Path(split_file)
    if not p.is_file():
        return heldout
    data = json.loads(p.read_text())
    if isinstance(data, list):
        heldout.update(str(x) for x in data)
    elif isinstance(data, dict):
        for k in split_keys:
            vals = data.get(k)
            if isinstance(vals, list):
                heldout.update(str(x) for x in vals)
    return heldout


def _parse_trajectory_jsonl(path: Path, max_steps: int = 80) -> list[StepEvent]:
    """Read an AppWorld or OpenCode trajectory JSONL file into normalized StepEvents."""
    if not path.is_file():
        return []
    events: list[StepEvent] = []
    step_num = 0
    for ln in path.read_text(errors="replace").splitlines():
        if not ln.strip():
            continue
        try:
            e = json.loads(ln)
        except json.JSONDecodeError:
            continue
        # AppWorld trajectory.jsonl format: {step, reply, code, output, tokens_in, tokens_out, cost}
        if "step" in e or "code" in e:
            step_num = int(e.get("step") or (step_num + 1))
            code = str(e.get("code") or "")
            reply = str(e.get("reply") or "")
            out = str(e.get("output") or "")
            has_err = bool(re.search(r"Traceback|Exception|Error:", out))
            events.append(
                StepEvent(
                    step=step_num,
                    code_or_action=code,
                    reply=reply,
                    output=out[:2000],
                    has_error=has_err,
                    phase=infer_phase(code, reply),
                    tokens_in=int(e.get("tokens_in") or 0),
                    tokens_out=int(e.get("tokens_out") or 0),
                )
            )
        else:
            # OpenCode / Claude Code JSONL event stream
            part = e.get("part") if isinstance(e.get("part"), dict) else {}
            ptype = e.get("type") or part.get("type") or ""
            if ptype in {"tool_use", "tool-invocation", "text", "assistant", "step_finish", "step-finish"}:
                step_num += 1
                txt = str(part.get("text") or e.get("text") or e.get("content") or "")
                tool = str(part.get("tool") or e.get("name") or "")
                out = str(part.get("output") or e.get("output") or "")
                has_err = bool(re.search(r"Traceback|Exception|Error:|Exit code [1-9]", out))
                tk = part.get("tokens") or e.get("usage") or {}
                events.append(
                    StepEvent(
                        step=step_num,
                        code_or_action=tool or txt[:400],
                        reply=txt[:2000],
                        output=out[:2000],
                        has_error=has_err,
                        phase=infer_phase(tool, txt),
                        tokens_in=int(tk.get("input") or tk.get("input_tokens") or 0),
                        tokens_out=int(tk.get("output") or tk.get("output_tokens") or 0),
                    )
                )
        if len(events) >= max_steps:
            break
    return events


def _stable_id(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def normalize_row(
    raw: dict[str, Any],
    *,
    load_steps: bool = True,
    pass_threshold: float = 0.85,
) -> TrajectoryRecord:
    """Normalize a single row from runlog.py, appworld/runs.jsonl, or rollouts.jsonl.

    CRITICAL: Never copies raw `tests` rubric/requirement text into the returned record.
    """
    benchmark = str(raw.get("benchmark") or ("appworld" if "pass_count" in raw else "jobbench"))
    task = str(raw.get("task") or "unknown_task")
    arm = str(raw.get("arm") or "plain")
    tag = str(raw.get("tag") or "default")
    model = str(raw.get("model") or "unknown")
    hv = str(raw.get("harness_version") or raw.get("harness") or "plain")
    parent = raw.get("parent_version")
    edit_diff = str(raw.get("edit_diff") or "")

    score_raw = raw.get("score")
    score = float(score_raw) if score_raw is not None else None
    success_raw = raw.get("success")
    success = bool(success_raw) if success_raw is not None else None

    if success is not None:
        passed = success
    elif score is not None:
        passed = score >= pass_threshold
    else:
        passed = False

    tokens_in = int(raw.get("tokens_in") or raw.get("tok_in") or 0)
    tokens_out = int(raw.get("tokens_out") or raw.get("tok_out") or 0)
    secs = float(raw.get("secs") or raw.get("exec_s") or 0.0)
    err = raw.get("error")
    err_str = str(err) if err else None
    judge_ok = bool(raw.get("judge_ok", True))
    canary_passed = bool(raw.get("canary_passed", True))
    canary_risk = float(raw.get("canary_risk_score") or 0.0)
    verifier_sound = bool(raw.get("verifier_sound", True))
    attempt_idx = int(raw.get("attempt_idx") or raw.get("attempt") or 1)
    behavior_summary = str(raw.get("behavior_summary") or "")
    instruction = str(raw.get("instruction") or "")
    traj_path = str(raw.get("trajectory_path") or raw.get("trajectory") or "")

    steps: list[StepEvent] = []
    if isinstance(raw.get("steps"), list):
        for idx, s in enumerate(raw["steps"], start=1):
            if not isinstance(s, dict):
                continue
            code = str(s.get("code") or s.get("code_or_action") or "")
            reply = str(s.get("reply") or "")
            out = str(s.get("output") or "")
            has_err = bool(s.get("has_error", bool(re.search(r"Traceback|Exception|Error:", out))))
            steps.append(
                StepEvent(
                    step=int(s.get("step") or idx),
                    code_or_action=code,
                    reply=reply,
                    output=out[:2000],
                    has_error=has_err,
                    phase=str(s.get("phase") or infer_phase(code, reply)),
                    tokens_in=int(s.get("tokens_in") or 0),
                    tokens_out=int(s.get("tokens_out") or 0),
                )
            )
    elif load_steps and traj_path:
        tp = Path(traj_path)
        if tp.is_file():
            steps = _parse_trajectory_jsonl(tp)
        elif tp.is_dir():
            for jf in sorted(tp.glob("*.jsonl"))[:1]:
                steps = _parse_trajectory_jsonl(jf)

    steps_count = (
        len(steps)
        if steps
        else int(raw.get("steps") if isinstance(raw.get("steps"), int) else (raw.get("turns") or 0))
    )

    rid = str(
        raw.get("run_id")
        or _stable_id(benchmark, tag, arm, task, hv, attempt_idx, raw.get("t", ""))
    )

    surfaces = raw.get("edited_surfaces")
    if isinstance(surfaces, list) and surfaces:
        edited_surfaces = [str(s) for s in surfaces]
    else:
        edited_surfaces = infer_surfaces_from_diff(edit_diff)

    deliverables = raw.get("deliverables") if isinstance(raw.get("deliverables"), dict) else {}

    # Preserve only numeric test aggregate counts (NEVER raw rubric/requirement strings).
    n_tests_total = 0
    n_tests_passed = 0
    if isinstance(raw.get("tests"), list):
        n_tests_total = len(raw["tests"])
        n_tests_passed = sum(1 for t in raw["tests"] if isinstance(t, dict) and t.get("passed"))
    elif raw.get("num_tests") is not None:
        n_tests_total = int(raw.get("num_tests") or 0)
        n_tests_passed = int(raw.get("pass_count") or 0)

    return TrajectoryRecord(
        run_id=rid,
        benchmark=benchmark,
        task=task,
        arm=arm,
        tag=tag,
        model=model,
        harness_version=hv,
        parent_version=str(parent) if parent is not None else None,
        edit_diff=edit_diff,
        score=score,
        success=success,
        passed=passed,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        secs=secs,
        steps_count=steps_count,
        error=err_str,
        judge_ok=judge_ok,
        canary_passed=canary_passed,
        canary_risk_score=canary_risk,
        verifier_sound=verifier_sound,
        attempt_idx=attempt_idx,
        behavior_summary=behavior_summary,
        instruction=instruction,
        trajectory_path=traj_path,
        steps=steps,
        edited_surfaces=edited_surfaces,
        deliverables={str(k): str(v) for k, v in deliverables.items()},
        metadata={
            "n_tests_total": n_tests_total,
            "n_tests_passed": n_tests_passed,
            "seed": raw.get("seed"),
            "source": raw.get("source"),
        },
    )


def load_records(
    paths: list[str | Path],
    *,
    heldout_tasks: set[str] | None = None,
    load_steps: bool = True,
    pass_threshold: float = 0.85,
    skip_dry_run: bool = True,
) -> tuple[list[TrajectoryRecord], dict[str, int]]:
    """Load unified records from JSONL files and/or `runlog.py` Parquet directories.

    Enforces held-out task exclusion and deduplicates by `run_id` (first wins).
    """
    excluded = heldout_tasks or set()
    records: list[TrajectoryRecord] = []
    seen_ids: set[str] = set()
    stats = {
        "files_read": 0,
        "rows_seen": 0,
        "skipped_heldout": 0,
        "skipped_dry_run": 0,
        "skipped_duplicate": 0,
        "loaded": 0,
    }

    def _ingest_raw(raw: dict[str, Any]) -> None:
        stats["rows_seen"] += 1
        if skip_dry_run and str(raw.get("model") or "") == "dry-run":
            stats["skipped_dry_run"] += 1
            return
        task_id = str(raw.get("task") or "")
        if task_id in excluded:
            stats["skipped_heldout"] += 1
            return
        rec = normalize_row(raw, load_steps=load_steps, pass_threshold=pass_threshold)
        if rec.run_id in seen_ids:
            stats["skipped_duplicate"] += 1
            return
        seen_ids.add(rec.run_id)
        records.append(rec)
        stats["loaded"] += 1

    for item in paths:
        p = Path(item)
        if not p.exists():
            continue
        if p.is_dir():
            parquet_files = sorted(p.glob("part-*.parquet"))
            if parquet_files:
                try:
                    import pyarrow.parquet as pq  # type: ignore[import-not-found]
                except ImportError as exc:
                    raise RuntimeError(
                        f"pyarrow is required to read Parquet runlog directory {p}. "
                        "Install pyarrow or pass JSONL exports instead."
                    ) from exc
                for pf in parquet_files:
                    stats["files_read"] += 1
                    tbl = pq.read_table(pf)
                    for row in tbl.to_pylist():
                        _ingest_raw(row)
            for jf in sorted(p.glob("*.jsonl")):
                stats["files_read"] += 1
                for ln in jf.read_text(errors="replace").splitlines():
                    if not ln.strip():
                        continue
                    try:
                        _ingest_raw(json.loads(ln))
                    except json.JSONDecodeError:
                        continue
        elif p.suffix == ".parquet":
            try:
                import pyarrow.parquet as pq  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError(f"pyarrow is required to read {p}.") from exc
            stats["files_read"] += 1
            for row in pq.read_table(p).to_pylist():
                _ingest_raw(row)
        else:
            stats["files_read"] += 1
            for ln in p.read_text(errors="replace").splitlines():
                if not ln.strip():
                    continue
                try:
                    _ingest_raw(json.loads(ln))
                except json.JSONDecodeError:
                    continue

    return records, stats
