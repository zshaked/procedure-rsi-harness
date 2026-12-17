"""Summarize the GPU-pod runs (G0-G2) into one small JSON that is safe to bring back.

It contains only counts, means, SDs and MDEs: no task text, trajectories or AppWorld outputs.

    python lab/gpu/summarize.py                # reads $LAB_RUNS_DIR (default ~/lab_runs)
    python lab/gpu/summarize.py --runs-dir DIR --out DIR/gpu_summary.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from power import tq  # noqa: E402


def load(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def mde(sigma: float, tasks: int, seeds: int, alpha: float = 0.05, power: float = 0.8) -> float:
    """Paired design, per-task difference of means over `seeds` runs per arm; task-effect SD 0."""
    df = tasks - 1
    return (tq(1 - alpha / 2, df) + tq(power, df)) * math.sqrt(2 * sigma ** 2 / seeds / tasks)


def variance(recs: list[dict]) -> dict:
    by = defaultdict(list)
    succ = defaultdict(list)
    for r in recs:
        by[r["task"]].append(float(r["score"]))
        succ[r["task"]].append(1 if r.get("success") else 0)
    rep = {t: v for t, v in by.items() if len(v) >= 2}
    if len(rep) < 2:
        return {"runs": len(recs), "note": "fewer than 2 tasks with repeats"}
    sigma = math.sqrt(st.mean(st.variance(v) for v in rep.values()))
    means = [st.mean(v) for v in rep.values()]
    flips = sum(1 for t in rep if len(set(succ[t])) > 1)
    zero_var = sum(1 for v in rep.values() if max(v) == min(v))
    return {
        "runs": sum(len(v) for v in rep.values()),
        "tasks_with_repeats": len(rep),
        "runs_per_task_median": st.median(len(v) for v in rep.values()),
        "mean_score": round(st.mean(means), 4),
        "run_sd_within_task": round(sigma, 4),
        "task_mean_sd": round(st.stdev(means), 4),
        "tasks_flipping_success": flips,
        "tasks_zero_variance": zero_var,
        "mde_paired": {f"{n}_tasks": {f"{s}_seeds": round(mde(sigma, n, s), 4) for s in (1, 3, 5, 10)}
                       for n in (30, 60, 100)},
        "kill_rule_mde_30x3_le_0.05": mde(sigma, 30, 3) <= 0.05,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-dir", default=os.environ.get("LAB_RUNS_DIR", str(Path.home() / "lab_runs")))
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    rd = Path(a.runs_dir).expanduser()
    recs = [r for r in load(rd / "appworld" / "runs.jsonl") if r.get("completed") and r.get("score") is not None]
    gpu = [r for r in recs if str(r.get("tag", "")).startswith("gpu_")]
    out = {"models": sorted({str(r.get("model")) for r in gpu}),
           "temperature_field_seen": sorted({str(r.get("temperature")) for r in gpu if "temperature" in r})}
    smoke = [r for r in gpu if r["tag"] == "gpu_smoke"]
    out["G0_smoke"] = {"runs": len(smoke), "mean_score": round(st.mean(r["score"] for r in smoke), 4) if smoke else None,
                       "errors": sum(1 for r in load(rd / "appworld" / "runs.jsonl")
                                     if r.get("tag") == "gpu_smoke" and r.get("error"))}
    for tag in ("gpu_noise_b1", "gpu_noise_batched"):
        p = rd / "appworld" / "edit_test" / tag / "noise_result.json"
        out[f"G1_{tag}"] = json.loads(p.read_text()) if p.is_file() else None
    g1 = out.get("G1_gpu_noise_b1") or {}
    bt = g1.get("by_temperature", {}) if isinstance(g1, dict) else {}
    if bt.get("0") and bt.get("default") and bt["0"].get("mean_abs_diff_between_repeats") is not None:
        t0, td = bt["0"]["mean_abs_diff_between_repeats"], bt["default"]["mean_abs_diff_between_repeats"]
        out["G1_pass_batch1"] = bool(t0 < 0.08 and (td is None or t0 <= td / 3))
    var = [r for r in gpu if r["tag"].startswith("gpu_var30x10_s")]
    out["G2_variance_default_temp"] = variance(var) if var else None
    e = rd / "appworld" / "edit_test" / "gpu_edit6" / "result.json"
    if e.is_file():
        res = json.loads(e.read_text())
        out["G3_edits"] = {"kept_tasks": res.get("kept_tasks"), "edit_repeats": res.get("edit_repeats"),
                           "repeat_noise_mean_abs": res.get("repeat_noise_mean_abs"),
                           "edits": {k: {kk: v.get(kk) for kk in ("n", "runs", "mean_delta", "ci95")}
                                     for k, v in res.get("edits", {}).items()}}
    text = json.dumps(out, indent=1)
    if a.out:
        Path(a.out).expanduser().write_text(text)
    print(text)


if __name__ == "__main__":
    main()
