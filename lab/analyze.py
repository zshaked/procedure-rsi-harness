"""Collect every arm's per-task test scores and compare them paired, task by task.

Sources (all on the frozen 34-task test split):
  base     plain agent: the unedited shell harness (results/base/base_test_r1.json, via run_base.py)
  base_rerun  a second base pass (base_test_r2.json): base vs base_rerun is the noise floor
  h2_k1    Harness² k=1 parallel (judged.json), only if it was run
  mh       Meta-Harness final candidate (results/meta_harness/test_scores.json)
  rsi      arm 1 final harness (results/rsi/test_scores.json)
Scores are JobBench's weighted rubric score x100. CIs: paired bootstrap over tasks (10,000).
Rollouts flagged by audit_leaks.py are excluded.

    python lab/analyze.py [--ns jb-cc-agg1]
"""
import argparse
import json
import os
import random
from pathlib import Path

LAB = Path(__file__).resolve().parent
H2RUNS = Path(os.environ.get("HARNESS2_ROOT", LAB.parents[1] / "external" / "harness2")) / "runs" / "lab" / "jb"


def _rows(p: Path, base: bool) -> dict:
    if not p.exists():
        return {}
    out = {}
    for r in json.loads(p.read_text()):
        if base and not str(r.get("run_id", "")).endswith("base1"):
            continue
        if r.get("frac") is not None:
            out[r["task_id"]] = 100 * r["frac"]
    return out


def _test(p: Path) -> dict:
    if not p.exists():
        return {}
    return {t: 100 * s for t, s in json.loads(p.read_text())["scores"].items() if s is not None}



def boot(diffs, n=10_000, seed=0):
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ns", default="jb-cc-agg1", help="Harness² namespace, if one was run")
    ap.add_argument("--base-tag", default="base_test_r1")
    a = ap.parse_args()
    test = json.loads((LAB / "jb_lab_31_34.json").read_text())["test"]
    flagged = set()
    audit = LAB / "results" / "leak_audit.json"
    if audit.exists():
        for h in json.loads(audit.read_text())["hits"]:
            flagged |= {t for t in test if t.replace("/", "_") in h["file"] or t in h["file"]}
    arms = {
        "base": _test(LAB / "results" / "base" / f"{a.base_tag}.json"),
        "base_rerun": _test(LAB / "results" / "base" / f"{a.base_tag[:-1]}2.json")
        if a.base_tag.endswith("1") else {},
        "h2_k1": _rows(H2RUNS / a.ns / "judged.json", False),
        "mh": _test(LAB / "results" / "meta_harness" / "test_scores.json"),
        "rsi": _test(LAB / "results" / "rsi" / "test_scores.json"),
    }
    arms = {k: {t: v for t, v in d.items() if t in test and t not in flagged}
            for k, d in arms.items() if d}
    out = {"n_test": len(test), "excluded_by_audit": sorted(flagged), "arms": {}, "paired": {}}
    for k, d in arms.items():
        out["arms"][k] = {"n": len(d), "mean": round(sum(d.values()) / len(d), 2) if d else None}
    names = list(arms)
    for i, x in enumerate(names):
        for y in names[i + 1:]:
            common = sorted(set(arms[x]) & set(arms[y]))
            if len(common) < 5:
                continue
            diffs = [arms[y][t] - arms[x][t] for t in common]
            lo, hi = boot(diffs)
            out["paired"][f"{y} - {x}"] = {"n": len(common),
                                           "mean_diff": round(sum(diffs) / len(diffs), 2),
                                           "ci95": [round(lo, 2), round(hi, 2)],
                                           "wins": sum(d > 0 for d in diffs),
                                           "losses": sum(d < 0 for d in diffs)}
    (LAB / "results" / "summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
