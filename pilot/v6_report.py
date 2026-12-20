"""Summarise v6 (results/v6_runs.json): arm means, paired differences with t intervals, remaining misses."""
from __future__ import annotations

import collections
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
T975 = {2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201}

rows = [r for r in json.loads((HERE / "results" / "v6_runs.json").read_text()) if r["policy"] != "Q4" and r.get("valid")]
by = {(r["policy"], r["arm"], r["rep"]): r for r in rows}
ARMS, POLS = ["H25", "C", "A", "B"], ["Q1", "Q2", "Q3"]
out = {"n_runs": len(rows), "arms": {}, "differences": {}}

for metric in ("fresh", "decision_only", "by_rule_mean"):
    print(f"\n{metric}:  " + "  ".join(f"{a:>6s}" for a in ARMS))
    for p in POLS:
        print(f"  {p}      " + "  ".join(f"{sum(by[(p, a, k)][metric] for k in (1, 2)) / 2:6.3f}" for a in ARMS))
    means = {a: sum(r[metric] for r in rows if r["arm"] == a) / sum(1 for r in rows if r["arm"] == a) for a in ARMS}
    print("  mean    " + "  ".join(f"{means[a]:6.3f}" for a in ARMS))
    out["arms"][metric] = {a: {"mean": means[a], **{p: sum(by[(p, a, k)][metric] for k in (1, 2)) / 2 for p in POLS}} for a in ARMS}

print("\npaired differences in fresh accuracy (same policy and replicate), points:")
for x, y in (("A", "H25"), ("A", "C"), ("B", "A"), ("C", "H25"), ("B", "C")):
    d = [100 * (by[(p, x, k)]["fresh"] - by[(p, y, k)]["fresh"]) for p in POLS for k in (1, 2)]
    n = len(d)
    m = sum(d) / n
    sd = math.sqrt(sum((v - m) ** 2 for v in d) / (n - 1))
    half = T975[n - 1] * sd / math.sqrt(n)
    per_pol = {p: sum(100 * (by[(p, x, k)]["fresh"] - by[(p, y, k)]["fresh"]) for k in (1, 2)) / 2 for p in POLS}
    print(f"  {x} - {y}: {m:+5.1f}  (95% interval {m - half:+5.1f} to {m + half:+5.1f}; positive in {sum(v > 0 for v in d)} of {n} pairs)   by policy: "
          + ", ".join(f"{p} {v:+.1f}" for p, v in per_pol.items()))
    out["differences"][f"{x}-{y}"] = {"mean": m, "lo": m - half, "hi": m + half, "positive_pairs": sum(v > 0 for v in d), "n": n, "by_policy": per_pol}

print("\noperator questions used (C):", sorted(r["oracle_calls"] for r in rows if r["arm"] == "C"),
      "  reviewer calls (B):", sorted(r["reviewer_calls"] for r in rows if r["arm"] == "B"))
print("\nremaining misses by hidden rule, archive arms (of 2,000 fresh emails):")
for r in sorted(rows, key=lambda r: r["run"]):
    if r["arm"] in ("A", "B"):
        print(f"  {r['run']:10s} {dict(list(r['misses_by_rule'].items())[:5])}")
tot = collections.defaultdict(lambda: collections.Counter())
for r in rows:
    for k, v in r["misses_by_rule"].items():
        tot[r["arm"]][k] += v
out["misses_by_rule"] = {a: dict(tot[a].most_common(8)) for a in ARMS}
for a in ARMS:
    print(f"  {a:4s} total misses {sum(tot[a].values()):5d} of {2000 * 6}: {dict(tot[a].most_common(6))}")
(HERE / "results" / "v6_summary.json").write_text(json.dumps(out, indent=1))
