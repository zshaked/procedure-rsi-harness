"""CLI for Phase 1 v2 WorkBuddy-Bench compute-matched harness audit."""

from __future__ import annotations

import argparse
import csv
import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .adapters.upstream import CommandPlan, Harness2WorkBuddyAdapter, NotImplementedArmPlanner
from .adapters.wb_smoke_sim import run_workbuddy_pipeline_smoke
from .audit import (
    compute_base_noise_floor,
    compute_comparative_bootstrap_table,
    evaluate_gate1_reproduction,
    evaluate_gate2_comparative,
    export_blinded_audit_pack,
    render_v2_markdown_report,
    score_blinded_worksheets,
    verify_pinned_invariants,
)
from .docker_check import run_docker_preflight_check
from .ledger import estimate_sweep_cost_table, summarize_per_track_pareto
from .models import ArmName, RegimeName, TaskRollout
from .splits import (
    SplitManifest,
    build_workbuddy_v2_catalog_manifest,
    compute_manifest_hash,
    discover_workbuddy_tasks,
    split_50_50_by_category,
)


def _load_cfg(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cmd_estimate_cost(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args.config)
    rows, total_usd = estimate_sweep_cost_table(cfg)
    cap = float(cfg["budget"]["hard_cap_usd"])
    print("| Regime | Track | Arm | Tasks×Seeds | Est. Tokens (M) | Judge Tok (M) | Est. USD |")
    print("| :--- | :--- | :--- | :---: | ---: | ---: | ---: |")
    for r in rows:
        print(
            f"| {r.regime} | {r.track} | {r.arm} | {r.held_out_tasks}×{r.seeds} | "
            f"{r.estimated_total_tokens_m:.2f} | {r.estimated_judge_tokens_m:.3f} | ${r.estimated_cost_usd:.2f} |"
        )
    print(f"\nEstimated Total Spend: ${total_usd:.2f} (Hard Cap: ${cap:.2f})")
    return 0 if total_usd <= cap else 2


def cmd_check_docker(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args.config)
    max_s = float(cfg["docker_preflight"]["max_seconds_per_smoke_task"])
    report = run_docker_preflight_check(max_seconds_per_smoke_task=max_s)
    print(report.recommendation)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(asdict(report), indent=2) + "\n", encoding="utf-8")
    return 0 if report.passed else 1


def cmd_build_splits(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args.config)
    seed = int(cfg["seed"])
    exp_id = str(cfg["experiment_id"])
    wb_cfg = cfg["workbuddy"]["tracks"]

    explicit_map: dict[str, set[str]] | None = None
    if args.harness2_split_dir:
        explicit_map = {}
        for track in ("code", "office"):
            f = Path(args.harness2_split_dir) / f"wb_{track}.json"
            explicit_map[track] = set(json.loads(f.read_text(encoding="utf-8"))["test"])
    elif args.harness2_test_ids_json:
        raw_ids = json.loads(Path(args.harness2_test_ids_json).read_text(encoding="utf-8"))
        explicit_map = {k: set(v) for k, v in raw_ids.items()}

    if args.from_live_repos:
        wb_root_str = os.environ.get(cfg["workbuddy"]["repo_env_var"], "")
        if not wb_root_str:
            raise EnvironmentError("Set WORKBUDDY_ROOT when passing --from-live-repos.")
        wb_root = Path(wb_root_str)
        tasks = []
        for track in ("code", "office"):
            t_cfg = wb_cfg[track]
            items = discover_workbuddy_tasks(wb_root, track, t_cfg["stratify_field"])
            tasks.extend(
                split_50_50_by_category(
                    benchmark="workbuddy",
                    track=track,
                    items=items,
                    target_dev=int(t_cfg["dev_tasks"]),
                    target_held_out=int(t_cfg["held_out_tasks"]),
                    seed=seed,
                    explicit_test_ids=explicit_map.get(track) if explicit_map else None,
                )
            )
        src = "live_workbuddy_50_50" if not explicit_map else "live_harness2_test_id_import"
        manifest = SplitManifest(
            exp_id, seed, src, tasks, compute_manifest_hash(exp_id, seed, src, tasks)
        )
    else:
        manifest = build_workbuddy_v2_catalog_manifest(cfg, explicit_map)

    out = Path(args.output)
    manifest.save(out)
    print(
        f"[build-splits] Sealed split ({len(manifest.dev_tasks)} dev / "
        f"{len(manifest.held_out_tasks)} held_out) -> {out} (sha256={manifest.sha256[:12]}...)"
    )
    return 0


def _write_plan_script(path: Path, plans: list) -> None:
    lines = ["#!/usr/bin/env bash", "set -euo pipefail", ""]
    for p in plans:
        lines.append(f"# {p.description}")
        lines.append(f"pushd {p.cwd} >/dev/null")
        env_str = " ".join(f"{k}='{v}'" for k, v in sorted(p.env_overrides.items()))
        for c in p.commands:
            lines.append(f"{env_str} {c}".strip())
        lines.append("popd >/dev/null\n")
    path.write_text("\n".join(lines), encoding="utf-8")


def cmd_plan_commands(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args.config)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)

    h2_root = Path(os.environ.get("HARNESS2_ROOT", "/path/to/harness2"))
    h2_adapter = Harness2WorkBuddyAdapter(h2_root, out_dir / "harness2_runs")
    stub = NotImplementedArmPlanner()
    split_seed = int(cfg["workbuddy"].get("harness2_split_seed", 42))

    runnable = []
    missing = []
    seeds = int(cfg["replicates"])
    for r_key, r_cfg in cfg["regimes"].items():
        if not r_cfg.get("enabled", True):
            continue
        regime = RegimeName(r_key)
        for track in ("code", "office"):
            # Split once per track, inside the Harness2 checkout.
            runnable.append(
                CommandPlan(
                    arm=ArmName.HARNESS2,
                    regime=regime,
                    track=track,
                    description=f"Harness2 split_tasks.py partition for wb/{track} (seed {split_seed})",
                    cwd=str(h2_root),
                    env_overrides={},
                    commands=h2_adapter.plan_split(track, split_seed),
                )
            )
            for s in range(1, seeds + 1):
                runnable.append(
                    h2_adapter.plan_sweep(
                        track=track,
                        regime=regime,
                        solver_model=r_cfg["solver_model"],
                        improver_model=r_cfg["improver_model"],
                        judge_model=cfg["pinned_judge_model"],
                        seed=s,
                        k=1,
                        mode="parallel",
                        executor_substrate=cfg["pinned_executor_substrate"],
                    )
                )
                for arm in (ArmName.BASE_COMPUTE_MATCHED, ArmName.META_HARNESS):
                    missing.append(stub.plan(arm, regime, track, s))

    run_path = out_dir / "run_phase1_v2.sh"
    _write_plan_script(run_path, runnable)
    miss_path = out_dir / "run_missing_arms.sh"
    _write_plan_script(miss_path, missing)
    print(
        f"[plan-commands] Wrote {len(runnable)} Base+Harness2 plans -> {run_path} "
        "(Base = `harness2-judge --bases` on the same namespace)."
    )
    print(
        f"[plan-commands] WARNING: {len(missing)} Base-Compute-Matched / Meta-Harness plans have "
        f"no runner yet; {miss_path} exits non-zero. Gate 2 cannot pass without them."
    )
    return 0


def cmd_export_blinded(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args.config)
    rollouts = [
        TaskRollout.from_dict(json.loads(line))
        for line in Path(args.rollouts).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    pack = export_blinded_audit_pack(rollouts, Path(args.output), seed=int(cfg["seed"]))
    print(f"[export-blinded] Annotator A worksheet -> {pack['worksheet_a']}")
    print(f"[export-blinded] Annotator B worksheet -> {pack['worksheet_b']}")
    print(f"[export-blinded] Sealed key (DO NOT OPEN UNTIL LABELED) -> {pack['blind_key']}")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args.config)
    rollouts = [
        TaskRollout.from_dict(json.loads(line))
        for line in Path(args.rollouts).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    inv_ok, _ = verify_pinned_invariants(
        rollouts,
        expected_substrate=cfg["pinned_executor_substrate"],
        expected_judge=cfg["pinned_judge_model"],
    )
    track_rows = summarize_per_track_pareto(rollouts)
    g2_cfg = cfg["gate2_comparative"]
    noise_floors = compute_base_noise_floor(
        rollouts, drop_threshold_pts=float(g2_cfg["regression_drop_threshold_pts"])
    )
    boot_rows = compute_comparative_bootstrap_table(
        rollouts,
        noise_floors=noise_floors,
        drop_threshold_pts=float(g2_cfg["regression_drop_threshold_pts"]),
        mde_pts={k: float(v) for k, v in g2_cfg["mde_pts_by_track"].items()},
        n_resamples=int(g2_cfg["bootstrap_resamples"]),
        seed=int(cfg["seed"]),
    )
    gate1 = evaluate_gate1_reproduction(track_rows, boot_rows, cfg)

    kappa: float | None = None
    resolved_labels = []
    if args.worksheet_a and args.worksheet_b and args.blind_key:
        kappa, resolved_labels = score_blinded_worksheets(
            Path(args.worksheet_a), Path(args.worksheet_b), Path(args.blind_key)
        )

    gate2 = evaluate_gate2_comparative(
        gate1=gate1,
        invariants_ok=inv_ok,
        boot_rows=boot_rows,
        resolved_labels=resolved_labels,
        cohens_kappa=kappa,
        config=cfg,
    )

    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "PHASE1_V2_REPORT.md"
    md_path.write_text(
        render_v2_markdown_report(
            track_rows, noise_floors, boot_rows, gate1, gate2, args.manifest_sha256
        ),
        encoding="utf-8",
    )
    (out_dir / "phase1_v2_summary.json").write_text(
        json.dumps(
            {
                "gate1": asdict(gate1),
                "gate2": asdict(gate2),
                "track_pareto": [asdict(r) for r in track_rows],
                "bootstrap_comparisons": [asdict(b) for b in boot_rows],
            },
            indent=2,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"[analyze] {gate1.rationale}")
    print(f"[analyze] {gate2.rationale}")
    print(f"[analyze] Report -> {md_path}")
    return 0


def cmd_smoke_test(args: argparse.Namespace) -> int:
    """Offline end-to-end smoke test of scripts, blinded double-labeling, and Gate 1 + Gate 2."""
    cfg = _load_cfg(args.config)
    out_dir = Path(args.output)
    manifest, rollouts, tracker = run_workbuddy_pipeline_smoke(cfg, out_dir)
    pack = export_blinded_audit_pack(rollouts, out_dir / "blind_audit", seed=int(cfg["seed"]))

    key_data = json.loads(pack["blind_key"].read_text(encoding="utf-8"))
    for idx_rater, ws_path in enumerate((pack["worksheet_a"], pack["worksheet_b"])):
        with ws_path.open("r", encoding="utf-8") as rfh:
            rows = list(csv.DictReader(rfh))
        for i, row in enumerate(rows):
            bid = row["blind_id"]
            true_cl = key_data[bid]["heuristic_prelabel"]
            if idx_rater == 1 and (i % 9 == 0):
                row["cluster_label"] = "one_off_reasoning"
            else:
                row["cluster_label"] = true_cl
        with ws_path.open("w", newline="", encoding="utf-8") as wfh:
            w = csv.DictWriter(wfh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    print(
        f"[smoke-test] SIMULATED DATA, NOT EVIDENCE: 4 arms × 3 seeds across 40 Code + 25 Office test tasks "
        f"(simulated spend=${tracker.spent_usd:.2f} / cap=${tracker.hard_cap_usd:.2f})."
    )
    return cmd_analyze(
        argparse.Namespace(
            config=args.config,
            rollouts=str(out_dir / "rollouts.jsonl"),
            worksheet_a=str(pack["worksheet_a"]),
            worksheet_b=str(pack["worksheet_b"]),
            blind_key=str(pack["blind_key"]),
            manifest_sha256=manifest.sha256,
            output=str(out_dir),
        )
    )


def build_parser() -> argparse.ArgumentParser:
    default_cfg = str(Path(__file__).resolve().parents[2] / "configs" / "phase1_matrix.json")
    p = argparse.ArgumentParser(prog="phase1-eval")
    sub = p.add_subparsers(dest="subcommand", required=True)

    p_cost = sub.add_parser("estimate-cost")
    p_cost.add_argument("--config", default=default_cfg)
    p_cost.set_defaults(func=cmd_estimate_cost)

    p_dock = sub.add_parser("check-docker")
    p_dock.add_argument("--config", default=default_cfg)
    p_dock.add_argument("--output", default="")
    p_dock.set_defaults(func=cmd_check_docker)

    p_sp = sub.add_parser("build-splits")
    p_sp.add_argument("--config", default=default_cfg)
    p_sp.add_argument("--from-live-repos", action="store_true")
    p_sp.add_argument("--harness2-test-ids-json", default="")
    p_sp.add_argument(
        "--harness2-split-dir",
        default="",
        help="directory holding wb_code.json / wb_office.json from Harness2 scripts/split_tasks.py",
    )
    p_sp.add_argument("--output", required=True)
    p_sp.set_defaults(func=cmd_build_splits)

    p_pl = sub.add_parser("plan-commands")
    p_pl.add_argument("--config", default=default_cfg)
    p_pl.add_argument("--manifest", default="")
    p_pl.add_argument("--output", required=True)
    p_pl.set_defaults(func=cmd_plan_commands)

    p_bl = sub.add_parser("export-blinded")
    p_bl.add_argument("--config", default=default_cfg)
    p_bl.add_argument("--rollouts", required=True)
    p_bl.add_argument("--output", required=True)
    p_bl.set_defaults(func=cmd_export_blinded)

    p_an = sub.add_parser("analyze")
    p_an.add_argument("--config", default=default_cfg)
    p_an.add_argument("--rollouts", required=True)
    p_an.add_argument("--worksheet-a", default="")
    p_an.add_argument("--worksheet-b", default="")
    p_an.add_argument("--blind-key", default="")
    p_an.add_argument("--manifest-sha256", default="")
    p_an.add_argument("--output", required=True)
    p_an.set_defaults(func=cmd_analyze)

    p_sm = sub.add_parser("smoke-test")
    p_sm.add_argument("--config", default=default_cfg)
    p_sm.add_argument("--output", required=True)
    p_sm.set_defaults(func=cmd_smoke_test)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
