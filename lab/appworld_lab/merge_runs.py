"""Merge AppWorld run records from several pods and report the variance breakdown (zero spend).

Each pod's queue runner writes a sanitized export (lab_export_*.tar.gz, from lab/export_results.py)
holding appworld_runs.jsonl: one line per run, numbers only. Give this script those tarballs or the
jsonl files themselves:

    python lab/appworld_lab/merge_runs.py pod0.tar.gz pod1.tar.gz ... --out merged_runs.jsonl \
        --prefix wm_noise --prefix wm_var

It dedupes runs (tag, task, seed, harness), drops budget-stopped and errored runs, and per tag
prefix and temperature reports:
  sigma_run  pooled within-task SD between repeats of the same task (the run noise);
  task_sd    SD of per-task mean scores (how much tasks differ);
  mean |diff| between repeats, tasks with identical repeats, mean score;
  an MDE table for a paired two-arm design (alpha 0.05, power 0.8; lab/power.py formula,
  task_sd 0: the difference of two arms on the same task removes task difficulty).
The merged jsonl can be appended to $LAB_RUNS_DIR/appworld/runs.jsonl so lab/power.py can use it as
a noise source (records carry model and temperature).
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import statistics as st
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import power  # noqa: E402


def read_any(p: Path) -> list[dict]:
    if p.suffixes[-2:] == [".tar", ".gz"] or p.suffix == ".tgz":
        with tarfile.open(p) as tf:
            m = [x for x in tf.getmembers() if x.name.endswith("/appworld_runs.jsonl")]
            text = "".join(tf.extractfile(x).read().decode() for x in m)
    else:
        text = p.read_text()
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def merge(paths: list[Path]) -> list[dict]:
    seen = {}
    for p in paths:
        for r in read_any(p):
            seen[(r.get("tag"), r.get("task"), r.get("seed"), r.get("harness"))] = r
    return list(seen.values())


def breakdown(rows: list[dict], prefix: str) -> dict:
    out = {}
    use = [r for r in rows if str(r.get("tag", "")).startswith(prefix) and not r.get("error")
           and r.get("score") is not None]
    for (model, temp), grp in itertools.groupby(sorted(use, key=lambda r: (str(r.get("model")), str(r.get("temperature")))),
                                                key=lambda r: (r.get("model"), r.get("temperature"))):
        by = {}
        for r in grp:
            by.setdefault(r["task"], []).append(float(r["score"]))
        rep = {t: v for t, v in by.items() if len(v) >= 2}
        if not rep:
            continue
        dof = sum(len(v) - 1 for v in rep.values())
        sigma = math.sqrt(sum(sum((x - st.mean(v)) ** 2 for x in v) for v in rep.values()) / dof) if dof else 0.0
        means = [st.mean(v) for v in by.values()]
        diffs = [abs(x - y) for v in rep.values() for x, y in itertools.combinations(v, 2)]
        mde = {}
        for n in (20, 40, 60, 90):
            for s in (1, 3, 5, 10):
                mde[f"{n}x{s}"] = round((power.tq(0.975, n - 1) + power.tq(0.8, n - 1)) * math.sqrt(2 * sigma ** 2 / s)
                                        / math.sqrt(n), 3)
        tl = temp if temp in ("unrecorded",) else power.temperature_label(temp)
        out[f"{model}|temperature={tl}"] = {
            "runs": sum(len(v) for v in by.values()), "tasks": len(by), "tasks_with_repeats": len(rep),
            "sigma_run": round(sigma, 4), "task_sd": round(st.pstdev(means), 4) if len(means) > 1 else None,
            "mean_abs_diff_between_repeats": round(st.mean(diffs), 4),
            "tasks_identical": sum(1 for v in rep.values() if max(v) == min(v)),
            "mean_score": round(st.mean(x for v in by.values() for x in v), 4),
            "mde_paired_tasks_x_runs_per_arm": mde}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", type=Path)
    ap.add_argument("--prefix", action="append", default=[], help="tag prefix to analyse (repeatable)")
    ap.add_argument("--out", type=Path, help="write the merged, deduped runs here (jsonl)")
    a = ap.parse_args()
    rows = merge(a.inputs)
    if a.out:
        a.out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    report = {"runs_merged": len(rows), "by_prefix": {p: breakdown(rows, p) for p in a.prefix}}
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
