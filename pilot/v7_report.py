"""Summarise v7 (results/v7_runs.json) against the v6 archive arms (results/v6_runs.json)."""
from __future__ import annotations

import collections
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
T975 = {2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447}
v6 = [r for r in json.loads((HERE / "results" / "v6_runs.json").read_text()) if r["policy"] != "Q4" and r.get("valid")]
v7 = [r for r in json.loads((HERE / "results" / "v7_runs.json").read_text()) if r.get("valid")]
rows = [r for r in v6 if r["arm"] in ("A", "B")] + v7
by = {(r["policy"], r["arm"], r["rep"]): r for r in rows}
ARMS, POLS = ["A", "B", "AQ", "AQT"], ["Q1", "Q2", "Q3"]
out = {"n_new_runs": len(v7), "arms": {}, "differences": {}}

for metric in ("by_rule_mean", "fresh", "decision_only"):
    print(f"\n{metric}:  " + "  ".join(f"{a:>6s}" for a in ARMS))
    for p in POLS:
        print(f"  {p}      " + "  ".join(f"{sum(by[(p, a, k)][metric] for k in (1, 2)) / 2:6.3f}" for a in ARMS))
    means = {a: sum(by[(p, a, k)][metric] for p in POLS for k in (1, 2)) / 6 for a in ARMS}
    print("  mean    " + "  ".join(f"{means[a]:6.3f}" for a in ARMS))
    out["arms"][metric] = {a: {"mean": means[a], **{p: sum(by[(p, a, k)][metric] for k in (1, 2)) / 2 for p in POLS},
                               "runs": [by[(p, a, k)][metric] for p in POLS for k in (1, 2)]} for a in ARMS}

print("\ndifferences in points (policy means; interval from the six same-policy same-replicate pairs):")
for metric in ("by_rule_mean", "fresh"):
    for x, y in (("AQ", "A"), ("AQT", "AQ"), ("AQT", "A"), ("AQT", "B")):
        d = [100 * (by[(p, x, k)][metric] - by[(p, y, k)][metric]) for p in POLS for k in (1, 2)]
        m = sum(d) / 6
        sd = math.sqrt(sum((v - m) ** 2 for v in d) / 5)
        half = T975[5] * sd / math.sqrt(6)
        pp = {p: sum(100 * (by[(p, x, k)][metric] - by[(p, y, k)][metric]) for k in (1, 2)) / 2 for p in POLS}
        print(f"  {metric:13s} {x:>3s} - {y:<3s}: {m:+5.1f}  ({m - half:+5.1f} to {m + half:+5.1f})   by policy: " + ", ".join(f"{p} {v:+.1f}" for p, v in pp.items()))
        out["differences"][f"{metric}|{x}-{y}"] = {"mean": m, "lo": m - half, "hi": m + half, "by_policy": pp}

print("\noperator questions (v7):")
tot = collections.Counter()
for r in sorted(v7, key=lambda r: r["run"]):
    print(f"  {r['run']:11s} asked {r['oracle_calls']:2d}  exposed a mistake {r.get('questions_that_exposed_a_mistake', 0):2d}  uncertain.py calls {r.get('uncertain_calls', 0)}  "
          f"rules asked about: {r.get('question_rules')}")
    tot[r["arm"] + "|asked"] += r["oracle_calls"]
    tot[r["arm"] + "|exposed"] += r.get("questions_that_exposed_a_mistake", 0)
for a in ("AQ", "AQT"):
    print(f"  {a}: {tot[a + '|exposed']} of {tot[a + '|asked']} questions exposed a mistake ({100 * tot[a + '|exposed'] / max(1, tot[a + '|asked']):.0f}%)")
out["questions"] = dict(tot)

RARE = ["large_position", "confirm_with_pending", "legal_hold", "opt_out", "asof_future", "no_entitlement", "qty_mismatch", "domain"]
print("\nmisses on the rules the archive runs struggled with (sum over six runs per arm, of 12,000 fresh emails):")
for a in ARMS:
    c = collections.Counter()
    for r in rows:
        if r["arm"] == a:
            for k, v in r["misses_by_rule"].items():
                c[k] += v
    out.setdefault("misses", {})[a] = dict(c)
    print(f"  {a:4s} total {sum(c.values()):4d}: " + ", ".join(f"{k} {c.get(k, 0)}" for k in RARE))
print("\nper run (fresh, by rule, top misses):")
for r in sorted(rows, key=lambda r: (r["policy"], r["arm"], r["rep"])):
    print(f"  {r['run']:11s} {r['fresh']:.3f} {r['by_rule_mean']:.3f} {dict(list(r['misses_by_rule'].items())[:4])}")
(HERE / "results" / "v7_summary.json").write_text(json.dumps(out, indent=1))
