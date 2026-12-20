"""Compare arms on the AutomationBench test split.

  python analyze.py --splits splits.json --split test \
      --arm stock runs/stock_test_s1.json runs/stock_test_s2.json \
      --arm compile runs/compile_test_s1.json runs/compile_test_s2.json \
      --arm loop runs/loop_test_s1.json runs/loop_test_s2.json \
      --arm bestk runs/bestk_test_s1.json runs/bestk_test_s2.json \
      --out results.json

Reports per arm: strict pass rate (AutomationBench's official metric), partial credit, cost, by domain. For each pair
of arms: the difference in pass rate with a 95% bootstrap interval that resamples TASKS (seeds are averaged within a
task first), so it accounts for both seed noise and task sampling. Also lists the failed-check patterns per arm.
"""
from __future__ import annotations

import argparse
import collections
import json
import random
import statistics as st


def load(paths, names):
    per = collections.defaultdict(list)
    cost = 0.0
    fails = collections.Counter()
    for p in paths:
        d = json.load(open(p))
        for t in d["tasks"]:
            if t["name"] not in names:
                continue
            per[t["name"]].append((float(t.get("passed")), float(t.get("score", 0))))
            cost += float(t.get("cost") or 0)
            if not t.get("passed"):
                for a in t.get("assertion_results", []):
                    if not a.get("passed") and not a.get("excluded"):
                        key = (a.get("type") or a.get("kind") or str(a.get("description", ""))[:50])
                        fails[(t["name"].split(".")[0], key)] += 1
    return per, cost / max(1, len(paths)), fails


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--splits", required=True)
    ap.add_argument("--split", default="test")
    ap.add_argument("--arm", nargs="+", action="append", required=True, metavar=("NAME", "EXPORT"))
    ap.add_argument("--out", default="results.json")
    ap.add_argument("--domains", default=None, help="comma list: restrict to these domains")
    a = ap.parse_args()
    names = set(json.load(open(a.splits))[a.split])
    if a.domains:
        names = {n for n in names if n.split(".")[0] in set(a.domains.split(","))}
    arms = {}
    for spec in a.arm:
        per, cost, fails = load(spec[1:], names)
        arms[spec[0]] = {"per": per, "cost": cost, "fails": fails, "runs": len(spec) - 1}
    common = sorted(set.intersection(*(set(v["per"]) for v in arms.values())))
    print(f"{len(common)} {a.split} tasks present in every arm (of {len(names)})\n")
    res = {"tasks": len(common), "arms": {}, "pairs": {}}
    task_pass = {k: {n: st.mean(p for p, _ in v["per"][n]) for n in common} for k, v in arms.items()}
    print(f"{'arm':10s} {'runs':>4s} {'pass':>7s} {'partial':>8s} {'cost/run':>9s}   by domain")
    for k, v in arms.items():
        pr = st.mean(task_pass[k].values())
        pc = st.mean(st.mean(s for _, s in v["per"][n]) for n in common)
        dom = collections.defaultdict(list)
        for n in common:
            dom[n.split(".")[0]].append(task_pass[k][n])
        bydom = {d: round(st.mean(x), 3) for d, x in sorted(dom.items())}
        res["arms"][k] = {"pass_rate": pr, "partial_credit": pc, "cost_per_run": v["cost"], "by_domain": bydom,
                          "top_failed_checks": [[f"{d}: {c}", n] for (d, c), n in v["fails"].most_common(10)]}
        print(f"{k:10s} {v['runs']:4d} {pr:7.3f} {pc:8.3f} {v['cost']:9.2f}   {bydom}")
    rng = random.Random(0)
    keys = list(arms)
    print("\npaired differences in pass rate, points (95% bootstrap over tasks):")
    for i, x in enumerate(keys):
        for y in keys[i + 1:]:
            diffs = [task_pass[x][n] - task_pass[y][n] for n in common]
            boot = sorted(st.mean(rng.choice(diffs) for _ in diffs) for _ in range(4000))
            m, lo, hi = 100 * st.mean(diffs), 100 * boot[100], 100 * boot[3899]
            res["pairs"][f"{x}-{y}"] = {"diff": m, "lo": lo, "hi": hi}
            print(f"  {x} - {y}: {m:+5.1f}  ({lo:+5.1f} to {hi:+5.1f})")
    json.dump(res, open(a.out, "w"), indent=1)
    print(f"\nwritten {a.out}")


if __name__ == "__main__":
    main()
