"""Statistical gates, base-vs-base noise floor, paired bootstrap CIs, and blinded double-labeling."""

from __future__ import annotations

import csv
import json
import random
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import mean
from typing import Any, Iterable

from .ledger import TrackArmSummaryRow
from .models import (
    CLUSTER_TO_DEFAULT_LEVER,
    ArmName,
    FailureCluster,
    HarnessLever,
    RegimeName,
    SplitType,
    TaskRollout,
)


@dataclass(frozen=True)
class BaseNoiseFloor:
    """Empirical seed-to-seed discordance across Base reruns on the exact same held-out tasks."""

    track: str
    regime: RegimeName
    n_tasks: int
    n_seed_pairs: int
    mean_abs_seed_diff_pts: float
    pseudo_regression_rate: float  # share of ordered (s1, s2) pairs where s2 <= s1 - drop_threshold


@dataclass(frozen=True)
class BootstrapComparisonRow:
    """Task-clustered paired bootstrap 95% confidence intervals for one candidate arm."""

    track: str
    regime: RegimeName
    arm: ArmName
    n_tasks: int
    arm_mean_pts: float
    delta_vs_base_pts: float
    delta_vs_base_ci95: tuple[float, float]
    delta_vs_bcm_pts: float
    delta_vs_bcm_ci95: tuple[float, float]
    observed_regression_rate: float
    base_noise_floor_rate: float
    excess_regression_rate: float
    excess_regression_ci95: tuple[float, float]
    beats_bcm_by_mde: bool
    significant_excess_regression: bool
    beats_bcm_significantly: bool = False


@dataclass(frozen=True)
class Gate1ReproductionResult:
    """Gate 1 check verifying Base and Harness2 align with published Harness2 Table 1."""

    passed: bool
    track_checks: dict[str, dict[str, Any]]
    rationale: str


@dataclass(frozen=True)
class Gate2ComparativeResult:
    """Pre-registered v2 comparative Go/No-Go gate for advancing to Phase 2."""

    proceed_to_phase2: bool
    gate1_passed: bool
    invariants_pinned_ok: bool
    cohens_kappa: float | None
    kappa_ok: bool
    top3_structural_concentration: float
    concentration_ok: bool
    comparative_gap_or_excess_regression_ok: bool
    top_structural_clusters: list[tuple[str, int, float, str]]
    rationale: str
    headroom_by_track: dict[str, bool] = field(default_factory=dict)
    missing_arms: list[str] = field(default_factory=list)


def verify_pinned_invariants(
    rollouts: Iterable[TaskRollout],
    expected_substrate: str = "opencode",
    expected_judge: str = "gemini-3.5-flash",
) -> tuple[bool, list[str]]:
    """Verify every held-out rollout uses the exact same executor substrate and judge model."""
    violations: list[str] = []
    for r in rollouts:
        if r.split != SplitType.HELD_OUT:
            continue
        if r.executor_substrate != expected_substrate:
            violations.append(
                f"{r.arm.value}/{r.task_id}/s{r.seed}: substrate={r.executor_substrate} != {expected_substrate}"
            )
        if r.track == "office" and r.judge_model != expected_judge:
            violations.append(
                f"{r.arm.value}/{r.task_id}/s{r.seed}: judge={r.judge_model} != {expected_judge}"
            )
    return len(violations) == 0, violations[:10]


def compute_base_noise_floor(
    rollouts: Iterable[TaskRollout],
    drop_threshold_pts: float = 10.0,
) -> dict[tuple[str, RegimeName], BaseNoiseFloor]:
    """Measure run-to-run variation across Base seeds on each track."""
    by_slice: dict[tuple[str, RegimeName], dict[str, dict[int, float]]] = {}
    for r in rollouts:
        if r.split == SplitType.HELD_OUT and r.arm == ArmName.BASE:
            by_slice.setdefault((r.track, r.regime), {}).setdefault(r.task_id, {})[
                r.seed
            ] = r.score_pct

    out: dict[tuple[str, RegimeName], BaseNoiseFloor] = {}
    for (track, regime), task_map in sorted(by_slice.items(), key=lambda kv: (kv[0][0], kv[0][1].value)):
        abs_diffs: list[float] = []
        drops = 0
        ordered_pairs = 0
        for _, seed_scores in sorted(task_map.items()):
            seeds = sorted(seed_scores.keys())
            for i, s1 in enumerate(seeds):
                for j, s2 in enumerate(seeds):
                    if i == j:
                        continue
                    ordered_pairs += 1
                    diff = seed_scores[s2] - seed_scores[s1]
                    if i < j:
                        abs_diffs.append(abs(diff))
                    if diff <= -drop_threshold_pts:
                        drops += 1

        out[(track, regime)] = BaseNoiseFloor(
            track=track,
            regime=regime,
            n_tasks=len(task_map),
            n_seed_pairs=ordered_pairs,
            mean_abs_seed_diff_pts=round(mean(abs_diffs) if abs_diffs else 0.0, 2),
            pseudo_regression_rate=round(drops / ordered_pairs if ordered_pairs else 0.0, 4),
        )
    return out


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def compute_comparative_bootstrap_table(
    rollouts: Iterable[TaskRollout],
    noise_floors: dict[tuple[str, RegimeName], BaseNoiseFloor],
    drop_threshold_pts: float = 10.0,
    mde_pts: float | dict[str, float] = 10.0,
    n_resamples: int = 2000,
    seed: int = 20261129,
) -> list[BootstrapComparisonRow]:
    """Task-clustered paired bootstrap 95% CIs comparing each arm against Base & Base-Compute-Matched."""
    held = [r for r in rollouts if r.split == SplitType.HELD_OUT]
    # Organize: (track, regime) -> arm -> task_id -> {seed: score_pct}
    cube: dict[tuple[str, RegimeName], dict[ArmName, dict[str, dict[int, float]]]] = {}
    for r in held:
        cube.setdefault((r.track, r.regime), {}).setdefault(r.arm, {}).setdefault(
            r.task_id, {}
        )[r.seed] = r.score_pct

    results: list[BootstrapComparisonRow] = []
    for (track, regime), arm_map in sorted(cube.items(), key=lambda kv: (kv[0][0], kv[0][1].value)):
        if ArmName.BASE not in arm_map or ArmName.BASE_COMPUTE_MATCHED not in arm_map:
            continue
        base_tasks = arm_map[ArmName.BASE]
        bcm_tasks = arm_map[ArmName.BASE_COMPUTE_MATCHED]
        common_task_ids = sorted(set(base_tasks.keys()) & set(bcm_tasks.keys()))
        if not common_task_ids:
            continue

        nf = noise_floors[(track, regime)]
        track_mde = float(mde_pts[track]) if isinstance(mde_pts, dict) else float(mde_pts)

        for arm in (ArmName.BASE_COMPUTE_MATCHED, ArmName.HARNESS2, ArmName.META_HARNESS):
            if arm not in arm_map:
                continue
            cand_tasks = arm_map[arm]
            tids = [t for t in common_task_ids if t in cand_tasks]
            n_t = len(tids)
            if n_t == 0:
                continue

            # Precompute per-task cluster quantities across seeds:
            # 1) task mean score for arm, base, bcm
            # 2) task-level observed regression rate vs base (paired by seed)
            # 3) task-level base-vs-base pseudo-regression rate across ordered seed pairs
            t_arm_mean: list[float] = []
            t_diff_base: list[float] = []
            t_diff_bcm: list[float] = []
            t_obs_reg: list[float] = []
            t_noise_reg: list[float] = []

            for tid in tids:
                b_seeds = base_tasks[tid]
                m_seeds = bcm_tasks[tid]
                c_seeds = cand_tasks[tid]
                b_m = mean(b_seeds.values())
                m_m = mean(m_seeds.values())
                c_m = mean(c_seeds.values())
                t_arm_mean.append(c_m)
                t_diff_base.append(c_m - b_m)
                t_diff_bcm.append(c_m - m_m)

                shared_s = sorted(set(b_seeds.keys()) & set(c_seeds.keys()))
                reg_hits = sum(
                    1
                    for s in shared_s
                    if (c_seeds[s] - b_seeds[s]) <= -drop_threshold_pts
                )
                t_obs_reg.append(reg_hits / len(shared_s) if shared_s else 0.0)

                s_keys = sorted(b_seeds.keys())
                pair_cnt = 0
                pair_drops = 0
                for i, s1 in enumerate(s_keys):
                    for j, s2 in enumerate(s_keys):
                        if i == j:
                            continue
                        pair_cnt += 1
                        if (b_seeds[s2] - b_seeds[s1]) <= -drop_threshold_pts:
                            pair_drops += 1
                t_noise_reg.append(pair_drops / pair_cnt if pair_cnt else 0.0)

            rng = random.Random(f"{seed}:{track}:{regime.value}:{arm.value}")
            boot_db: list[float] = []
            boot_dm: list[float] = []
            boot_ex_reg: list[float] = []

            for _ in range(n_resamples):
                idxs = [rng.randrange(n_t) for _ in range(n_t)]
                boot_db.append(sum(t_diff_base[k] for k in idxs) / n_t)
                boot_dm.append(sum(t_diff_bcm[k] for k in idxs) / n_t)
                boot_ex_reg.append(
                    sum(t_obs_reg[k] - t_noise_reg[k] for k in idxs) / n_t
                )

            boot_db.sort()
            boot_dm.sort()
            boot_ex_reg.sort()

            ci_base = (round(_percentile(boot_db, 0.025), 2), round(_percentile(boot_db, 0.975), 2))
            ci_bcm = (round(_percentile(boot_dm, 0.025), 2), round(_percentile(boot_dm, 0.975), 2))
            ci_ex = (
                round(_percentile(boot_ex_reg, 0.025), 4),
                round(_percentile(boot_ex_reg, 0.975), 4),
            )

            obs_reg = round(mean(t_obs_reg), 4)
            noise_reg = round(mean(t_noise_reg), 4)
            ex_reg = round(obs_reg - noise_reg, 4)

            results.append(
                BootstrapComparisonRow(
                    track=track,
                    regime=regime,
                    arm=arm,
                    n_tasks=n_t,
                    arm_mean_pts=round(mean(t_arm_mean), 2),
                    delta_vs_base_pts=round(mean(t_diff_base), 2),
                    delta_vs_base_ci95=ci_base,
                    delta_vs_bcm_pts=round(mean(t_diff_bcm), 2),
                    delta_vs_bcm_ci95=ci_bcm,
                    observed_regression_rate=obs_reg,
                    base_noise_floor_rate=noise_reg,
                    excess_regression_rate=ex_reg,
                    excess_regression_ci95=ci_ex,
                    beats_bcm_by_mde=(mean(t_diff_bcm) >= track_mde and ci_bcm[0] > 0.0),
                    significant_excess_regression=(ci_ex[0] > 0.0),
                    beats_bcm_significantly=(ci_bcm[0] > 0.0),
                )
            )
    return results


def evaluate_gate1_reproduction(
    track_rows: list[TrackArmSummaryRow],
    boot_rows: list[BootstrapComparisonRow],
    config: dict[str, Any],
    regime: RegimeName = RegimeName.SYMMETRIC,
) -> Gate1ReproductionResult:
    """Verify Base and Harness2 reproduce published Harness2 WorkBuddy-Bench baselines within tolerance."""
    wb_tracks = config["workbuddy"]["tracks"]
    checks: dict[str, dict[str, Any]] = {}
    all_ok = True

    for track_name, t_cfg in wb_tracks.items():
        pub = t_cfg["published_harness2_table1_opencode_gemini35flash"]
        pub_base = float(pub["base_mean"])
        base_row = next(
            (
                r
                for r in track_rows
                if r.track == track_name and r.regime == regime and r.arm == ArmName.BASE
            ),
            None,
        )
        h2_boot = next(
            (
                b
                for b in boot_rows
                if b.track == track_name and b.regime == regime and b.arm == ArmName.HARNESS2
            ),
            None,
        )
        if base_row is None or h2_boot is None:
            checks[track_name] = {"ok": False, "reason": "missing_base_or_harness2_runs"}
            all_ok = False
            continue

        # Tolerance: 2x the published Base SD (Code 7.2, Office 4.4), unless overridden.
        tol = float(
            config["gate1_reproduction"].get("base_tolerance_sd_multiple", 2.0)
        ) * float(pub["base_sd"])
        base_diff = round(base_row.mean_score_pct - pub_base, 2)
        base_ok = abs(base_diff) <= tol
        # Published Harness2 lift used an Opus editor; the symmetric lane uses Flash as editor,
        # so only the direction is checked: the point estimate of Harness2 - Base must be >= 0.
        h2_ok = h2_boot.delta_vs_base_pts >= 0.0
        track_ok = base_ok and h2_ok
        if not track_ok:
            all_ok = False
        checks[track_name] = {
            "ok": track_ok,
            "observed_base_mean": base_row.mean_score_pct,
            "published_base_mean": pub_base,
            "base_deviation_pts": base_diff,
            "base_tolerance_pts": round(tol, 2),
            "observed_h2_delta_pts": h2_boot.delta_vs_base_pts,
            "h2_delta_ci95": h2_boot.delta_vs_base_ci95,
        }

    if all_ok:
        rationale = (
            "GATE 1 PASSED: Base scores align with published Harness2 Table 1 within tolerance "
            "(2x published SD) and the Harness2 - Base point estimate is >= 0 on both tracks."
        )
    else:
        rationale = (
            "GATE 1 FAILED (SETUP / REPRODUCTION MISMATCH): Base deviated more than 2x the "
            "published Base SD from Table 1, or the Harness2 - Base point estimate was negative. "
            "Debug Harbor/OpenCode/Judge setup before interpreting failure clusters."
        )
    return Gate1ReproductionResult(passed=all_ok, track_checks=checks, rationale=rationale)


def _heuristic_prelabel(rollout: TaskRollout, base_mean_pts: float) -> FailureCluster:
    is_reg = (rollout.score_pct - base_mean_pts) <= -10.0
    if is_reg and rollout.restrictive_edit_regression:
        return FailureCluster.RESTRICTIVE_EDIT_OR_SELECTOR_REGRESSION
    if rollout.timed_out_or_turn_cap:
        return FailureCluster.TURN_OR_CONTEXT_BUDGET_EXHAUSTION
    if rollout.pseudo_tool_calls > 0 or rollout.tool_errors > 0:
        return FailureCluster.PSEUDO_OR_MALFORMED_TOOL_CALL
    if not rollout.reopened_deliverable_for_check:
        return FailureCluster.UNVERIFIED_DELIVERABLE_WRITE
    if rollout.cross_file_mismatch:
        return FailureCluster.CROSS_FILE_STATE_OR_GRAIN_MISMATCH
    if rollout.conformance_violation:
        return FailureCluster.ARTIFACT_SHAPE_OR_CONFORMANCE_VIOLATION
    if rollout.stale_source_used:
        return FailureCluster.STALE_OR_CONFLICTING_SOURCE_SELECTION
    return FailureCluster.ONE_OFF_REASONING


BLIND_WORKSHEET_COLUMNS = [
    "blind_id",
    "track",
    "category",
    "score_pct",
    "executor_steps",
    "trajectory_excerpt_or_error",
    "cluster_label",
    "lever_label",
    "notes",
]


def export_blinded_audit_pack(
    rollouts: Iterable[TaskRollout],
    output_dir: Path,
    max_samples: int = 60,
    seed: int = 20261129,
) -> dict[str, Path]:
    """Export arm-blinded worksheets for Annotator A & Annotator B plus a sealed key JSON."""
    held = [r for r in rollouts if r.split == SplitType.HELD_OUT]
    base_means: dict[tuple[str, RegimeName, str], float] = {}
    grouped_base: dict[tuple[str, RegimeName, str], list[float]] = {}
    for r in held:
        if r.arm == ArmName.BASE:
            grouped_base.setdefault((r.track, r.regime, r.task_id), []).append(r.score_pct)
    for k, vals in grouped_base.items():
        base_means[k] = mean(vals)

    candidates = [
        r
        for r in held
        if r.arm in {ArmName.HARNESS2, ArmName.META_HARNESS} and r.score_pct < 99.9
    ]
    regressions = [
        r
        for r in candidates
        if (r.score_pct - base_means.get((r.track, r.regime, r.task_id), 0.0)) <= -10.0
    ]
    others = [r for r in candidates if r not in regressions]

    rng = random.Random(seed)
    if len(others) > max(0, max_samples - len(regressions)):
        others = rng.sample(others, max(0, max_samples - len(regressions)))

    pooled = list(regressions) + list(others)
    rng.shuffle(pooled)

    output_dir.mkdir(parents=True, exist_ok=True)
    ws_a = output_dir / "blinded_worksheet_annotator_A.csv"
    ws_b = output_dir / "blinded_worksheet_annotator_B.csv"
    key_path = output_dir / "blind_key_SEALED.json"

    key_records: dict[str, dict[str, Any]] = {}
    blind_rows: list[dict[str, Any]] = []

    for idx, r in enumerate(pooled, start=1):
        bid = f"BLIND_{idx:04d}"
        b_mean = base_means.get((r.track, r.regime, r.task_id), 0.0)
        auto_cluster = _heuristic_prelabel(r, b_mean)
        key_records[bid] = {
            "task_id": r.task_id,
            "track": r.track,
            "arm": r.arm.value,
            "regime": r.regime.value,
            "seed": r.seed,
            "base_mean_score_pct": round(b_mean, 2),
            "heuristic_prelabel": auto_cluster.value,
            "trajectory_path": r.trajectory_path,
        }
        blind_rows.append(
            {
                "blind_id": bid,
                "track": r.track,
                "category": r.category,
                "score_pct": r.score_pct,
                "executor_steps": r.executor_steps,
                "trajectory_excerpt_or_error": r.error_summary,
                "cluster_label": "",
                "lever_label": "",
                "notes": "",
            }
        )

    for target_csv in (ws_a, ws_b):
        with target_csv.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=BLIND_WORKSHEET_COLUMNS)
            writer.writeheader()
            for row in blind_rows:
                writer.writerow(row)

    key_path.write_text(json.dumps(key_records, indent=2) + "\n", encoding="utf-8")
    return {"worksheet_a": ws_a, "worksheet_b": ws_b, "blind_key": key_path}


def compute_cohens_kappa(labels_a: list[str], labels_b: list[str]) -> float:
    """Compute unweighted Cohen's kappa across double-labeled blinded trajectories."""
    if len(labels_a) != len(labels_b) or not labels_a:
        raise ValueError("Annotator label vectors must be non-empty and equal length.")
    n = len(labels_a)
    agree = sum(1 for a, b in zip(labels_a, labels_b) if a == b)
    p_o = agree / n
    counts_a = Counter(labels_a)
    counts_b = Counter(labels_b)
    categories = set(counts_a.keys()) | set(counts_b.keys())
    p_e = sum((counts_a[c] / n) * (counts_b[c] / n) for c in categories)
    if abs(1.0 - p_e) < 1e-12:
        return 1.0
    return round((p_o - p_e) / (1.0 - p_e), 4)


def score_blinded_worksheets(
    worksheet_a: Path,
    worksheet_b: Path,
    blind_key_path: Path,
) -> tuple[float, list[tuple[FailureCluster, HarnessLever]]]:
    """Compute Cohen's kappa across double-labeled rows and resolve final labels."""
    key_map = json.loads(blind_key_path.read_text(encoding="utf-8"))

    def _read_ws(p: Path) -> dict[str, tuple[str, str]]:
        out: dict[str, tuple[str, str]] = {}
        with p.open("r", newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                c = row.get("cluster_label", "").strip()
                lv = row.get("lever_label", "").strip()
                if c:
                    out[row["blind_id"]] = (c, lv)
        return out

    map_a = _read_ws(worksheet_a)
    map_b = _read_ws(worksheet_b)
    overlap_ids = sorted(set(map_a.keys()) & set(map_b.keys()))
    if not overlap_ids:
        raise ValueError(
            "Double-labeled worksheets have zero overlapping filled cluster_label entries."
        )

    vec_a = [map_a[bid][0] for bid in overlap_ids]
    vec_b = [map_b[bid][0] for bid in overlap_ids]
    kappa = compute_cohens_kappa(vec_a, vec_b)

    resolved: list[tuple[FailureCluster, HarnessLever]] = []
    for bid in sorted(key_map.keys()):
        if bid in map_a:
            c_str, l_str = map_a[bid]
        elif bid in map_b:
            c_str, l_str = map_b[bid]
        else:
            c_str, l_str = key_map[bid]["heuristic_prelabel"], ""
        cluster = FailureCluster(c_str)
        lever = HarnessLever(l_str) if l_str else CLUSTER_TO_DEFAULT_LEVER[cluster]
        resolved.append((cluster, lever))

    return kappa, resolved


def evaluate_gate2_comparative(
    gate1: Gate1ReproductionResult,
    invariants_ok: bool,
    boot_rows: list[BootstrapComparisonRow],
    resolved_labels: list[tuple[FailureCluster, HarnessLever]],
    cohens_kappa: float | None,
    config: dict[str, Any],
) -> Gate2ComparativeResult:
    """Evaluate the pre-registered v2 comparative Go/No-Go gate."""
    g2_cfg = config["gate2_comparative"]
    max_top = int(g2_cfg["max_top_structural_clusters"])  # 3
    min_conc = float(g2_cfg["min_top3_concentration"])  # 0.50
    min_kappa = float(g2_cfg["min_cohens_kappa"])  # 0.60

    opt_boots = [
        b for b in boot_rows if b.arm in {ArmName.HARNESS2, ArmName.META_HARNESS}
    ]
    tracks = sorted({b.track for b in boot_rows})
    required = {ArmName.BASE_COMPUTE_MATCHED, ArmName.HARNESS2, ArmName.META_HARNESS}
    missing_arms = sorted(
        f"{t}:{a.value}"
        for t in (tracks or ["code", "office"])
        for a in required
        if not any(b.track == t and b.arm == a for b in boot_rows)
    )
    arms_ok = not missing_arms
    # Headroom on a track = no optimizer significantly beats Base-Compute-Matched there
    # (95% CI lower bound of Opt - BCM <= 0). The comparative condition requires headroom on
    # EVERY track, or a significant excess regression above the Base-vs-Base noise floor.
    # (v2.0 used "fails to beat BCM by the full MDE on any track", which is nearly always true
    # at N=40/25 and made this condition vacuous.)
    headroom_by_track = {
        t: not any(b.beats_bcm_significantly for b in opt_boots if b.track == t)
        for t in tracks
    }
    headroom_all = bool(headroom_by_track) and all(headroom_by_track.values())
    has_sig_excess_reg = any(b.significant_excess_regression for b in opt_boots)
    comp_ok = arms_ok and bool(opt_boots) and (headroom_all or has_sig_excess_reg)

    total_labeled = len(resolved_labels)
    struct_counts: Counter[FailureCluster] = Counter()
    lever_votes: dict[FailureCluster, Counter[HarnessLever]] = {}
    for cl, lv in resolved_labels:
        if cl != FailureCluster.ONE_OFF_REASONING:
            struct_counts[cl] += 1
            lever_votes.setdefault(cl, Counter())[lv] += 1

    top_items = struct_counts.most_common(max_top)
    top3_sum = sum(cnt for _, cnt in top_items)
    conc_ratio = round(top3_sum / total_labeled, 4) if total_labeled else 0.0
    conc_ok = conc_ratio >= min_conc

    kappa_ok = (cohens_kappa is not None) and (cohens_kappa >= min_kappa)

    top_formatted = [
        (
            cl.value,
            cnt,
            round(cnt / total_labeled, 4),
            lever_votes[cl].most_common(1)[0][0].value,
        )
        for cl, cnt in top_items
    ]

    proceed = (
        arms_ok
        and gate1.passed
        and invariants_ok
        and comp_ok
        and conc_ok
        and kappa_ok
    )

    reasons: list[str] = []
    if not arms_ok:
        reasons.append("missing arm results: " + ", ".join(missing_arms))
    if not gate1.passed:
        reasons.append("Gate 1 setup reproduction failed")
    if not invariants_ok:
        reasons.append("executor substrate or judge model was not pinned across arms")
    if arms_ok and not comp_ok:
        reasons.append(
            "an optimizer significantly beats Base-Compute-Matched on at least one track "
            "and no optimizer shows significant excess regression"
        )
    if not conc_ok:
        reasons.append(
            f"top-{max_top} structural concentration ({conc_ratio * 100:.1f}%) < {min_conc * 100:.0f}%"
        )
    if not kappa_ok:
        k_str = "unlabeled" if cohens_kappa is None else f"{cohens_kappa:.2f}"
        reasons.append(f"blinded double-label Cohen's kappa ({k_str}) < {min_kappa:.2f}")

    if proceed:
        rationale = (
            f"GO TO PHASE 2: Gate 1 reproduced baselines; top-{len(top_items)} structural clusters "
            f"hold {conc_ratio * 100:.1f}% of failures (kappa={cohens_kappa:.2f}); and optimizers "
            "left comparative headroom vs. Base-Compute-Matched or showed significant excess regression."
        )
    else:
        rationale = "NO-GO (HOLD AT PHASE 1): " + "; ".join(reasons) + "."

    return Gate2ComparativeResult(
        proceed_to_phase2=proceed,
        gate1_passed=gate1.passed,
        invariants_pinned_ok=invariants_ok,
        cohens_kappa=cohens_kappa,
        kappa_ok=kappa_ok,
        top3_structural_concentration=conc_ratio,
        concentration_ok=conc_ok,
        comparative_gap_or_excess_regression_ok=comp_ok,
        top_structural_clusters=top_formatted,
        rationale=rationale,
        headroom_by_track=headroom_by_track,
        missing_arms=missing_arms,
    )


def render_v2_markdown_report(
    track_rows: list[TrackArmSummaryRow],
    noise_floors: dict[tuple[str, RegimeName], BaseNoiseFloor],
    boot_rows: list[BootstrapComparisonRow],
    gate1: Gate1ReproductionResult,
    gate2: Gate2ComparativeResult,
    manifest_sha256: str = "",
) -> str:
    """Render separate Code & Office tables, paired bootstrap CIs, and Gate 1 + Gate 2 outcomes."""
    lines = [
        "# Phase 1 v2 Compute-Matched Harness Audit Report (WorkBuddy-Bench)",
        "",
        f"- **Gate 1 (Published `Harness²` Setup Reproduction)**: **{'PASS' if gate1.passed else 'FAIL'}** — {gate1.rationale}",
        f"- **Gate 2 (Comparative Phase 2 Go/No-Go)**: **{'GO -> Phase 2' if gate2.proceed_to_phase2 else 'NO-GO / HOLD'}** — {gate2.rationale}",
    ]
    if manifest_sha256:
        lines.append(f"- **Sealed 65/65 Split SHA-256**: `{manifest_sha256}`")

    lines.extend(
        [
            "",
            "## 1. Per-Track Performance & Four-Bucket Compute Ledger (`Code` and `Office` Reported Separately)",
            "",
            "| Track | Regime | Arm | Tasks×Seeds | Score (±Seed SD) | Rule / Judge | #Steps | Off. Tok | Probe Tok | Exec Tok | Judge Tok | Cell USD | Pareto (Tot/Run) |",
            "| :--- | :--- | :--- | :---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |",
        ]
    )
    for r in track_rows:
        rj = (
            f"{r.mean_rule_score_pct:.1f} / —"
            if r.mean_judge_score_pct is None
            else f"{r.mean_rule_score_pct:.1f} / {r.mean_judge_score_pct:.1f}"
        )
        pf = (
            f"{'Y' if r.on_total_compute_pareto else 'N'}/"
            f"{'Y' if r.on_runtime_compute_pareto else 'N'}"
        )
        lines.append(
            f"| `{r.track}` | `{r.regime.value}` | `{r.arm.value}` | "
            f"{r.n_tasks}×{r.n_seeds} | **{r.mean_score_pct:.1f}** (±{r.seed_sd_pct:.1f}) | "
            f"{rj} | {r.mean_steps:.1f} | {r.mean_offline_amortized_tokens:,.0f} | "
            f"{r.mean_online_probe_tokens:,.0f} | {r.mean_runtime_exec_tokens:,.0f} | "
            f"{r.mean_judge_eval_tokens:,.0f} | ${r.total_cell_cost_usd:.2f} | {pf} |"
        )

    lines.extend(
        [
            "",
            "## 2. Task-Clustered Paired Bootstrap 95% CIs & `Base`-vs-`Base` Regression Noise Floor (`MDE = 10.0` pts)",
            "",
            "| Track | Regime | Arm | Δ vs `base` [95% CI] | Δ vs `base_compute_matched` [95% CI] | Obs. Reg. | `base` Noise Floor | Excess Reg. [95% CI] |",
            "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for b in boot_rows:
        lines.append(
            f"| `{b.track}` | `{b.regime.value}` | `{b.arm.value}` | "
            f"{b.delta_vs_base_pts:+.1f} [{b.delta_vs_base_ci95[0]:+.1f}, {b.delta_vs_base_ci95[1]:+.1f}] | "
            f"{b.delta_vs_bcm_pts:+.1f} [{b.delta_vs_bcm_ci95[0]:+.1f}, {b.delta_vs_bcm_ci95[1]:+.1f}] | "
            f"{b.observed_regression_rate * 100:.1f}% | {b.base_noise_floor_rate * 100:.1f}% | "
            f"{b.excess_regression_rate * 100:+.1f}% [{b.excess_regression_ci95[0] * 100:+.1f}%, {b.excess_regression_ci95[1] * 100:+.1f}%] |"
        )

    lines.extend(
        [
            "",
            "## 3. Blinded Structural Failure Clusters (Top 3 Concentration Check)",
            "",
            f"- **Blinded Inter-Annotator Agreement (Cohen's $\\kappa$)**: `{gate2.cohens_kappa if gate2.cohens_kappa is not None else 'PENDING_BLIND_LABELS'}`",
            f"- **Top-3 Structural Share**: `{gate2.top3_structural_concentration * 100:.1f}%` (Threshold: `>= 50.0%`)",
            "",
            "| Frozen Cluster | Count | Share | Candidate Phase 2 Lever |",
            "| :--- | ---: | ---: | :--- |",
        ]
    )
    for cname, cnt, share, lname in gate2.top_structural_clusters:
        lines.append(f"| `{cname}` | {cnt} | {share * 100:.1f}% | `{lname}` |")

    return "\n".join(lines) + "\n"
