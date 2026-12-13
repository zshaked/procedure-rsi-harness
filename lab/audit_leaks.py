"""Scan every executor trajectory and improver session for access to grading data.

JobBench publishes RUBRICS.json on Hugging Face, and the local dataset copy sits on this machine.
Isolation is by rule (deny lists, prompt), so every rollout is audited afterwards. A hit is
reported with the file and the matching line; flagged rollouts are excluded from results.

    python lab/audit_leaks.py            # writes results/leak_audit.json
"""
import json
import os
import re
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent
H2 = Path(os.environ.get("HARNESS2_ROOT", LAB.parents[1] / "external" / "harness2"))
PATTERNS = re.compile(
    r"RUBRICS\.json|huggingface\.co|hf\.co/|JobBench/job-bench|job-bench-eval|"
    r"dataset/main/|eval_result|" + re.escape(str(H2)), re.I)


def scan(paths):
    hits = []
    for p in paths:
        try:
            text = p.read_text(errors="replace")
        except OSError:
            continue
        for ln in text.splitlines():
            if '"type":"system","subtype":"init"' in ln:
                continue  # init event lists cwd/paths, not agent actions
            m = PATTERNS.search(ln)
            if m:
                hits.append({"file": str(p), "match": m.group(0),
                             "context": ln[max(0, m.start() - 160): m.end() + 160]})
                break
    return hits


def main():
    runs = H2 / os.environ.get("HARNESS2_RUNS_DIR", "runs/lab")
    res = Path(os.environ.get("LAB_RESULTS", LAB / "results"))
    trajs = list((runs / "jb" / "dataset").glob("*/*/model_traj/*/*.jsonl"))
    sessions = list(res.rglob("*session*.json"))
    hits = scan(trajs) + scan(sessions)
    out = {"n_trajectories": len(trajs), "n_sessions": len(sessions), "hits": hits}
    (res / "leak_audit.json").write_text(json.dumps(out, indent=1))
    print(f"{len(trajs)} trajectories, {len(sessions)} improver sessions, {len(hits)} hits")
    for h in hits[:20]:
        print(f"  {h['match']}: {h['file']}\n    {h['context'][:300]}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
