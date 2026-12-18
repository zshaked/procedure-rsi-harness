#!/usr/bin/env python3
"""Stage R1 — Powered n=30 / 201-Assertion Sound-Verifier Scaling & Ablations on SageMaker GPU Pod.

Runs 5 compute-matched arms on `CORE_15 + EXT_15` (n=30, 201 hidden assertions) with
resumable per-task JSONL checkpoints under `$LAB_RUNS_DIR/rsi_pod/r1/`:
  1. `plain`                    (1-shot, T=0.0)
  2. `prose_guardrails`         (1-shot, T=0.0, Harness^2 / ACE prose guardrails)
  3. `best_of_k`                (k=4, T=0.5, compute-matched public_examples-only baseline)
  4. `sound_exec_task_agnostic` (<=4 calls, task-agnostic invariants + MBR, NO public_examples)
  5. `sound_exec_mbr`           (<=4 calls, 100%-sound checks + Clean-Slate Anti-Anchoring + MBR)

Outputs strictly sanitized numeric summary (Pass@1 primary, exact McNemar + 10k paired
bootstrap 95% CI, Pool Oracle ceiling, secondary Assertion Score) to
`$LAB_RUNS_DIR/rsi_pod/r1_summary.json`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

GPU_RSI_DIR = Path(__file__).resolve().parent
if str(GPU_RSI_DIR) not in sys.path:
    sys.path.insert(0, str(GPU_RSI_DIR))

from sound_harness import (  # noqa: E402
    ArmRunResult,
    MockPodClient,
    PodLLMClient,
    VLLMClient,
    arm_result_from_checkpoint_row,
    arm_result_to_checkpoint_row,
    compute_pairwise_vs_focal,
    default_no_think,
    run_best_of_k_arm,
    run_plain_arm,
    run_prose_guardrails_arm,
    run_sound_exec_mbr_arm,
    run_sound_exec_task_agnostic_arm,
    run_strict_preflight,
    summarize_arm_results,
)
from tasks_bundle import CORE_15, TEST_30, BenchmarkTask  # noqa: E402

R1_ARMS: tuple[str, ...] = (
    "plain",
    "prose_guardrails",
    "best_of_k",
    "sound_exec_task_agnostic",
    "sound_exec_mbr",
)


def _load_arm_checkpoint(ckpt_path: Path) -> dict[str, ArmRunResult]:
    done: dict[str, ArmRunResult] = {}
    if not ckpt_path.is_file():
        return done
    for ln in ckpt_path.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            row = json.loads(ln)
            res = arm_result_from_checkpoint_row(row)
            done[res.task_id] = res
        except Exception:
            continue
    return done


def _append_checkpoint(ckpt_path: Path, res: ArmRunResult) -> None:
    ckpt_path.parent.mkdir(parents=True, exist_ok=True)
    with ckpt_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(arm_result_to_checkpoint_row(res), ensure_ascii=True) + "\n")


def _run_one_task(
    client: PodLLMClient,
    arm_name: str,
    task: BenchmarkTask,
    *,
    model: str,
    max_tokens: int,
) -> ArmRunResult:
    if arm_name == "plain":
        return run_plain_arm(client, task, model=model, arm_name="plain", temperature=0.0, max_tokens=max_tokens)
    if arm_name == "prose_guardrails":
        return run_prose_guardrails_arm(
            client, task, model=model, arm_name="prose_guardrails", temperature=0.0, max_tokens=max_tokens
        )
    if arm_name == "best_of_k":
        return run_best_of_k_arm(
            client, task, model=model, k=4, arm_name="best_of_k", temperature=0.5, max_tokens=max_tokens
        )
    if arm_name == "sound_exec_task_agnostic":
        return run_sound_exec_task_agnostic_arm(
            client,
            task,
            model=model,
            initial_samples=2,
            max_repair_calls=2,
            arm_name="sound_exec_task_agnostic",
            max_tokens=max_tokens,
        )
    if arm_name == "sound_exec_mbr":
        res, _ = run_sound_exec_mbr_arm(
            client,
            task,
            model=model,
            initial_samples=2,
            max_repair_calls=2,
            arm_name="sound_exec_mbr",
            max_tokens=max_tokens,
        )
        return res
    raise ValueError(f"Unknown R1 arm: {arm_name}")


def run_r1(
    *,
    runs_dir: Path,
    model: str,
    arms: list[str] | tuple[str, ...] = R1_ARMS,
    mock: bool = False,
    port: int = 8766,
    base_url: str | None = None,
    no_think: bool = True,
    max_tasks: int = 30,
    max_tokens: int = 1536,
    reset: bool = False,
    n_bootstrap: int = 10000,
    verbose: bool = True,
) -> dict[str, Any]:
    """Run Stage R1 across selected arms with per-task resumable JSONL checkpointing."""
    t0 = time.perf_counter()
    preflight = run_strict_preflight(check_train=False, check_test=True)

    tasks = list(TEST_30[:max_tasks])
    r1_dir = runs_dir / "rsi_pod" / "r1"
    r1_dir.mkdir(parents=True, exist_ok=True)

    client: PodLLMClient
    if mock:
        client = MockPodClient(tasks)
    else:
        client = VLLMClient(base_url=base_url, port=port, default_model=model, no_think=no_think)

    results_by_arm: dict[str, list[ArmRunResult]] = {}

    for arm in arms:
        ckpt_path = r1_dir / f"{arm}.jsonl"
        if reset and ckpt_path.is_file():
            ckpt_path.unlink()
        done_map = _load_arm_checkpoint(ckpt_path)
        arm_rows: list[ArmRunResult] = []
        for idx, task in enumerate(tasks, start=1):
            if task.task_id in done_map:
                res = done_map[task.task_id]
            else:
                res = _run_one_task(client, arm, task, model=model, max_tokens=max_tokens)
                _append_checkpoint(ckpt_path, res)
            arm_rows.append(res)
            if verbose:
                tag = "PASS" if res.hidden_passed else "FAIL"
                ora = "ORACLE_OK" if res.pool_oracle_passed else "ORACLE_NO"
                print(
                    f"[R1:{arm}] {idx:02d}/{len(tasks)} {task.task_id} -> {tag} "
                    f"({res.hidden_passed_count}/{res.hidden_total_count}, {ora}, calls={res.llm_calls})",
                    flush=True,
                )
        results_by_arm[arm] = arm_rows

    arm_summaries = {arm: summarize_arm_results(rows) for arm, rows in results_by_arm.items()}

    # Subset summary for CORE_15 (for direct comparison against prior 4B/14B runs)
    core_ids = {t.task_id for t in CORE_15}
    core_subset: dict[str, Any] = {}
    for arm, rows in results_by_arm.items():
        crows = [r for r in rows if r.task_id in core_ids]
        if crows:
            s = summarize_arm_results(crows)
            core_subset[arm] = {
                "n_tasks": s["n_tasks"],
                "pass_count": s["pass_count"],
                "pass_at_1": s["pass_at_1"],
                "pool_oracle_rate": s["pool_oracle_rate"],
                "mean_assertion_score": s["mean_assertion_score"],
            }

    summary: dict[str, Any] = {
        "stage": "R1_sound_exec_scaling",
        "mode": "mock" if mock else "live",
        "model": model,
        "no_think": bool(no_think),
        "n_tasks": len(tasks),
        "total_hidden_assertions": sum(len(t.hidden_tests) for t in tasks),
        "elapsed_secs": round(time.perf_counter() - t0, 2),
        "preflight": {
            "test_30_sound_fn_rate": preflight["test_30_sound_preflight"]["false_negative_rate"],
            "test_30_agnostic_fn_rate": preflight["test_30_task_agnostic_preflight"]["false_negative_rate"],
            "train_test_overlap": preflight["splits"]["id_overlap"],
        },
        "arms": arm_summaries,
        "core_15_subset": core_subset,
        "pairwise_vs_sound_exec_mbr": compute_pairwise_vs_focal(
            results_by_arm, focal_arm="sound_exec_mbr", n_resamples=n_bootstrap
        ),
        "pairwise_vs_plain": compute_pairwise_vs_focal(
            results_by_arm, focal_arm="plain", n_resamples=n_bootstrap
        ),
    }

    out_path = runs_dir / "rsi_pod" / "r1_summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", default=os.environ.get("LAB_RUNS_DIR", str(Path.home() / "lab_runs")))
    ap.add_argument("--model", default=os.environ.get("SERVED_NAME", "qwen3-rsi"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8766")))
    ap.add_argument("--base-url", default=os.environ.get("LAB_PROXY_URL", ""))
    ap.add_argument("--arms", nargs="+", default=list(R1_ARMS), choices=list(R1_ARMS))
    ap.add_argument("--max-tasks", type=int, default=30)
    ap.add_argument("--max-tokens", type=int, default=1536)
    ap.add_argument("--no-think", dest="no_think", action="store_true", default=default_no_think())
    ap.add_argument("--think", dest="no_think", action="store_false")
    ap.add_argument("--reset", action="store_true", help="Clear existing R1 checkpoints before running.")
    ap.add_argument("--mock", action="store_true", help="Zero-GPU deterministic CPU mock run.")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    summary = run_r1(
        runs_dir=Path(a.runs_dir).expanduser(),
        model=a.model,
        arms=a.arms,
        mock=a.mock,
        port=a.port,
        base_url=a.base_url or None,
        no_think=a.no_think,
        max_tasks=a.max_tasks,
        max_tokens=a.max_tokens,
        reset=a.reset,
        n_bootstrap=2000 if a.mock else 10000,
        verbose=not a.quiet,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
