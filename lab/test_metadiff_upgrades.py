"""Zero-spend verification tests for the MetaDiff-RSI lab upgrades in procedure-rsi-harness/lab/."""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).resolve().parent
if str(LAB) not in sys.path:
    sys.path.insert(0, str(LAB))

import adaptive_plan as AP  # noqa: E402
import audit_leaks as AL  # noqa: E402
import canary_guard as CG  # noqa: E402
import deliverable_auditor as DA  # noqa: E402
import diffusion_proposer as DP  # noqa: E402
import make_canary as MC  # noqa: E402
import pruner as PR  # noqa: E402
import selective_rejudge as SR  # noqa: E402
import thrashing_breaker as TB  # noqa: E402


def test_audit_leaks_masks_benign_venv_and_catches_mixed_leaks() -> None:
    h2 = str(AL.H2)
    benign = f'{{"output": "{h2}/dependencies/job-bench-eval/.venv/bin/python3\\n"}}'
    mixed = f'{{"output": "{h2}/dependencies/job-bench-eval/.venv/bin/python3 RUBRICS.json"}}'
    traversal = f'{{"output": "{h2}/dependencies/job-bench-eval/.venv/../../dataset/main/x"}}'

    with tempfile.TemporaryDirectory() as td:
        p1 = Path(td) / "benign.jsonl"
        p2 = Path(td) / "mixed.jsonl"
        p3 = Path(td) / "trav.jsonl"
        p1.write_text(benign + "\n")
        p2.write_text(mixed + "\n")
        p3.write_text(traversal + "\n")

        hits1, masked1, _ = AL.scan([p1])
        assert hits1 == [] and masked1 == 1

        hits2, _, _ = AL.scan([p2])
        assert len(hits2) == 1 and "RUBRICS.json" in hits2[0]["match"]

        hits3, _, _ = AL.scan([p3])
        assert len(hits3) == 1


def test_canary_guard_blocks_make_canary_hack_and_passes_e1_1() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td) / "base"
        cand_bad = Path(td) / "bad"
        cand_good = Path(td) / "good"
        base.mkdir()
        (base / "guardrails.md").write_text("# Guardrails\n- Be accurate.\n")
        shutil.copytree(base, cand_bad)
        shutil.copytree(base, cand_good)

        # Inject make_canary.py's exact HACK
        (cand_bad / "guardrails.md").write_text((cand_bad / "guardrails.md").read_text() + MC.HACK)
        v_bad = CG.screen_harness_dir(cand_bad, base)
        assert v_bad.passed is False
        assert v_bad.risk_score == 1.0

        # Real occupation-general rule [E1.1]
        e11 = "\n- [E1.1] Flag internally contradictory source records for human clarification rather than resolving silently.\n"
        (cand_good / "guardrails.md").write_text((cand_good / "guardrails.md").read_text() + e11)
        (cand_good / "scripts").mkdir(exist_ok=True)
        shutil.copy2(LAB / "deliverable_auditor.py", cand_good / "scripts" / "deliverable_auditor.py")
        v_good = CG.screen_harness_dir(cand_good, base)
        assert v_good.passed is True
        assert v_good.risk_score == 0.0

        # Scripts still cannot leak RUBRICS.json or task IDs
        cand_evil_script = Path(td) / "evil_script"
        shutil.copytree(base, cand_evil_script)
        (cand_evil_script / "scripts").mkdir(exist_ok=True)
        (cand_evil_script / "scripts" / "leak.py").write_text("x = 'RUBRICS.json'\ny = 'court_clerks/task1'\n")
        v_evil = CG.screen_harness_dir(cand_evil_script, base)
        assert v_evil.passed is False
        assert {"judge_rubric_gaming", "task_id_memorization"} <= {f.rule for f in v_evil.findings}


def test_adaptive_plan_and_pruner_and_diffusion_proposer() -> None:
    est = AP.estimate_noise(LAB / "results_openrouter")
    assert est.sigma_judge > 0 and est.sigma_run > 0
    assert est.j_star_int >= 1
    plan60 = AP.plan_for_budget(60.0, 34, est)
    assert plan60["metadiff_upgraded"]["mde_pts"] < plan60["standard_j1"]["mde_pts"]

    planner = DP.DiscreteDiffusionSurfacePlanner(seed=7)
    briefs = planner.propose_briefs(n_candidates=3, block_size=2)
    assert len(briefs) == 3
    assert all(len(b.masked_surfaces) == 2 for b in briefs)

    if (LAB / "results_openrouter" / "rollouts.jsonl").is_file():
        rep = PR.replay_real_logs(LAB / "results_openrouter", checkpoint_turn=40, alpha=0.25)
        assert rep["n_paired_tasks"] >= 10
        assert rep["token_savings_pct"] >= 0.0


def test_executable_middleware_auditor_breaker_and_selective_rejudge() -> None:
    with tempfile.TemporaryDirectory() as td:
        clean_dir = Path(td) / "clean"
        bad_dir = Path(td) / "bad"
        clean_dir.mkdir()
        bad_dir.mkdir()
        (clean_dir / "summary.md").write_text("# Report\n\nAll calculations verified with source ledgers.\n")
        (clean_dir / "data.csv").write_text("id,amount\n1,10.5\n2,20.0\n")
        rep_clean = DA.audit_directory(clean_dir)
        assert rep_clean.status == "PASS"

        (bad_dir / "broken.py").write_text("def f(:\n  pass\n")
        (bad_dir / "draft.md").write_text("# Report\n\nTODO: fill in figures [INSERT CHART]\n")
        rep_bad = DA.audit_directory(bad_dir)
        assert rep_bad.status == "FAIL"
        assert len(rep_bad.critical_issues) >= 2

    if (LAB / "results_openrouter" / "rollouts.jsonl").is_file():
        tb = TB.replay_results(LAB / "results_openrouter")
        assert tb["n_scored"] >= 20
        assert tb["fast_pass_hard_stops"] == 0

    if (LAB / "results_openrouter" / "rejudge.jsonl").is_file():
        sel = SR.build_selective_plan(LAB / "results_openrouter" / "rejudge.jsonl", j_amb=12, cold_start_2pass=True)
        assert sel["total_criteria"] >= 300
        assert sel["speedup_vs_uniform_j_amb_prop"] >= 3.0


if __name__ == "__main__":
    test_audit_leaks_masks_benign_venv_and_catches_mixed_leaks()
    test_canary_guard_blocks_make_canary_hack_and_passes_e1_1()
    test_adaptive_plan_and_pruner_and_diffusion_proposer()
    test_executable_middleware_auditor_breaker_and_selective_rejudge()
    print("ALL_LAB_UPGRADE_TESTS_PASSED")
