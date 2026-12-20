#!/usr/bin/env python3
"""Zero-spend CPU verification suite for the Powered `n=100` 8-GPU Pod Lockbox.

Verifies:
  1. `len(TEST_100) == 100` (`CORE_15` + `EXT_15` + `POWERED_70`), >= 650 hidden assertions
     (691 exact), 7 distinct families x 10 tasks, 6-8 hidden assertions per new task, `forbid_eval=True`
     on all 10 safe expression/rule tasks.
  2. Strict disjointness: 0 overlap in `task_id` and `function_name` vs `TRAIN_30` AND vs
     `meta-rsi-harness/research/rlvr_grpo_mlx/frontier_curriculum.py`.
  3. Strict 100/100 (0.0% FN) preflight: all 100 reference solutions pass hidden tests,
     `sound_harness.run_sound_checks()`, AND `sound_harness.run_task_agnostic_checks()`.
  4. Exact paired MDE calculations (`estimate_paired_mde`, `compute_split_mde_table`) across
     `n=15, 30, 100` and `run_sd = 0.15, 0.25, 0.35`, plus empirical base-repeat sigma estimation.
  5. End-to-end `--test-split powered100 --mock` smoke tests for R1 (`run_r1_sound_exec.py`),
     R2 (`run_r2_self_hpo.py`), and R5 (`train_appworld_grpo.py --env code_bundle --test-split powered100`),
     plus fail-closed leak guard (`summarize_rsi.py`) and `bash -n lab/gpu_rsi/run_rsi_pod.sh`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

GPU_RSI_DIR = Path(__file__).resolve().parent
LAB_DIR = GPU_RSI_DIR.parent
SAGEMAKER_DIR = LAB_DIR / "sagemaker"
for _p in (str(GPU_RSI_DIR), str(SAGEMAKER_DIR), str(LAB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import sound_harness as SH  # noqa: E402
import summarize_rsi as SUM  # noqa: E402
import tasks_bundle as TB  # noqa: E402
import tasks_powered_100 as P100  # noqa: E402


def test_split_structure_and_disjointness() -> None:
    assert len(P100.TEST_100) == 100
    assert len(P100.POWERED_70) == 70
    assert len(P100.get_test_split("core15")) == 15
    assert len(P100.get_test_split("test30")) == 30
    assert len(P100.get_test_split("fresh70")) == 70
    assert len(P100.get_test_split("powered100")) == 100

    total_hidden = sum(len(t.hidden_tests) for t in P100.TEST_100)
    assert total_hidden >= 650, f"Expected >= 650 hidden assertions, got {total_hidden}"

    # Verify 7 families x 10 tasks and 6-8 hidden assertions per new task
    for fam in P100.POWERED_FAMILY_NAMES:
        fam_tasks = [t for t in P100.POWERED_70 if t.task_id.startswith(f"p100_{fam}_")]
        assert len(fam_tasks) == 10, f"Family {fam} expected 10 tasks, got {len(fam_tasks)}"
        for t in fam_tasks:
            assert 6 <= len(t.hidden_tests) <= 8, (t.task_id, len(t.hidden_tests))
            assert len(t.public_examples) >= 2, (t.task_id, len(t.public_examples))
            if fam == "rules":
                assert t.forbid_eval is True, f"{t.task_id} must set forbid_eval=True"

    disj = P100.assert_powered_100_disjointness()
    assert disj["test_100_tasks"] == 100
    assert disj["train_test_id_overlap"] == 0
    assert disj["train_test_fn_overlap"] == 0
    assert disj["frontier_id_overlap"] == 0
    assert disj["frontier_fn_overlap"] == 0


def test_preflight_100_of_100_zero_fn() -> None:
    # 1. All 100 reference solutions pass hidden_tests in isolated `python -I` subprocess
    for t in P100.TEST_100:
        res = TB.evaluate_code_in_subprocess(
            t.reference_solution,
            t.hidden_tests,
            forbid_eval=t.forbid_eval,
            timeout_s=5.0,
        )
        assert res.all_passed, f"{t.task_id} failed hidden_tests: {res.global_error}"

    # 2. All 100 reference solutions pass run_sound_checks + run_task_agnostic_checks (0.0% FN)
    pre = SH.run_strict_preflight(check_train=False, check_test=True, test_split="powered100")
    assert pre["test_sound_preflight"]["total_tasks"] == 100
    assert pre["test_sound_preflight"]["passed_tasks"] == 100
    assert pre["test_sound_preflight"]["false_negative_rate"] == 0.0
    assert pre["test_task_agnostic_preflight"]["total_tasks"] == 100
    assert pre["test_task_agnostic_preflight"]["passed_tasks"] == 100
    assert pre["test_task_agnostic_preflight"]["false_negative_rate"] == 0.0


def test_paired_mde_and_base_repeats() -> None:
    tbl = P100.compute_split_mde_table(run_sds=(0.15, 0.25, 0.35), seeds_per_task=1)
    assert tbl["core15"]["mcnemar_b0_min_pp"] == 40.0
    assert tbl["test30"]["mcnemar_b0_min_pp"] == 20.0
    assert tbl["powered100"]["mcnemar_b0_min_pp"] == 6.0

    for sd_k in ("sd_0.15", "sd_0.25", "sd_0.35"):
        m15 = tbl["core15"]["mde_by_run_sd"][sd_k]
        m30 = tbl["test30"]["mde_by_run_sd"][sd_k]
        m100 = tbl["powered100"]["mde_by_run_sd"][sd_k]
        assert m100 < m30 < m15, (sd_k, m15, m30, m100)
        assert tbl["powered100"]["reduction_vs_core15"][sd_k] > 0.60
        assert tbl["powered100"]["reduction_vs_test30"][sd_k] > 0.45

    # Empirical base repeat sigma estimation check:
    # 5 tasks x 2 repeats where 1 task flips (0 vs 1): within-task SS = 0.5, dof = 5 -> sigma = sqrt(0.1) ~= 0.3162
    est = P100.estimate_paired_mde(
        100,
        base_repeat_scores=[[1.0, 1.0], [0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]],
        seeds_per_task=1,
    )
    assert est["measured_base_repeats"]["cells_with_repeats"] == 5
    assert est["measured_base_repeats"]["dof"] == 5
    assert abs(est["measured_base_repeats"]["sigma_run"] - 0.3162) < 1e-3
    assert est["mde"] > 0.0


def test_powered100_cli_mock_smoke_and_leak_guard() -> None:
    with tempfile.TemporaryDirectory(prefix="p100_smoke_") as td:
        rd = Path(td)

        # 1. Stage R1 CLI `--test-split powered100 --mock` across all 100 tasks (plain arm) + MDE check
        p_r1 = subprocess.run(
            [
                sys.executable,
                str(GPU_RSI_DIR / "run_r1_sound_exec.py"),
                "--runs-dir",
                str(rd),
                "--test-split",
                "powered100",
                "--arms",
                "plain",
                "prose_guardrails",
                "--mde-repeat-tasks",
                "5",
                "--mock",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        r1_sum = json.loads(p_r1.stdout)
        assert r1_sum["test_split"] == "powered100"
        assert r1_sum["n_tasks"] == 100
        assert r1_sum["total_hidden_assertions"] == 691
        assert r1_sum["arms"]["plain"]["n_tasks"] == 100
        assert r1_sum["core_15_subset"]["plain"]["n_tasks"] == 15
        assert r1_sum["test_30_subset"]["plain"]["n_tasks"] == 30
        assert r1_sum["fresh_70_subset"]["plain"]["n_tasks"] == 70
        assert r1_sum["pre_run_mde"]["calibration_split"] == "train30"
        assert r1_sum["pre_run_mde"]["calibration_disjoint_from_eval"] is True
        assert r1_sum["pre_run_mde"]["n_tasks_total"] == 100
        assert r1_sum["pre_run_mde"]["pass_at_1_mde"]["measured_base_repeats"]["cells_with_repeats"] == 5

        # 2. Stage R2 CLI `--test-split powered100 --mock` (gen0->gen1 smoke on powered100 slice)
        p_r2 = subprocess.run(
            [
                sys.executable,
                str(GPU_RSI_DIR / "run_r2_self_hpo.py"),
                "--phase",
                "all",
                "--runs-dir",
                str(rd),
                "--test-split",
                "powered100",
                "--max-gen",
                "1",
                "--max-train-tasks",
                "5",
                "--max-test-tasks",
                "40",
                "--mde-repeat-tasks",
                "5",
                "--mock",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        r2_sum = json.loads(p_r2.stdout)
        assert r2_sum["test_split"] == "powered100"
        assert r2_sum["generations"]["gen0"]["plain_1shot"]["n_tasks"] == 40
        assert r2_sum["generations"]["gen1"]["plain_1shot"]["pass_at_1"] > r2_sum["generations"]["gen0"]["plain_1shot"]["pass_at_1"]
        assert r2_sum["pre_run_mde"]["n_tasks_total"] == 40

        # 3. Stage R5 CLI `--env code_bundle --test-split powered100 --backend dry_run` (all 100 tasks!)
        p_r5 = subprocess.run(
            [
                sys.executable,
                str(SAGEMAKER_DIR / "train_appworld_grpo.py"),
                "--env",
                "code_bundle",
                "--backend",
                "dry_run",
                "--test-split",
                "powered100",
                "--runs-dir",
                str(rd),
                "--group-size",
                "4",
                "--max-turns",
                "1",
                "--max-train-tasks",
                "3",
                "--eval-seeds",
                "100",
                "--n-bootstrap",
                "500",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        r5_sum = json.loads(p_r5.stdout)
        assert r5_sum["config"]["test_split"] == "powered100"
        assert r5_sum["config"]["max_eval_tasks"] == 100
        assert r5_sum["eval_2x2"]["arms"]["base"]["n_tasks"] == 100
        assert r5_sum["eval_2x2"]["primary_rl_minus_base"]["pass_at_1_bootstrap_ci"]["mean_diff"] > 0.0

        # 4. Fail-closed leak guard on unified R1+R2+R5 summary
        unified = SUM.build_safe_summary(rd)
        assert unified["leak_guard_passed"] is True
        assert unified["R1_sound_exec_scaling"]["test_split"] == "powered100"
        assert unified["R2_self_hpo_compounding"]["test_split"] == "powered100"
        assert unified["R5_t4_verifiable_grpo"]["config"]["test_split"] == "powered100"


def test_launcher_shell_syntax_and_test_split_wiring() -> None:
    launcher = GPU_RSI_DIR / "run_rsi_pod.sh"
    subprocess.run(["bash", "-n", str(launcher)], check=True)
    text = launcher.read_text(encoding="utf-8")
    for token in (
        'TEST_SPLIT="${TEST_SPLIT:-fresh70}"',
        'CALIB_SPLIT="${CALIB_SPLIT:-train30}"',
        '--test-split "$TEST_SPLIT"',
        '--calib-split "$CALIB_SPLIT"',
        "RSI_MODEL_REVISION",
        "test_split='${TEST_SPLIT}'",
    ):
        assert token in text, f"Expected token {token!r} in run_rsi_pod.sh"


def main() -> int:
    test_split_structure_and_disjointness()
    test_preflight_100_of_100_zero_fn()
    test_paired_mde_and_base_repeats()
    test_powered100_cli_mock_smoke_and_leak_guard()
    test_launcher_shell_syntax_and_test_split_wiring()
    print("ALL_POWERED_100_TESTS_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
