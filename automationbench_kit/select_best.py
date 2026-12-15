"""Pick the candidate harness with the best pass rate on the gate split (best-of-k and the loop's keep/reject step).

  python select_best.py --splits splits.json --cand harnesses/compile_s1.txt runs/c1_gate.json \
                        --cand harnesses/compile_s2.txt runs/c2_gate.json ... --out harnesses/bestk.txt
Ties keep the earlier candidate (for the loop, list the current harness first).
"""
import argparse
import json
import shutil

ap = argparse.ArgumentParser()
ap.add_argument("--splits", required=True)
ap.add_argument("--cand", nargs=2, action="append", required=True, metavar=("HARNESS", "GATE_EXPORT"))
ap.add_argument("--out", required=True)
a = ap.parse_args()
gate = set(json.load(open(a.splits))["gate"])
best = None
for h, e in a.cand:
    ts = [t for t in json.load(open(e))["tasks"] if t["name"] in gate]
    rate = sum(bool(t.get("passed")) for t in ts) / max(1, len(ts))
    print(f"{h}: {rate:.3f} on {len(ts)} gate tasks")
    if best is None or rate > best[1]:
        best = (h, rate)
shutil.copy(best[0], a.out)
print("selected", best[0], "->", a.out)
