"""Print the trained-reviewer results (results/reviewer_Q*.json) as tables, and save a combined summary."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SUF = ("_" + sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1] != "perfect" else ""
R = {p: json.loads((HERE / "results" / f"reviewer_{p}{SUF}.json").read_text()) for p in ("Q1", "Q2", "Q3", "Q4")
     if (HERE / "results" / f"reviewer_{p}{SUF}.json").exists()}
SIZES = [25, 50, 100, 200, 400, 800, 1600, 4000]


def mean(pols, path, key):
    v = []
    for p in pols:
        x = R[p]
        for k in path:
            x = x.get(str(k), {}) if isinstance(x, dict) else {}
        if key in x:
            v.append(x[key])
    return float(np.mean(v)) if len(v) == len(pols) else float("nan")


def table(pols):
    out = {"policies": pols, "single_error_rate": float(np.mean([np.mean(list(R[p]["error_rate"].values())) for p in pols]))}
    out["decision_accuracy_runs"] = float(np.mean([R[p].get("decision_accuracy_runs", float("nan")) for p in pols]))
    print(f"\n===== {'/'.join(pols)}   mean error rate of one run: {100*out['single_error_rate']:.2f}%   decision-only accuracy of one run: {out['decision_accuracy_runs']:.3f} =====")
    print("committee (no training)        AUROC   top5%  top10%  flagged  caught  acc.unflagged")
    out["committee"] = {}
    for K in (2, 3, 6):
        if np.isnan(mean(pols, ["committee", K], "auc")):
            continue
        row = {k: mean(pols, ["committee", K], k) for k in ("auc", "r05", "r10", "flag", "caught", "acc_unflagged")}
        out["committee"][K] = row
        print(f"  {K-1} other run(s)                {row['auc']:.3f}  {100*row['r05']:5.1f}  {100*row['r10']:6.1f}  {100*row['flag']:6.1f}%  {100*row['caught']:5.1f}%  {row['acc_unflagged']:.4f}")
    for kind in ("rf", "gb"):
        print(f"imitator [{kind}] (n history replies)  AUROC   top5%  top10%  flagged  caught  acc.unflagged   alone")
        out[f"imitator_{kind}"] = {}
        for n in SIZES:
            row = {k: mean(pols, ["imitator", f"{n}|{kind}"], k) for k in ("auc", "r05", "r10", "flag", "caught", "acc_unflagged", "policy_accuracy", "decision_accuracy")}
            out[f"imitator_{kind}"][n] = row
            print(f"  n={n:<5d}                      {row['auc']:.3f}  {100*row['r05']:5.1f}  {100*row['r10']:6.1f}  {100*row['flag']:6.1f}%  {100*row['caught']:5.1f}%  {row['acc_unflagged']:.4f}        {row['policy_accuracy']:.3f}  dec {row['decision_accuracy']:.3f}")
        print(f"error model [{kind}] (n verified answers) AUROC   top5%  top10%   errors in training set")
        out[f"error_model_{kind}"] = {}
        for n in SIZES:
            row = {k: mean(pols, ["error_model", f"{n}|{kind}"], k) for k in ("auc", "r05", "r10", "positives")}
            out[f"error_model_{kind}"][n] = row
            print(f"  n={n:<5d}                      {row['auc']:.3f}  {100*row['r05']:5.1f}  {100*row['r10']:6.1f}   {row['positives']:.1f}")
        print(f"imitator [{kind}] + other runs: flagged / caught / acc.unflagged")
        out[f"combo_{kind}"] = {}
        for n in (100, 400, 1600, 4000):
            cells = []
            for extra in (1, 2):
                row = {k: mean(pols, ["combo", f"{n}|{kind}|{extra}"], k) for k in ("flag", "caught", "acc_unflagged")}
                out[f"combo_{kind}"][f"{n}+{extra}"] = row
                cells.append(f"+{extra} run: {100*row['flag']:5.1f}% / {100*row['caught']:5.1f}% / {row['acc_unflagged']:.4f}")
            print(f"  n={n:<5d} " + "    ".join(cells))
    return out


summary = {}
if all(p in R for p in ("Q2", "Q3", "Q4")):
    summary["Q2-Q4"] = table(["Q2", "Q3", "Q4"])
for p in R:
    summary[p] = table([p])
(HERE / "results" / f"reviewer_summary{SUF}.json").write_text(json.dumps(summary, indent=1))
