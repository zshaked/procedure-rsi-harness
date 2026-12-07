"""Are the mistakes that archive-written procedures still make in the mail a trained checker would send to a person?

For every archive-arm run of v6 and v7 (arms A, B, AQ, AQT): run its procedure on the 2,000 unlabeled requests of its
sandbox, grade against the desk's rules, and see how many mistakes fall where the archive model (trained on the same
1,600 replies) disagrees with the procedure or is itself unsure. No LLM calls.

Usage: python3 route_tail.py            -> results/route_tail.json
       python3 route_tail.py --cases    also writes results/route_tail_cases.jsonl, one row per email
                                        (run, ok, disagree, conf), for threshold and risk-control analyses

Needs the v6 and v7 sandboxes under $PILOT_RUNS (see paths.py). rebuild.py recreates them from results/.
"""
from __future__ import annotations

import collections
import importlib.util
import json
import pickle
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bench import grade  # noqa: E402
from oracle_backend3 import build_gold  # noqa: E402
from paths import run_root  # noqa: E402

OUT = ["CONFIRMED", "NOT_HELD", "ESCALATE", "REQUEST_INFO", "REQUEST_AUTHORIZATION"]
CASES = "--cases" in sys.argv
rows, cases = [], []
for root, arms in ((run_root("v6"), ("A", "B")), (run_root("v7"), ("AQ", "AQT"))):
    for sb in sorted(root.iterdir()):
        parts = sb.name.split("_")
        if len(parts) != 3 or parts[1] not in arms or parts[0] == "Q4" or not (sb / "NOTES.md").exists():
            continue
        policy = parts[0]
        with open(run_root("v6") / "_backend" / f"{policy}.pkl", "rb") as f:
            M = pickle.load(f)
        G = build_gold(policy)
        sys.path.insert(0, str(sb))
        spec = importlib.util.spec_from_file_location("tools_" + sb.name, sb / "tools.py"); tools = importlib.util.module_from_spec(spec); spec.loader.exec_module(tools)
        spec = importlib.util.spec_from_file_location("proc_" + sb.name, sb / "procedure.py"); proc = importlib.util.module_from_spec(spec); spec.loader.exec_module(proc)
        reqs = [json.loads(l) for l in (sb / "unlabeled.jsonl").read_text().splitlines()]
        res = collections.Counter()
        for k, r in enumerate(reqs):
            try:
                out = proc.respond(r["request"], tools)
            except Exception:  # noqa: BLE001
                out = None
            ok = grade(out, G[r["case_id"]]["gold"])[0]
            pr = M["proba"][k]
            mi = max(range(5), key=lambda j: pr[j])
            conf = pr[mi]
            o = out.get("outcome") if isinstance(out, dict) else None
            dis = o != OUT[mi]
            if not dis and o == "CONFIRMED" and M["has_pending"][k]:
                dis = bool(out.get("pending")) != (M["ppend"][k] >= 0.5)
                conf = min(conf, max(M["ppend"][k], 1 - M["ppend"][k]))
            if CASES:
                cases.append({"run": sb.name, "policy": policy, "arm": parts[1], "k": k, "ok": bool(ok),
                              "disagree": bool(dis), "conf": round(float(conf), 4)})
            res["n"] += 1
            res["err"] += not ok
            for name, flag in (("disagree", dis), ("disagree_or_unsure", dis or conf < 0.7)):
                res[name + "_flag"] += flag
                res[name + "_caught"] += flag and not ok
        rows.append({"run": sb.name, "policy": policy, "arm": parts[1], **res})

out = {"runs": rows, "summary": {}}
for name in ("disagree", "disagree_or_unsure"):
    n = sum(r["n"] for r in rows); err = sum(r["err"] for r in rows)
    flag = sum(r[name + "_flag"] for r in rows); caught = sum(r[name + "_caught"] for r in rows)
    out["summary"][name] = {"runs": len(rows), "accuracy_alone": 1 - err / n, "flagged": flag / n, "mistakes_caught": caught / err,
                            "accuracy_on_the_rest": 1 - (err - caught) / (n - flag)}
    print(name, {k: (round(v, 4) if isinstance(v, float) else v) for k, v in out["summary"][name].items()})
    for arm in ("A", "B", "AQ", "AQT"):
        sub = [r for r in rows if r["arm"] == arm]
        n = sum(r["n"] for r in sub); err = sum(r["err"] for r in sub); flag = sum(r[name + "_flag"] for r in sub); caught = sum(r[name + "_caught"] for r in sub)
        print(f"   {arm:4s} alone {1 - err / n:.4f}  flagged {100 * flag / n:4.1f}%  caught {100 * caught / err:4.1f}%  rest {1 - (err - caught) / (n - flag):.4f}")
    for pol in ("Q1", "Q2", "Q3"):
        sub = [r for r in rows if r["policy"] == pol]
        n = sum(r["n"] for r in sub); err = sum(r["err"] for r in sub); flag = sum(r[name + "_flag"] for r in sub); caught = sum(r[name + "_caught"] for r in sub)
        print(f"   {pol:4s} alone {1 - err / n:.4f}  flagged {100 * flag / n:4.1f}%  caught {100 * caught / err:4.1f}%  rest {1 - (err - caught) / (n - flag):.4f}")
(HERE / "results" / "route_tail.json").write_text(json.dumps(out, indent=1))
if CASES:
    (HERE / "results" / "route_tail_cases.jsonl").write_text("\n".join(json.dumps(c) for c in cases))
    print("wrote", len(cases), "rows to results/route_tail_cases.jsonl")
