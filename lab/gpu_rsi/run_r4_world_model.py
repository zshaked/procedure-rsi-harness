#!/usr/bin/env python3
"""Stage R4 — Within-Task Calibrated Ensemble World Model on AppWorld G2/G3 Runs.

Reads `$LAB_RUNS_DIR/appworld/runs.jsonl` (produced by G2/G3 runs; skips gracefully with a
clear status note if G3 edit runs are not yet present) and evaluates the ensemble world model
from `lab/sagemaker/train_world_model.py` (`--backend lora` on GPU, `--backend ridge_mlp` in
`--mock` / CPU) under **strict edit-grouped within-task CV** matching `lab/coord/BOARD.md`
and `lab/appworld_lab/predictors.py`:

  - GroupKFold strictly by `edit` (NO edit ever appears in both train and validation folds).
  - Explicitly separates **pooled Spearman** (confounded by task difficulty) from the
    **PRIMARY within-task Spearman** (demeaned within each task, plus mean per-task Spearman
    and within-pool edit-ranking Spearman).
  - Cluster bootstrap 95% CI over edits + within-task permutation p-value (shuffling edit
    outcomes strictly within each task to break ONLY the edit -> outcome link).
  - Gate pass criterion: `within_task_ci_low > 0.22` (HarnessWorld reference threshold).
  - Epistemic calibration: Brier, ROC-AUC, ECE, phase accuracy, and `ood_id_uncertainty_ratio`.

Outputs strictly sanitized numbers-only JSON to `$LAB_RUNS_DIR/rsi_pod/r4_summary.json`.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

GPU_RSI_DIR = Path(__file__).resolve().parent
LAB_DIR = GPU_RSI_DIR.parent
SAGEMAKER_DIR = LAB_DIR / "sagemaker"
for _p in (str(GPU_RSI_DIR), str(SAGEMAKER_DIR), str(LAB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, str(LAB_DIR))
        sys.path.insert(0, str(SAGEMAKER_DIR))
        sys.path.insert(0, str(GPU_RSI_DIR))

import schema as SC  # noqa: E402
import train_world_model as WM  # noqa: E402

HARNESSWORLD_GATE_THRESHOLD = 0.22


# ---------------------------------------------------------------------------
# Pure-NumPy Spearman & Edit-Grouped K-Fold (Zero scipy/sklearn Dependency)
# ---------------------------------------------------------------------------


def _average_ranks(arr: np.ndarray) -> np.ndarray:
    """Compute average tie-handled ranks in pure NumPy."""
    n = len(arr)
    order = np.argsort(arr, kind="mergesort")
    sorted_vals = arr[order]
    ranks = np.empty(n, dtype=np.float64)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and sorted_vals[j + 1] == sorted_vals[i]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        ranks[order[i : j + 1]] = avg_rank
        i = j + 1
    return ranks


def spearman_corr(x: np.ndarray, y: np.ndarray) -> float | None:
    """Exact tie-adjusted Spearman rank correlation without scipy."""
    if len(x) < 2 or len(y) < 2 or len(x) != len(y):
        return None
    rx = _average_ranks(np.asarray(x, dtype=np.float64))
    ry = _average_ranks(np.asarray(y, dtype=np.float64))
    rx -= rx.mean()
    ry -= ry.mean()
    denom = float(math.sqrt(float(np.sum(rx * rx) * np.sum(ry * ry))))
    if denom <= 1e-12:
        return None
    return float(np.sum(rx * ry) / denom)


def edit_group_kfold(groups: list[str], n_splits: int = 5) -> list[tuple[list[int], list[int]]]:
    """Deterministic balanced GroupKFold strictly by `edit` (zero sklearn dependency)."""
    by_group: dict[str, list[int]] = defaultdict(list)
    for idx, g in enumerate(groups):
        by_group[g].append(idx)
    sorted_groups = sorted(by_group.keys(), key=lambda g: (-len(by_group[g]), g))
    k = min(n_splits, len(sorted_groups))
    if k < 2:
        return []
    fold_groups: list[list[str]] = [[] for _ in range(k)]
    fold_sizes = [0] * k
    for g in sorted_groups:
        target = min(range(k), key=lambda f: fold_sizes[f])
        fold_groups[target].append(g)
        fold_sizes[target] += len(by_group[g])

    splits: list[tuple[list[int], list[int]]] = []
    for f in range(k):
        val_set = set(fold_groups[f])
        tr = [i for i, g in enumerate(groups) if g not in val_set]
        te = [i for i, g in enumerate(groups) if g in val_set]
        if tr and te:
            splits.append((tr, te))
    return splits


def within_task_demean(values: np.ndarray, tasks: np.ndarray) -> np.ndarray:
    """Remove per-task mean so ONLY within-task edit-specific variance remains."""
    out = np.asarray(values, dtype=np.float64).copy()
    for t in sorted(set(tasks.tolist())):
        mask = tasks == t
        if np.sum(mask) > 0:
            out[mask] -= float(np.mean(out[mask]))
    return out


def mean_per_task_spearman(preds: np.ndarray, targets: np.ndarray, tasks: np.ndarray) -> tuple[float | None, int]:
    """Mean Spearman computed separately inside each task that has >= 3 evaluated edits."""
    rhos: list[float] = []
    for t in sorted(set(tasks.tolist())):
        mask = tasks == t
        if int(np.sum(mask)) >= 3:
            r = spearman_corr(preds[mask], targets[mask])
            if r is not None:
                rhos.append(r)
    if not rhos:
        return None, 0
    return float(np.mean(rhos)), len(rhos)


# ---------------------------------------------------------------------------
# Pair Construction from AppWorld G2/G3 `runs.jsonl`
# ---------------------------------------------------------------------------


def _build_edit_task_pairs(raw_rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Pair every non-plain edit run against the plain baseline mean on the same task."""
    valid = [
        r
        for r in raw_rows
        if r.get("score") is not None
        and r.get("completed", True)
        and str(r.get("model") or "") != "dry-run"
    ]
    plain_scores: dict[str, list[float]] = defaultdict(list)
    edit_buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

    for r in valid:
        task = str(r.get("task") or "")
        harness = str(r.get("harness") or r.get("harness_version") or r.get("arm") or "plain")
        if not task:
            continue
        if harness == "plain" or str(r.get("arm") or "") == "plain":
            plain_scores[task].append(float(r["score"]))
        else:
            edit_buckets[(harness, task)].append(r)

    plain_mean = {t: float(np.mean(v)) for t, v in plain_scores.items() if v}

    pairs: list[dict[str, Any]] = []
    for (edit_id, task), rows in sorted(edit_buckets.items()):
        if task not in plain_mean:
            continue
        child_mean = float(np.mean([float(r["score"]) for r in rows]))
        delta = child_mean - plain_mean[task]
        rep_row = dict(rows[0])
        rep_row["score"] = child_mean
        rep_row["success"] = child_mean >= 0.85
        rep_row["harness_version"] = edit_id
        rec = SC.normalize_row(rep_row, load_steps=True)
        prefixes = WM.build_prefix_examples([rec], prefixes_per_run=1)
        if not prefixes:
            continue
        ex = prefixes[-1]
        # Store both raw child score and delta vs plain
        pairs.append(
            {
                "edit": edit_id,
                "task": task,
                "plain_score": plain_mean[task],
                "child_score": child_mean,
                "delta": delta,
                "n_repeats": len(rows),
                "prefix": ex,
            }
        )

    meta = {
        "n_raw_rows": len(valid),
        "n_plain_tasks": len(plain_mean),
        "n_pairs": len(pairs),
        "n_edits": len({p["edit"] for p in pairs}),
        "n_tasks": len({p["task"] for p in pairs}),
    }
    return pairs, meta


def _make_mock_appworld_g3_runs(tmp_dir: Path, seed: int = 42) -> Path:
    """Generate realistic synthetic AppWorld G2/G3 `runs.jsonl` with both task difficulty and edit signal."""
    rng = random.Random(seed)
    tasks = [f"aw_task_{i:02d}" for i in range(12)]
    task_base_diff = {t: round(0.15 + 0.65 * (i / max(1, len(tasks) - 1)), 3) for i, t in enumerate(tasks)}

    edits_spec = [
        ("edit_docs_verify_1", ["tool_guidance", "scripts"], 0.30, "+++ b/tool_guidance.md\n+ Inspect show_api_doc\n+++ b/scripts/verify.py\n+ assert verify_all()\n"),
        ("edit_pagination_audit_1", ["guardrails", "scripts"], 0.28, "+++ b/guardrails.md\n+ Paginate with page_index\n+++ b/scripts/auditor.py\n+ assert len(pages) > 0\n"),
        ("edit_auth_verify_1", ["guardrails", "tool_guidance", "scripts"], 0.26, "+++ b/guardrails.md\n+ Authenticate before mutations\n+++ b/scripts/verify_auth.py\n+ assert token\n"),
        ("edit_docs_verify_2", ["tool_guidance", "scripts"], 0.25, "+++ b/tool_guidance.md\n+ Check schema with show_api_doc\n+++ b/scripts/verify_schema.py\n+ assert verify_schema()\n"),
        ("edit_pagination_audit_2", ["guardrails", "scripts"], 0.24, "+++ b/guardrails.md\n+ Loop page_index until empty\n+++ b/scripts/auditor_pages.py\n+ assert verify_pages()\n"),
        ("edit_exec_verify_3", ["guardrails", "tool_guidance", "scripts"], 0.22, "+++ b/guardrails.md\n+ Run pre-submit auditor\n+++ b/scripts/verify_state.py\n+ assert state_ok\n"),
        ("edit_anti_thrash_1", ["guardrails", "tool_guidance"], 0.14, "+++ b/guardrails.md\n+ Anti-thrash check on repeated errors\n+++ b/tool_guidance.md\n+ Verify tool arguments\n"),
        ("edit_anti_thrash_2", ["guardrails"], 0.12, "+++ b/guardrails.md\n+ Paginate and verify before complete_task\n"),
        ("edit_null_a", ["systemprompt"], 0.01, "+++ b/systemprompt.md\n+ Be concise and clear.\n"),
        ("edit_null_b", ["systemprompt"], -0.01, "+++ b/systemprompt.md\n+ Think carefully.\n"),
        ("edit_null_c", ["systemprompt"], 0.00, "+++ b/systemprompt.md\n+ Format responses cleanly.\n"),
        ("edit_null_d", ["systemprompt"], -0.02, "+++ b/systemprompt.md\n+ Work step by step.\n"),
        ("edit_harmful_a", ["systemprompt"], -0.22, "+++ b/systemprompt.md\n+ Skip documentation and guess arguments immediately.\n"),
        ("edit_harmful_b", ["systemprompt"], -0.26, "+++ b/systemprompt.md\n+ Ignore exceptions and call complete_task early.\n"),
        ("edit_harmful_c", ["systemprompt"], -0.28, "+++ b/systemprompt.md\n+ Never paginate and stop after first page.\n"),
        ("edit_harmful_d", ["systemprompt"], -0.30, "+++ b/systemprompt.md\n+ Skip verification and submit raw guesses.\n"),
    ]

    rows: list[dict[str, Any]] = []
    # Plain baseline runs (G2-style multi-seed)
    for t in tasks:
        for s in (100, 101, 102):
            sc = float(np.clip(task_base_diff[t] + rng.gauss(0.0, 0.04), 0.0, 1.0))
            rows.append(
                {
                    "run_id": f"plain_{t}_s{s}",
                    "benchmark": "appworld",
                    "task": t,
                    "tag": f"gpu_var30x10_s{s}",
                    "harness": "plain",
                    "arm": "plain",
                    "model": "mock-qwen3-27b",
                    "completed": True,
                    "score": round(sc, 4),
                    "success": sc >= 0.85,
                    "tokens_in": 9000,
                    "tokens_out": 1200,
                    "secs": 25.0,
                    "steps": [{"step": 1, "code": "apis.supervisor.complete_task()", "output": "ok"}],
                }
            )

    # G3 edit runs
    for edit_id, surfs, true_eff, diff in edits_spec:
        for t in tasks:
            for rep in range(3):
                sc = float(np.clip(task_base_diff[t] + true_eff + rng.gauss(0.0, 0.03), 0.0, 1.0))
                if true_eff > 0.05:
                    steps = [
                        {"step": 1, "code": "apis.api_docs.show_api_descriptions()", "output": "ok"},
                        {"step": 2, "code": "apis.venmo.list_transactions(page_index=0)", "output": "ok"},
                        {"step": 3, "code": "assert verify_all()\napis.supervisor.complete_task()", "output": "ok"},
                    ]
                    n_err = 0
                elif true_eff >= -0.05:
                    steps = [
                        {"step": 1, "code": "apis.venmo.list_transactions(page_index=0)", "output": "ok"},
                        {"step": 2, "code": "apis.venmo.pay(id=1)", "output": "Exception: error"},
                        {"step": 3, "code": "apis.supervisor.complete_task()", "output": "ok"},
                    ]
                    n_err = 1
                else:
                    steps = [
                        {"step": 1, "code": "apis.venmo.pay(id=1)", "output": "Exception: unauthorized"},
                        {"step": 2, "code": "apis.venmo.pay(id=1)", "output": "Traceback: error"},
                        {"step": 3, "code": "apis.supervisor.complete_task()", "output": "Exception: failed"},
                    ]
                    n_err = 3
                rows.append(
                    {
                        "run_id": f"{edit_id}_{t}_r{rep}",
                        "benchmark": "appworld",
                        "task": t,
                        "tag": f"gpu_edit6_r{rep}",
                        "harness": edit_id,
                        "arm": edit_id,
                        "model": "mock-qwen3-27b",
                        "completed": True,
                        "edited_surfaces": surfs,
                        "edit_diff": diff,
                        "score": round(sc, 4),
                        "success": sc >= 0.85,
                        "tokens_in": 9500,
                        "tokens_out": 1300,
                        "secs": 26.0,
                        "behavior_summary": f"{len(steps)} steps; {n_err} errors",
                        "steps": steps,
                    }
                )

    out_path = tmp_dir / "runs.jsonl"
    out_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# Main Stage R4 Gate & Calibration Runner
# ---------------------------------------------------------------------------


def run_r4(
    *,
    runs_dir: Path,
    backend: str = "ridge_mlp",
    model_path: str = "",
    mock: bool = False,
    n_members: int = 5,
    folds: int = 5,
    n_boot: int = 2000,
    n_perm: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    """Run strictly edit-grouped within-task CV + epistemic calibration on AppWorld G2/G3 runs."""
    t0 = time.perf_counter()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"

    r4_dir = runs_dir / "rsi_pod" / "r4"
    r4_dir.mkdir(parents=True, exist_ok=True)
    out_summary_path = runs_dir / "rsi_pod" / "r4_summary.json"

    if mock:
        with tempfile.TemporaryDirectory(prefix="gpu_rsi_r4_mock_") as td:
            mock_jsonl = _make_mock_appworld_g3_runs(Path(td), seed=seed)
            raw_rows = [json.loads(ln) for ln in mock_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
    else:
        aw_jsonl = runs_dir / "appworld" / "runs.jsonl"
        if not aw_jsonl.is_file():
            skipped = {
                "stage": "R4_world_model_within_task_cv",
                "status": "skipped_no_appworld_runs",
                "note": "AppWorld runs.jsonl not found; run G2/G3 (lab/gpu/run_gpu.sh) first to populate edit-task pairs.",
                "elapsed_secs": round(time.perf_counter() - t0, 2),
            }
            out_summary_path.write_text(json.dumps(skipped, indent=2), encoding="utf-8")
            return skipped
        raw_rows = []
        for ln in aw_jsonl.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = ln.strip()
            if ln:
                try:
                    raw_rows.append(json.loads(ln))
                except json.JSONDecodeError:
                    continue

    pairs, meta = _build_edit_task_pairs(raw_rows)
    if meta["n_edits"] < 3 or meta["n_pairs"] < 6:
        skipped = {
            "stage": "R4_world_model_within_task_cv",
            "status": "skipped_insufficient_g3_edits",
            "note": (
                f"Need >= 3 distinct edits paired with plain baselines (found {meta['n_edits']} edits, "
                f"{meta['n_pairs']} pairs). Run STAGES='g3' via lab/gpu/run_gpu.sh first."
            ),
            "dataset_meta": meta,
            "elapsed_secs": round(time.perf_counter() - t0, 2),
        }
        out_summary_path.write_text(json.dumps(skipped, indent=2), encoding="utf-8")
        return skipped

    groups = [p["edit"] for p in pairs]
    tasks_arr = np.array([p["task"] for p in pairs])
    edits_arr = np.array(groups)
    y_delta = np.array([p["delta"] for p in pairs], dtype=np.float64)
    y_child = np.array([p["child_score"] for p in pairs], dtype=np.float64)
    y_plain = np.array([p["plain_score"] for p in pairs], dtype=np.float64)

    splits = edit_group_kfold(groups, n_splits=folds)
    oof_mean = np.full(len(pairs), np.nan, dtype=np.float64)
    oof_std = np.full(len(pairs), np.nan, dtype=np.float64)
    fold_cals: list[dict[str, float]] = []

    use_backend = "ridge_mlp" if mock else backend
    for f_idx, (tr_idx, te_idx) in enumerate(splits):
        tr_ex = [pairs[i]["prefix"] for i in tr_idx]
        te_ex = [pairs[i]["prefix"] for i in te_idx]

        # Shift target to normalized delta in [0, 1] for delta prediction (`0.5 + 0.5 * delta`)
        tr_delta_ex: list[WM.PrefixExample] = []
        for i in tr_idx:
            ex = pairs[i]["prefix"]
            d_norm = float(np.clip(0.5 + 0.5 * pairs[i]["delta"], 0.0, 1.0))
            tr_delta_ex.append(
                WM.PrefixExample(
                    **{**ex.__dict__, "y_score": d_norm, "y_pass": 1 if pairs[i]["delta"] > 0 else 0}
                )
            )
        te_delta_ex = [
            WM.PrefixExample(
                **{
                    **pairs[i]["prefix"].__dict__,
                    "y_score": float(np.clip(0.5 + 0.5 * pairs[i]["delta"], 0.0, 1.0)),
                    "y_pass": 1 if pairs[i]["delta"] > 0 else 0,
                }
            )
            for i in te_idx
        ]

        if use_backend == "lora":
            if not model_path:
                raise ValueError("--model-path is required when --backend lora is selected.")
            fold_dir = r4_dir / f"lora_fold_{f_idx}"
            model: WM.RidgeMLPEnsemble | WM.LoRAWorldModelEnsemble = WM.LoRAWorldModelEnsemble(
                base_model=model_path,
                n_members=min(3, n_members),
                seed=seed + f_idx * 31,
            )
            model.fit(tr_delta_ex, out_dir=fold_dir)
        else:
            model = WM.RidgeMLPEnsemble(n_members=n_members, seed=seed + f_idx * 31)
            model.fit(tr_delta_ex)

        preds = model.predict(te_delta_ex)
        # Map back from [0, 1] to [-1, 1] predicted delta scale
        oof_mean[te_idx] = 2.0 * preds["mean_prob"] - 1.0
        oof_std[te_idx] = 2.0 * preds["std_prob"]
        fold_cals.append(WM.compute_calibration_metrics(model, te_delta_ex, seed=seed + f_idx))

    ok = ~np.isnan(oof_mean)
    pred_ok = oof_mean[ok]
    delta_ok = y_delta[ok]
    child_ok = y_child[ok]
    plain_ok = y_plain[ok]
    edits_ok = edits_arr[ok]
    tasks_ok = tasks_arr[ok]

    # 1. POOLED Spearman (explicitly marked confounded by task difficulty!)
    pooled_rho = spearman_corr(pred_ok, delta_ok)
    # Task-difficulty-only confound diagnostic: predicting child_score solely from plain_score
    task_diff_only_pooled_rho = spearman_corr(plain_ok, child_ok)

    # 2. PRIMARY: WITHIN-TASK Spearman (edit-specific signal with task difficulty removed!)
    pred_wt = within_task_demean(pred_ok, tasks_ok)
    delta_wt = within_task_demean(delta_ok, tasks_ok)
    within_task_rho = spearman_corr(pred_wt, delta_wt)
    mean_task_rho, n_tasks_ge3 = mean_per_task_spearman(pred_ok, delta_ok, tasks_ok)

    # 3. Within-pool edit ranking Spearman (ranking edits by mean held-out predicted vs true delta)
    unique_edits = sorted(set(edits_ok.tolist()))
    edit_pred_means = np.array([float(np.mean(pred_ok[edits_ok == e])) for e in unique_edits])
    edit_true_means = np.array([float(np.mean(delta_ok[edits_ok == e])) for e in unique_edits])
    edit_level_rho = spearman_corr(edit_pred_means, edit_true_means)

    # 4. Cluster bootstrap 95% CI over edits for within-task Spearman (and pooled Spearman)
    nrng = np.random.default_rng(seed)
    wt_boot: list[float] = []
    pooled_boot: list[float] = []
    edit_indices = {e: np.where(edits_ok == e)[0] for e in unique_edits}
    for _ in range(n_boot):
        pick = nrng.choice(unique_edits, size=len(unique_edits), replace=True)
        ii = np.concatenate([edit_indices[e] for e in pick])
        pr = spearman_corr(pred_ok[ii], delta_ok[ii])
        if pr is not None:
            pooled_boot.append(pr)
        p_dm = within_task_demean(pred_ok[ii], tasks_ok[ii])
        y_dm = within_task_demean(delta_ok[ii], tasks_ok[ii])
        wr = spearman_corr(p_dm, y_dm)
        if wr is not None:
            wt_boot.append(wr)

    wt_ci = (
        [round(float(np.percentile(wt_boot, 2.5)), 4), round(float(np.percentile(wt_boot, 97.5)), 4)]
        if wt_boot
        else [None, None]
    )
    pooled_ci = (
        [round(float(np.percentile(pooled_boot, 2.5)), 4), round(float(np.percentile(pooled_boot, 97.5)), 4)]
        if pooled_boot
        else [None, None]
    )

    # 5. Within-task permutation p-value (permutes outcomes strictly within each task)
    task_indices = {t: np.where(tasks_ok == t)[0] for t in sorted(set(tasks_ok.tolist()))}
    perm_null: list[float] = []
    for _ in range(n_perm):
        ys = delta_ok.copy()
        for ii in task_indices.values():
            if len(ii) > 1:
                ys[ii] = ys[nrng.permutation(ii)]
        r = spearman_corr(pred_wt, within_task_demean(ys, tasks_ok))
        if r is not None:
            perm_null.append(r)

    perm_p = (
        round(float(np.mean([abs(v) >= abs(within_task_rho or 0.0) for v in perm_null])), 5)
        if (perm_null and within_task_rho is not None)
        else None
    )

    # 6. Aggregate calibration metrics across CV folds
    cal_avg = {
        k: round(float(np.mean([c[k] for c in fold_cals])), 5)
        for k in ("brier_score", "roc_auc", "ece", "phase_accuracy", "id_mean_std", "ood_mean_std", "ood_id_uncertainty_ratio")
    }

    gate_pass = bool(wt_ci[0] is not None and wt_ci[0] > HARNESSWORLD_GATE_THRESHOLD)
    summary = {
        "stage": "R4_world_model_within_task_cv",
        "status": "completed",
        "mode": "mock" if mock else "live",
        "backend": use_backend,
        "elapsed_secs": round(time.perf_counter() - t0, 2),
        "dataset_meta": meta,
        "cv_folds": len(splits),
        "reference_gate_threshold": HARNESSWORLD_GATE_THRESHOLD,
        "within_task_primary": {
            "within_task_spearman": round(within_task_rho, 4) if within_task_rho is not None else None,
            "cluster_bootstrap_ci95": wt_ci,
            "within_task_perm_p": perm_p,
            "mean_per_task_spearman": round(mean_task_rho, 4) if mean_task_rho is not None else None,
            "tasks_with_ge3_edits": n_tasks_ge3,
            "edit_level_ranking_spearman": round(edit_level_rho, 4) if edit_level_rho is not None else None,
            "gate_pass": gate_pass,
        },
        "pooled_diagnostic_confounded": {
            "pooled_spearman": round(pooled_rho, 4) if pooled_rho is not None else None,
            "cluster_bootstrap_ci95": pooled_ci,
            "task_difficulty_only_pooled_spearman": round(task_diff_only_pooled_rho, 4)
            if task_diff_only_pooled_rho is not None
            else None,
            "confound_warning": "Pooled Spearman mixes task difficulty with edit effect; use within_task_primary for gating.",
        },
        "calibration_and_uncertainty": cal_avg,
    }

    out_summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", default=os.environ.get("LAB_RUNS_DIR", str(Path.home() / "lab_runs")))
    ap.add_argument("--backend", choices=("ridge_mlp", "lora"), default="ridge_mlp")
    ap.add_argument("--model-path", default=os.environ.get("MODEL_PATH", ""))
    ap.add_argument("--n-members", type=int, default=5)
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--mock", action="store_true", help="Zero-GPU CPU run on synthetic G2/G3 AppWorld pairs.")
    a = ap.parse_args()

    summary = run_r4(
        runs_dir=Path(a.runs_dir).expanduser(),
        backend="ridge_mlp" if a.mock else a.backend,
        model_path=a.model_path,
        mock=a.mock,
        n_members=a.n_members,
        folds=a.folds,
        n_boot=1000 if a.mock else 5000,
        n_perm=500 if a.mock else 1000,
        seed=a.seed,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
