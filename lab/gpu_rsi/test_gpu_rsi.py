#!/usr/bin/env python3
"""Zero-spend CPU verification suite for `lab/gpu_rsi/` (Stages R1-R4, Preflight, Leak Guard, Launcher).

Verifies:
  1. Strict preflight: 30/30 TRAIN_30 + 30/30 TEST_30 = 0.0% FN (both sound & task-agnostic),
     201 held-out hidden assertions, 150 train hidden assertions, zero train/test overlap.
  2. Stage R1 (`run_r1_sound_exec.py --mock`): all 5 arms, McNemar, paired bootstrap CI, Pool Oracle,
     and per-task JSONL checkpoint resume.
  3. Stage R2 (`run_r2_self_hpo.py --mock`): Gen 0 -> Gen 1 -> Gen 2 -> Gen 3 + `unsound_gen1`,
     zero hidden-test access during harvest, `recovery_weight=2.0`, Pool Oracle, Discovery Acceleration EPB.
  4. Stage R3 (`run_r3_level2.py --mock`): meta-train 0.0%-FN gate rejects overfit checker & promotes
     sound checkers, transfer evaluation on unseen algorithmic tasks, plus AppWorld trace audit.
  5. Stage R4 (`run_r4_world_model.py`): graceful skip when AppWorld runs absent, AND full `--mock`
     edit-grouped within-task CV gate (pooled vs within-task Spearman separation, cluster bootstrap CI,
     within-task permutation p, OOD/ID uncertainty ratio > 1.0).
  6. `summarize_rsi.py`: aggregates R1-R4 cleanly AND fail-closes on URLs, home paths, API keys,
     raw Python code, and rubric leak tokens.
  7. `bash -n lab/gpu_rsi/run_rsi_pod.sh`: shell syntax validation.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

GPU_RSI_DIR = Path(__file__).resolve().parent
REPO_DIR = GPU_RSI_DIR.parents[1]
if str(GPU_RSI_DIR) not in sys.path:
    sys.path.insert(0, str(GPU_RSI_DIR))

import run_r1_sound_exec as R1  # noqa: E402
import run_r2_self_hpo as R2  # noqa: E402
import run_r3_level2 as R3  # noqa: E402
import run_r4_world_model as R4  # noqa: E402
import sound_harness as SH  # noqa: E402
import summarize_rsi as SUM  # noqa: E402
import tasks_powered_100 as TP100  # noqa: E402


def test_preflight_zero_fn_and_disjointness() -> None:
    rep = SH.run_strict_preflight(check_train=True, check_test=True)
    sp = rep["splits"]
    assert sp["core_15_tasks"] == 15
    assert sp["ext_15_tasks"] == 15
    assert sp["test_30_tasks"] == 30
    assert sp["test_30_hidden_assertions"] == 201
    assert sp["train_30_tasks"] == 30
    assert sp["train_30_hidden_assertions"] == 150
    assert sp["id_overlap"] == 0
    assert sp["function_name_overlap"] == 0
    assert rep["train_30_sound_preflight"]["passed_tasks"] == 30
    assert rep["train_30_sound_preflight"]["false_negative_rate"] == 0.0
    assert rep["test_30_sound_preflight"]["passed_tasks"] == 30
    assert rep["test_30_sound_preflight"]["false_negative_rate"] == 0.0
    assert rep["test_30_task_agnostic_preflight"]["passed_tasks"] == 30
    assert rep["test_30_task_agnostic_preflight"]["false_negative_rate"] == 0.0


def test_r1_mock_and_resume(tmp_runs: Path) -> None:
    s1 = R1.run_r1(
        runs_dir=tmp_runs,
        model="mock-qwen3-32b",
        mock=True,
        max_tasks=10,
        n_bootstrap=500,
        verbose=False,
    )
    assert s1["stage"] == "R1_sound_exec_scaling"
    assert s1["n_tasks"] == 10
    assert set(s1["arms"].keys()) == set(R1.R1_ARMS)
    # In mock, sound_exec_mbr recovers slots 4..8+ while plain only solves 0..3 -> sound_exec_mbr > plain
    assert s1["arms"]["sound_exec_mbr"]["pass_at_1"] > s1["arms"]["plain"]["pass_at_1"]
    assert s1["arms"]["sound_exec_mbr"]["pass_at_1"] > s1["arms"]["sound_exec_task_agnostic"]["pass_at_1"]
    assert "sound_exec_mbr_vs_plain" in s1["pairwise_vs_sound_exec_mbr"]
    assert "mcnemar" in s1["pairwise_vs_sound_exec_mbr"]["sound_exec_mbr_vs_plain"]

    # Verify resumable checkpoint (re-running does not duplicate JSONL rows)
    s2 = R1.run_r1(
        runs_dir=tmp_runs,
        model="mock-qwen3-32b",
        mock=True,
        max_tasks=10,
        n_bootstrap=500,
        verbose=False,
    )
    assert s2["arms"]["sound_exec_mbr"]["pass_count"] == s1["arms"]["sound_exec_mbr"]["pass_count"]
    ckpt_lines = (tmp_runs / "rsi_pod" / "r1" / "plain.jsonl").read_text().splitlines()
    assert len(ckpt_lines) == 10


def test_r2_mock_compounding_and_epb(tmp_runs: Path) -> None:
    rep = R2.run_r2_all(
        runs_dir=tmp_runs,
        model_path="mock-local-model",
        base_served="mock-qwen3-32b",
        max_gen=3,
        mock=True,
        max_train_tasks=10,
        max_test_tasks=10,
        recovery_weight=2.0,
        verbose=False,
    )
    assert rep["stage"] == "R2_self_hpo_compounding"
    assert rep["generations_evaluated"] == ["gen0", "gen1", "gen2", "gen3", "unsound_gen1"]

    g0_plain = rep["generations"]["gen0"]["plain_1shot"]["pass_at_1"]
    g1_plain = rep["generations"]["gen1"]["plain_1shot"]["pass_at_1"]
    g2_plain = rep["generations"]["gen2"]["plain_1shot"]["pass_at_1"]
    g3_plain = rep["generations"]["gen3"]["plain_1shot"]["pass_at_1"]
    u1_plain = rep["generations"]["unsound_gen1"]["plain_1shot"]["pass_at_1"]

    # Gen 0 -> Gen 1 -> Gen 2 -> Gen 3 monotonic compounding and Gen 1 beats Unsound Gen 1
    assert g0_plain < g1_plain < g2_plain < g3_plain, (g0_plain, g1_plain, g2_plain, g3_plain)
    assert g1_plain > u1_plain, (g1_plain, u1_plain)

    # Discovery acceleration EPB speedup > 1.0 by Gen 3
    epb_speedup = rep["generations"]["gen3"]["discovery_acceleration"]["epb_speedup_vs_gen0_plain"]
    assert epb_speedup is not None and epb_speedup > 1.5, epb_speedup

    # Recovery wins captured with advantage weight 2.0 and zero leakage passed
    t1 = rep["generations"]["gen1"]["train_stats"]
    assert t1["zero_leakage_passed"] is True
    assert t1["recovery_weight"] == 2.0
    assert t1["n_recovery_wins"] >= 1
    assert t1["n_weighted_sft_rows"] > t1["n_accepted_pairs"]


def test_r3_mock_level2_and_appworld_audit(tmp_runs: Path) -> None:
    # Seed a small synthetic appworld/runs.jsonl so R3's optional AppWorld audit path is also verified
    aw_dir = tmp_runs / "appworld"
    aw_dir.mkdir(parents=True, exist_ok=True)
    aw_rows = [
        {"run_id": "aw1", "benchmark": "appworld", "task": "t1", "completed": True, "score": 1.0, "success": True, "steps": [{"step": 1, "code": "apis.supervisor.complete_task()", "output": "ok"}]},
        {"run_id": "aw2", "benchmark": "appworld", "task": "t2", "completed": True, "score": 1.0, "success": True, "steps": [{"step": 1, "code": "apis.supervisor.complete_task()", "output": "ok"}]},
        {"run_id": "aw3", "benchmark": "appworld", "task": "t3", "completed": True, "score": 0.0, "success": False, "error": "KeyError: 'token'", "steps": [{"step": 1, "code": "x['token']", "output": "Traceback (most recent call last):\nKeyError: 'token'"}]},
        {"run_id": "aw4", "benchmark": "appworld", "task": "t4", "completed": True, "score": 0.0, "success": False, "steps": [{"step": 1, "code": "f()", "output": "Exception: err"}, {"step": 2, "code": "f()", "output": "Exception: err"}, {"step": 3, "code": "f()", "output": "Exception: err"}]},
    ]
    (aw_dir / "runs.jsonl").write_text("\n".join(json.dumps(r) for r in aw_rows) + "\n", encoding="utf-8")

    rep = R3.run_r3(
        runs_dir=tmp_runs,
        model="mock-qwen3-32b",
        mock=True,
        max_transfer_tasks=5,
        n_bootstrap=500,
        verbose=False,
    )
    assert rep["stage"] == "R3_level2_sound_verifier_synthesis"
    mt = rep["meta_train"]
    assert mt["n_tasks"] == 20
    # Unsound overfit checker MUST be rejected at meta-train 0%-FN gate
    rej_names = {r["name"] for r in mt["rejected_checkers"]}
    assert "unsound_overfit_recon_round2_dict" in rej_names
    assert mt["n_promoted_zero_fn"] >= 3

    tr = rep["unseen_domain_transfer"]
    assert tr["domain"] == "algorithmic"
    assert tr["sound_verifier_fn_on_unseen_refs"] == 0
    assert tr["unsound_verifier_fn_on_unseen_refs"] > 0
    assert tr["arms"]["l2_sound_verifier"]["pass_at_1"] >= tr["arms"]["l2_prose_meta"]["pass_at_1"]
    assert tr["arms"]["l2_sound_verifier"]["pass_at_1"] >= tr["arms"]["l2_unsound_verifier"]["pass_at_1"]

    aw_aud = rep["appworld_g0_g3_verifier_audit"]
    assert aw_aud is not None and aw_aud["status"] == "completed"
    assert aw_aud["n_promoted"] >= 1


def test_r4_skip_and_mock_within_task_cv(tmp_runs: Path) -> None:
    # 1. Verify graceful skip when no G3 edit runs exist
    with tempfile.TemporaryDirectory(prefix="gpu_rsi_r4_empty_") as empty_td:
        skip_rep = R4.run_r4(runs_dir=Path(empty_td), mock=False)
        assert skip_rep["status"] == "skipped_no_appworld_runs"

    # 2. Verify full edit-grouped within-task CV gate in --mock mode
    rep = R4.run_r4(
        runs_dir=tmp_runs,
        backend="ridge_mlp",
        mock=True,
        n_members=5,
        folds=4,
        n_boot=300,
        n_perm=200,
    )
    assert rep["status"] == "completed"
    wt = rep["within_task_primary"]
    assert wt["within_task_spearman"] is not None and wt["within_task_spearman"] > 0.4, wt
    assert wt["cluster_bootstrap_ci95"][0] is not None and wt["cluster_bootstrap_ci95"][0] > 0.22, wt
    assert wt["within_task_perm_p"] is not None and wt["within_task_perm_p"] < 0.05, wt
    assert wt["gate_pass"] is True
    assert "confound_warning" in rep["pooled_diagnostic_confounded"]
    assert rep["calibration_and_uncertainty"]["ood_id_uncertainty_ratio"] > 1.0


def test_summarize_and_fail_closed_leak_guard(tmp_runs: Path) -> None:
    summary = SUM.build_safe_summary(tmp_runs)
    assert summary["leak_guard_passed"] is True
    assert summary["stages_present"] == ["r1", "r2", "r3", "r4"]

    # Negative tests: leak scanner MUST refuse every forbidden class
    leak_samples = [
        {"bad": "https://huggingface.co/Qwen/Qwen3-32B"},
        {"bad": "/Users/zachbot/lab_runs/secret.json"},
        {"bad": "sk-1234567890abcdef1234567890"},
        {"bad": "def reconcile_invoices(x):\n    return x"},
        {"bad": "opened RUBRICS.json for eval"},
        {"final_code": "x = 1"},
    ]
    for sample in leak_samples:
        viols = SUM.scan_summary_for_leaks(sample)
        assert viols, f"Leak guard FAILED to catch: {sample}"


def test_fresh70_and_disjoint_calibration() -> None:
    fresh = TP100.get_test_split("fresh70")
    t30 = TP100.get_test_split("test30")
    assert len(fresh) == 70
    assert sum(len(t.hidden_tests) for t in fresh) == 490
    assert {t.task_id for t in fresh}.isdisjoint({t.task_id for t in t30})
    assert {t.task_id for t in fresh}.isdisjoint({t.task_id for t in TP100.TRAIN_30})
    tbl = TP100.compute_split_mde_table()
    assert "fresh70" in tbl and tbl["fresh70"]["n_tasks"] == 70

    # Calibration overlap MUST raise ValueError
    try:
        R1._resolve_calib_tasks("test30", list(t30))
        raise AssertionError("Expected overlap ValueError for test30 vs test30")
    except ValueError as exc:
        assert "overlaps" in str(exc).lower()

    # Disjoint calibration (test30 calibrating fresh70, or train30 calibrating test30) succeeds
    assert len(R1._resolve_calib_tasks("test30", list(fresh))) == 30
    assert len(R2._resolve_calib_tasks("train30", list(fresh))) == 30


def test_shell_launcher_syntax() -> None:
    launcher = GPU_RSI_DIR / "run_rsi_pod.sh"
    assert launcher.is_file()
    subprocess.run(["bash", "-n", str(launcher)], check=True)


def main() -> int:
    test_preflight_zero_fn_and_disjointness()
    test_fresh70_and_disjoint_calibration()
    with tempfile.TemporaryDirectory(prefix="gpu_rsi_suite_") as td:
        runs = Path(td)
        test_r1_mock_and_resume(runs)
        test_r2_mock_compounding_and_epb(runs)
        test_r3_mock_level2_and_appworld_audit(runs)
        test_r4_skip_and_mock_within_task_cv(runs)
        test_summarize_and_fail_closed_leak_guard(runs)
    test_shell_launcher_syntax()
    print("ALL_GPU_RSI_POD_TESTS_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
