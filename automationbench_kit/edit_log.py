"""Append one loop attempt to an edit log (JSONL), read back by `propose.py revise --history`.

  python edit_log.py --log harnesses/loophist_edits.jsonl --splits splits.json --round 2 \
      --current harnesses/loophist_cur.txt --proposed harnesses/loophist_r2.txt \
      --gate-before runs/loophist_cur_gate.json --gate-after runs/loophist_r2_gate.json --kept 1
Only aggregate gate pass rates are logged, never gate tasks, so the proposer cannot fit the gate split directly.
"""
import argparse
import difflib
import json
from pathlib import Path

ap = argparse.ArgumentParser()
for f in ("--log", "--splits", "--current", "--proposed", "--gate-before", "--gate-after"):
    ap.add_argument(f, required=True)
ap.add_argument("--round", type=int, required=True)
ap.add_argument("--kept", type=int, choices=(0, 1), required=True)
a = ap.parse_args()

gate = set(json.load(open(a.splits))["gate"])


def rate(path):
    ts = [t for t in json.load(open(path))["tasks"] if t["name"] in gate]
    return round(sum(bool(t.get("passed")) for t in ts) / max(1, len(ts)), 4), len(ts)


before, n = rate(a.gate_before)
after, _ = rate(a.gate_after)
note_p = Path(a.proposed).with_suffix(".note.txt")
diff = "".join(difflib.unified_diff(Path(a.current).read_text().splitlines(True),
                                    Path(a.proposed).read_text().splitlines(True), "current", "proposed", n=1))
entry = {
    "round": a.round,
    "change_note": note_p.read_text().strip()[:1500] if note_p.exists() else "(no change note)",
    "diff": diff[:3000],
    "gate_pass_before": before, "gate_pass_after": after, "gate_tasks": n,
    "kept": bool(a.kept),
    "why": ("kept" if a.kept else "rejected") + f": gate pass rate {before:.3f} -> {after:.3f} on {n} tasks",
}
with open(a.log, "a") as fh:
    fh.write(json.dumps(entry) + "\n")
print(entry["why"])
