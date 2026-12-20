#!/usr/bin/env python3
"""Aggregate Stage R1-R5 summaries into ONE pasteable safe JSON with a fail-closed leak scanner.

Reads `$LAB_RUNS_DIR/rsi_pod/r{1,2,3,4,5}_summary.json` and writes
`$LAB_RUNS_DIR/rsi_pod/rsi_pod_summary.json` ONLY IF the serialized JSON passes a strict
fail-closed leak scan (zero URLs, zero home/filesystem paths, zero API keys/tokens, zero raw
code blocks or function definitions, zero task/rubric text).

Usage:
    python3 lab/gpu_rsi/summarize_rsi.py
    python3 lab/gpu_rsi/summarize_rsi.py --runs-dir ~/lab_runs --out ~/lab_runs/rsi_pod/rsi_pod_summary.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

# Fail-closed leak patterns: ANY match refuses output and exits non-zero.
LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url", re.compile(r"https?://|hf\.co/|huggingface\.co", re.I)),
    ("home_or_abs_path", re.compile(r"(?:/Users/|/home/|/root/|/opt/ml/|/tmp/|C:\\\\Users\\\\)", re.I)),
    (
        "secret_or_key",
        re.compile(
            r"(?:sk-[A-Za-z0-9]{16,}|hf_[A-Za-z0-9]{12,}|AKIA[0-9A-Z]{16}|"
            r"ghp_[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._-]{8,}|api[_-]?key\s*[:=])",
            re.I,
        ),
    ),
    ("raw_code", re.compile(r"```|\bdef\s+[a-zA-Z_][a-zA-Z0-9_]*\s*\(|\bimport\s+[a-zA-Z_]", re.M)),
    (
        "rubric_or_task_text",
        re.compile(
            r"RUBRICS\.json|judge\.py|reference_solution|hidden_tests|public_spec|"
            r"Write a pure-Python function|Requirements Verification",
            re.I,
        ),
    ),
)

MAX_STRING_VALUE_LEN = 240


def scan_summary_for_leaks(obj: Any) -> list[str]:
    """Fail-closed recursive + full-text leak scanner for paste-back JSON."""
    violations: list[str] = []

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                ks = str(k)
                if ks in ("final_code", "code", "prompt", "instruction", "edit_diff", "raw_text", "deliverables"):
                    violations.append(f"forbidden_key:{path}.{ks}")
                _walk(v, f"{path}.{ks}")
        elif isinstance(node, list):
            for i, item in enumerate(node):
                _walk(item, f"{path}[{i}]")
        elif isinstance(node, str):
            if len(node) > MAX_STRING_VALUE_LEN:
                violations.append(f"overlong_string:{path}(len={len(node)})")
            for name, pat in LEAK_PATTERNS:
                if pat.search(node):
                    violations.append(f"{name}:{path}")

    _walk(obj, "$")
    serialized = json.dumps(obj, ensure_ascii=True)
    for name, pat in LEAK_PATTERNS:
        if pat.search(serialized) and not any(v.startswith(f"{name}:") for v in violations):
            violations.append(f"{name}:$raw")
    return sorted(set(violations))


def _load_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _compact_r1(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    return {
        "mode": raw.get("mode"),
        "model": raw.get("model"),
        "no_think": raw.get("no_think"),
        "test_split": raw.get("test_split"),
        "n_tasks": raw.get("n_tasks"),
        "total_hidden_assertions": raw.get("total_hidden_assertions"),
        "elapsed_secs": raw.get("elapsed_secs"),
        "pre_run_mde": raw.get("pre_run_mde"),
        "preflight": raw.get("preflight"),
        "arms": raw.get("arms"),
        "core_15_subset": raw.get("core_15_subset"),
        "test_30_subset": raw.get("test_30_subset"),
        "pairwise_vs_sound_exec_mbr": raw.get("pairwise_vs_sound_exec_mbr"),
        "pairwise_vs_plain": raw.get("pairwise_vs_plain"),
    }


def _compact_r2(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    gens_clean: dict[str, Any] = {}
    for lbl, gdata in (raw.get("generations") or {}).items():
        ts = gdata.get("train_stats")
        if isinstance(ts, dict):
            ts_clean = {k: v for k, v in ts.items() if k not in ("adapter_dir", "dataset_path", "checkpoint_dir")}
        else:
            ts_clean = ts
        gens_clean[lbl] = {
            "plain_1shot": gdata.get("plain_1shot"),
            "sound_exec": gdata.get("sound_exec"),
            "discovery_acceleration": gdata.get("discovery_acceleration"),
            "train_stats": ts_clean,
        }
    return {
        "mode": raw.get("mode"),
        "base_model_served": raw.get("base_model_served"),
        "test_split": raw.get("test_split"),
        "pre_run_mde": raw.get("pre_run_mde"),
        "generations_evaluated": raw.get("generations_evaluated"),
        "gen0_pool_oracle_ceiling": raw.get("gen0_pool_oracle_ceiling"),
        "best_plain_pass_at_1": raw.get("best_plain_pass_at_1"),
        "best_sound_exec_pass_at_1": raw.get("best_sound_exec_pass_at_1"),
        "broke_gen0_pool_oracle": raw.get("broke_gen0_pool_oracle"),
        "generations": gens_clean,
        "comparisons": raw.get("comparisons"),
    }


def _compact_r3(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    return {
        "mode": raw.get("mode"),
        "model": raw.get("model"),
        "elapsed_secs": raw.get("elapsed_secs"),
        "meta_train": raw.get("meta_train"),
        "unseen_domain_transfer": raw.get("unseen_domain_transfer"),
        "appworld_g0_g3_verifier_audit": raw.get("appworld_g0_g3_verifier_audit"),
    }


def _compact_r4(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    return {
        "status": raw.get("status"),
        "mode": raw.get("mode"),
        "backend": raw.get("backend"),
        "note": raw.get("note"),
        "elapsed_secs": raw.get("elapsed_secs"),
        "dataset_meta": raw.get("dataset_meta"),
        "cv_folds": raw.get("cv_folds"),
        "reference_gate_threshold": raw.get("reference_gate_threshold"),
        "within_task_primary": raw.get("within_task_primary"),
        "pooled_diagnostic_confounded": raw.get("pooled_diagnostic_confounded"),
        "calibration_and_uncertainty": raw.get("calibration_and_uncertainty"),
    }


def _compact_r5(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    return {
        "stage": raw.get("stage"),
        "status": raw.get("status"),
        "mode": raw.get("mode"),
        "env": raw.get("env"),
        "backend": raw.get("backend"),
        "served_model": raw.get("served_model"),
        "elapsed_secs": raw.get("elapsed_secs"),
        "config": raw.get("config"),
        "training_telemetry": raw.get("training_telemetry"),
        "eval_2x2": raw.get("eval_2x2"),
    }


def build_safe_summary(runs_dir: Path) -> dict[str, Any]:
    """Assemble and leak-scan the unified R1-R5 paste-back JSON."""
    rsi_dir = runs_dir / "rsi_pod"
    payload: dict[str, Any] = {
        "schema_version": "gpu_rsi_pod_v2",
        "stages_present": [],
        "R1_sound_exec_scaling": _compact_r1(_load_json_if_exists(rsi_dir / "r1_summary.json")),
        "R2_self_hpo_compounding": _compact_r2(_load_json_if_exists(rsi_dir / "r2_summary.json")),
        "R3_level2_sound_verifier": _compact_r3(_load_json_if_exists(rsi_dir / "r3_summary.json")),
        "R4_world_model_within_task_cv": _compact_r4(_load_json_if_exists(rsi_dir / "r4_summary.json")),
        "R5_t4_verifiable_grpo": _compact_r5(_load_json_if_exists(rsi_dir / "r5_summary.json")),
    }
    for key, short in (
        ("R1_sound_exec_scaling", "r1"),
        ("R2_self_hpo_compounding", "r2"),
        ("R3_level2_sound_verifier", "r3"),
        ("R4_world_model_within_task_cv", "r4"),
        ("R5_t4_verifiable_grpo", "r5"),
    ):
        if payload[key] is not None:
            payload["stages_present"].append(short)

    violations = scan_summary_for_leaks(payload)
    if violations:
        raise RuntimeError(f"FAIL-CLOSED LEAK GUARD REFUSED OUTPUT: {violations}")
    payload["leak_guard_passed"] = True
    return payload


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", default=os.environ.get("LAB_RUNS_DIR", str(Path.home() / "lab_runs")))
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    rd = Path(a.runs_dir).expanduser()
    try:
        summary = build_safe_summary(rd)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    text = json.dumps(summary, indent=1, ensure_ascii=True)
    out_path = Path(a.out).expanduser() if a.out else (rd / "rsi_pod" / "rsi_pod_summary.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
