"""Comprehensive unit & integration tests for Phase 1 v2 WorkBuddy-Bench evaluation."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from phase1_harness_eval.adapters.upstream import (
    Harness2WorkBuddyAdapter,
    MetaHarnessCandidateRecord,
    MetaHarnessWorkBuddyController,
)
from phase1_harness_eval.audit import (
    BootstrapComparisonRow,
    Gate1ReproductionResult,
    compute_base_noise_floor,
    compute_cohens_kappa,
    compute_comparative_bootstrap_table,
    evaluate_gate1_reproduction,
    evaluate_gate2_comparative,
    export_blinded_audit_pack,
    verify_pinned_invariants,
)
from phase1_harness_eval.cli import main as cli_main
from phase1_harness_eval.docker_check import run_docker_preflight_check
from phase1_harness_eval.ledger import (
    BudgetCapExceededError,
    BudgetTracker,
    estimate_sweep_cost_table,
    summarize_per_track_pareto,
)
from phase1_harness_eval.models import (
    ArmName,
    FailureCluster,
    HarnessLever,
    RegimeName,
    SplitType,
    TaskRollout,
    TokenLedger,
)
from phase1_harness_eval.splits import build_workbuddy_v2_catalog_manifest


class Phase1V2Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg_path = Path(__file__).resolve().parents[1] / "configs" / "phase1_matrix.json"
        self.cfg = json.loads(self.cfg_path.read_text(encoding="utf-8"))

    def test_harness2_published_40_25_split_and_explicit_import(self) -> None:
        manifest = build_workbuddy_v2_catalog_manifest(self.cfg)
        self.assertEqual(len(manifest.tasks_for_track("code", SplitType.DEV)), 40)
        self.assertEqual(len(manifest.tasks_for_track("code", SplitType.HELD_OUT)), 40)
        self.assertEqual(len(manifest.tasks_for_track("office", SplitType.DEV)), 25)
        self.assertEqual(len(manifest.tasks_for_track("office", SplitType.HELD_OUT)), 25)
        manifest.verify_no_leakage()

        # Verify Office tasks preserve per-task rule_weight in [0.70, 0.95]
        office_weights = [
            t.rule_weight for t in manifest.tasks_for_track("office", SplitType.HELD_OUT)
        ]
        self.assertTrue(all(0.70 <= w <= 0.95 for w in office_weights))
        self.assertGreater(len(set(office_weights)), 1)

    def test_hard_usd_budget_cap_and_cost_table(self) -> None:
        rows, total_usd = estimate_sweep_cost_table(self.cfg)
        self.assertEqual(len(rows), 8)  # 1 enabled symmetric regime x 2 tracks x 4 arms
        self.assertLessEqual(total_usd, float(self.cfg["budget"]["hard_cap_usd"]))

        tracker = BudgetTracker(hard_cap_usd=10.0)
        tracker.record(TokenLedger(online_probe_tokens=100_000, api_cost_usd=6.5), "step1")
        with self.assertRaises(BudgetCapExceededError):
            tracker.record(TokenLedger(judge_eval_tokens=50_000, api_cost_usd=4.0), "step2")

    def test_docker_preflight_pass_and_rosetta_failure_fallback(self) -> None:
        def ok_runner(cmd: list[str], timeout: float) -> tuple[int, str, str, float, bool]:
            if cmd[:2] == ["docker", "info"]:
                return 0, "aarch64\n", "", 0.05, False
            return 0, "x86_64\nOK\n", "", 1.2, False

        rep_ok = run_docker_preflight_check(runner=ok_runner)
        self.assertTrue(rep_ok.passed)
        self.assertTrue(rep_ok.rosetta_amd64_ok)

        def broken_rosetta(cmd: list[str], timeout: float) -> tuple[int, str, str, float, bool]:
            if cmd[:2] == ["docker", "info"]:
                return 0, "aarch64\n", "", 0.05, False
            return 1, "", "exec /usr/bin/uname: exec format error", 0.4, False

        rep_bad = run_docker_preflight_check(runner=broken_rosetta)
        self.assertFalse(rep_bad.passed)
        self.assertIn("FALLBACK TO X86_64 CLOUD VM", rep_bad.recommendation)

    def test_pinned_substrate_and_judge_enforcement(self) -> None:
        h2 = Harness2WorkBuddyAdapter(Path("/h2"), Path("/runs"))
        with self.assertRaises(ValueError):
            h2.plan_sweep(
                track="code",
                regime=RegimeName.SYMMETRIC,
                solver_model="google-vertex/gemini-3.5-flash",
                improver_model="",
                executor_substrate="codex",
            )
        with self.assertRaises(ValueError):
            h2.plan_sweep(
                track="office",
                regime=RegimeName.SYMMETRIC,
                solver_model="google-vertex/gemini-3.5-flash",
                improver_model="",
                judge_model="gpt-5.4",
            )

        bad_rollout = TaskRollout(
            task_id="wb_office_001",
            benchmark="workbuddy",
            track="office",
            category="document_operations",
            split=SplitType.HELD_OUT,
            arm=ArmName.BASE,
            regime=RegimeName.SYMMETRIC,
            seed=1,
            score_pct=70.0,
            rule_score_pct=70.0,
            judge_score_pct=70.0,
            rule_weight=0.80,
            executor_steps=20,
            tokens=TokenLedger(0, 0, 50_000, 10_000),
            executor_substrate="codex",
        )
        ok, violations = verify_pinned_invariants([bad_rollout])
        self.assertFalse(ok)
        self.assertEqual(len(violations), 1)

    def test_meta_harness_margin_acceptance_rule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = MetaHarnessWorkBuddyController(
                Path(tmp), max_offline_tokens=500_000, acceptance_margin_pts=1.0
            )
            self.assertTrue(
                ctrl.register_candidate(
                    MetaHarnessCandidateRecord(0, "seed", 73.0, 0, 100_000, 0, 0.1, [])
                )
            )
            # +0.6 pts (< 1.0 margin) must NOT replace frontier
            self.assertFalse(
                ctrl.register_candidate(
                    MetaHarnessCandidateRecord(1, "small_gain", 73.6, 20_000, 100_000, 0, 0.1, ["a"])
                )
            )
            self.assertEqual(ctrl.best_candidate.snapshot_id, "seed")
            # +1.2 pts (>= 1.0 margin) replaces frontier
            self.assertTrue(
                ctrl.register_candidate(
                    MetaHarnessCandidateRecord(2, "clear_gain", 74.2, 20_000, 100_000, 0, 0.1, ["b"])
                )
            )
            self.assertEqual(ctrl.best_candidate.snapshot_id, "clear_gain")

    def test_blinded_export_strips_arm_and_cohens_kappa(self) -> None:
        kappa_perfect = compute_cohens_kappa(["a", "b", "a", "c"], ["a", "b", "a", "c"])
        self.assertEqual(kappa_perfect, 1.0)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            rc = cli_main(
                ["smoke-test", "--config", str(self.cfg_path), "--output", str(tmp_dir)]
            )
            self.assertEqual(rc, 0)

            ws_a = tmp_dir / "blind_audit" / "blinded_worksheet_annotator_A.csv"
            with ws_a.open("r", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                cols = reader.fieldnames or []
                self.assertNotIn("arm", cols)
                self.assertNotIn("regime", cols)
                self.assertNotIn("adopted_components", cols)

            summary = json.loads(
                (tmp_dir / "phase1_v2_summary.json").read_text(encoding="utf-8")
            )
            self.assertTrue(summary["gate1"]["passed"])
            self.assertGreaterEqual(summary["gate2"]["cohens_kappa"], 0.60)
            # Verify Code and Office appear as separate rows in track_pareto
            tracks_seen = {r["track"] for r in summary["track_pareto"]}
            self.assertEqual(tracks_seen, {"code", "office"})

    def test_gate1_fails_when_base_deviates_from_published_table1(self) -> None:
        broken_runs: list[TaskRollout] = []
        for arm in (ArmName.BASE, ArmName.BASE_COMPUTE_MATCHED, ArmName.HARNESS2):
            for t in range(10):
                for s in (1, 2, 3):
                    broken_runs.append(
                        TaskRollout(
                            task_id=f"c_{t}",
                            benchmark="workbuddy",
                            track="code",
                            category="developer",
                            split=SplitType.HELD_OUT,
                            arm=arm,
                            regime=RegimeName.SYMMETRIC,
                            seed=s,
                            score_pct=35.0,  # ~38 pts below published 73.4!
                            rule_score_pct=35.0,
                            judge_score_pct=None,
                            rule_weight=1.0,
                            executor_steps=10,
                            tokens=TokenLedger(0, 10_000, 20_000, 0),
                        )
                    )
        t_rows = summarize_per_track_pareto(broken_runs)
        nf = compute_base_noise_floor(broken_runs)
        b_rows = compute_comparative_bootstrap_table(broken_runs, nf, n_resamples=200)
        g1 = evaluate_gate1_reproduction(t_rows, b_rows, self.cfg)
        self.assertFalse(g1.passed)

    # ---- v2.1 regression tests -------------------------------------------------------------

    @staticmethod
    def _row(track: str, arm: ArmName, bcm_ci: tuple[float, float], ex_ci=(-0.02, 0.01)):
        lo = bcm_ci[0]
        return BootstrapComparisonRow(
            track=track,
            regime=RegimeName.SYMMETRIC,
            arm=arm,
            n_tasks=40,
            arm_mean_pts=75.0,
            delta_vs_base_pts=3.0,
            delta_vs_base_ci95=(-1.0, 7.0),
            delta_vs_bcm_pts=(bcm_ci[0] + bcm_ci[1]) / 2,
            delta_vs_bcm_ci95=bcm_ci,
            observed_regression_rate=0.05,
            base_noise_floor_rate=0.05,
            excess_regression_rate=0.0,
            excess_regression_ci95=ex_ci,
            beats_bcm_by_mde=False,
            significant_excess_regression=ex_ci[0] > 0,
            beats_bcm_significantly=lo > 0,
        )

    def _gate2(self, rows):
        g1 = Gate1ReproductionResult(passed=True, track_checks={}, rationale="")
        labels = [(FailureCluster.UNVERIFIED_DELIVERABLE_WRITE,
                   HarnessLever.DETERMINISTIC_VALIDATOR_OR_SCRIPT)] * 30
        return evaluate_gate2_comparative(g1, True, rows, labels, 0.8, self.cfg)

    def test_gate2_no_go_when_optimizer_significantly_beats_bcm_on_a_track(self) -> None:
        # v2.0 said GO here (optimizer missed the full 10-pt MDE); v2.1 must say NO-GO.
        rows = []
        for t in ("code", "office"):
            rows.append(self._row(t, ArmName.BASE_COMPUTE_MATCHED, (-3.0, 3.0)))
            rows.append(self._row(t, ArmName.META_HARNESS, (-2.0, 4.0)))
        rows.append(self._row("code", ArmName.HARNESS2, (1.5, 8.0)))  # significant, < MDE
        rows.append(self._row("office", ArmName.HARNESS2, (-4.0, 5.0)))
        g2 = self._gate2(rows)
        self.assertFalse(g2.comparative_gap_or_excess_regression_ok)
        self.assertFalse(g2.proceed_to_phase2)
        self.assertEqual(g2.headroom_by_track, {"code": False, "office": True})

    def test_gate2_go_when_headroom_on_every_track(self) -> None:
        rows = []
        for t in ("code", "office"):
            rows.append(self._row(t, ArmName.BASE_COMPUTE_MATCHED, (-3.0, 3.0)))
            rows.append(self._row(t, ArmName.HARNESS2, (-1.0, 6.0)))
            rows.append(self._row(t, ArmName.META_HARNESS, (-2.0, 4.0)))
        self.assertTrue(self._gate2(rows).proceed_to_phase2)

    def test_gate2_go_on_significant_excess_regression(self) -> None:
        rows = []
        for t in ("code", "office"):
            rows.append(self._row(t, ArmName.BASE_COMPUTE_MATCHED, (-3.0, 3.0)))
            rows.append(self._row(t, ArmName.HARNESS2, (2.0, 9.0), ex_ci=(0.01, 0.08)))
            rows.append(self._row(t, ArmName.META_HARNESS, (-2.0, 4.0)))
        self.assertTrue(self._gate2(rows).proceed_to_phase2)

    def test_gate2_no_go_when_arms_missing(self) -> None:
        rows = [self._row(t, ArmName.HARNESS2, (-1.0, 6.0)) for t in ("code", "office")]
        g2 = self._gate2(rows)
        self.assertFalse(g2.proceed_to_phase2)
        self.assertIn("code:meta_harness", g2.missing_arms)
        self.assertIn("office:base_compute_matched", g2.missing_arms)

    def test_plan_commands_uses_harness2_flags_and_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(cli_main(["plan-commands", "--output", td]), 0)
            run = (Path(td) / "run_phase1_v2.sh").read_text(encoding="utf-8")
            miss = (Path(td) / "run_missing_arms.sh").read_text(encoding="utf-8")
        self.assertIn("--seed 3", run)
        self.assertIn("--substrate oc", run)
        self.assertIn("--split-file splits/wb_office.json --split test", run)
        self.assertIn("harness2-judge --bench wb --subset code", run)
        self.assertIn("--bases", run)
        self.assertIn("scripts/split_tasks.py --bench wb --subset code --seed 42", run)
        self.assertNotIn("best_of_k", run)
        self.assertIn("NOT IMPLEMENTED: base_compute_matched", miss)
        self.assertIn("NOT IMPLEMENTED: meta_harness", miss)
        self.assertIn("exit 2", miss)

    def test_gate1_office_tolerance_is_two_published_sd(self) -> None:
        runs: list[TaskRollout] = []
        for track, score in (("code", 73.0), ("office", 68.0)):  # office 6 pts low > 4.4 tol
            for arm in (ArmName.BASE, ArmName.BASE_COMPUTE_MATCHED, ArmName.HARNESS2):
                for t in range(10):
                    for s in (1, 2, 3):
                        runs.append(
                            TaskRollout(
                                task_id=f"{track}_{t}",
                                benchmark="workbuddy",
                                track=track,
                                category="x",
                                split=SplitType.HELD_OUT,
                                arm=arm,
                                regime=RegimeName.SYMMETRIC,
                                seed=s,
                                score_pct=score,
                                rule_score_pct=score,
                                judge_score_pct=None,
                                rule_weight=1.0,
                                executor_steps=10,
                                tokens=TokenLedger(0, 10_000, 20_000, 0),
                            )
                        )
        nf = compute_base_noise_floor(runs)
        b_rows = compute_comparative_bootstrap_table(runs, nf, n_resamples=200)
        g1 = evaluate_gate1_reproduction(summarize_per_track_pareto(runs), b_rows, self.cfg)
        self.assertTrue(g1.track_checks["code"]["ok"])
        self.assertFalse(g1.track_checks["office"]["ok"])
        self.assertAlmostEqual(g1.track_checks["office"]["base_tolerance_pts"], 4.4)


if __name__ == "__main__":
    unittest.main()
