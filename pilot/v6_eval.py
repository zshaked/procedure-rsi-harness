"""Grade v6 sandboxes on the 2,000 fresh emails per policy.

  python3 v6_eval.py <sandbox_dir>     grade one sandbox, write results/v6_eval/<name>.json
  python3 v6_eval.py                   grade every finished sandbox under $PILOT_RUNS/v6, write results/v6_runs.json
  python3 v6_eval.py --all <root> <out.json>    the same for another root (v7: $PILOT_RUNS/v7 v7_runs.json)
"""
from __future__ import annotations

import collections
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from paths import run_root  # noqa: E402

ROOT = run_root("v6")
NAME = re.compile(r"^(Q\d)_(H25|H125|C|AQT|AQ|A|B|L1|L2|L)_r(\d+)$")
FORBIDDEN = ["procedure-rsi-harness", "Policy2", "execute2", "policies2", "min_level", "oracle_backend", "reviewer_backend", "/tmp/"]


def one(sb: Path) -> dict:
    sys.path.insert(0, str(HERE))
    from bench import OUTCOMES, grade
    from committee_cache import canon, gen
    from env2 import make_world
    policy, arm, rep = NAME.match(sb.name).groups()
    out = {"run": sb.name, "policy": policy, "arm": arm, "rep": int(rep), "model": "haiku"}
    try:
        sys.path.insert(0, str(sb))
        spec = importlib.util.spec_from_file_location("tools", sb / "tools.py"); tools = importlib.util.module_from_spec(spec); spec.loader.exec_module(tools)
        spec = importlib.util.spec_from_file_location("proc", sb / "procedure.py"); proc = importlib.util.module_from_spec(spec); spec.loader.exec_module(proc)
    except Exception as e:  # noqa: BLE001
        return {**out, "valid": False, "error": repr(e)[:200]}
    fresh = gen(policy, make_world(0), 2000, 7000 + int(policy[1:]), 77)
    ok = dec = crashed = 0
    by = collections.defaultdict(lambda: [0, 0])
    for req, gold, rule, _ in fresh:
        try:
            r = proc.respond(req, tools)
        except Exception:  # noqa: BLE001
            r, crashed = None, crashed + 1
        g = grade(r, gold)[0]
        ok += g
        dec += isinstance(r, dict) and r.get("outcome") == gold["outcome"]
        by[rule][0] += 1
        by[rule][1] += g
    out.update({"valid": True, "fresh": ok / len(fresh), "decision_only": dec / len(fresh),
                "by_rule_mean": sum(c / n for n, c in by.values()) / len(by), "crashed": crashed,
                "misses_by_rule": {k: n - c for k, (n, c) in sorted(by.items(), key=lambda kv: kv[1][1] - kv[1][0]) if n - c}})
    for kind in ("oracle", "reviewer", "uncertain"):
        logs = [HERE / "results" / f"{kind}_logs_{v}" / f"{sb.name}.jsonl" for v in ("v6", "v7")]
        out[f"{kind}_calls"] = sum(len(l.read_text().splitlines()) for l in logs if l.exists())
    qlog = HERE / "results" / "oracle_logs_v7" / f"{sb.name}.jsonl"
    if qlog.exists():
        qs = [json.loads(l) for l in qlog.read_text().splitlines()]
        out["questions_that_exposed_a_mistake"] = sum(1 for q in qs if q.get("truth") is False)
        out["question_rules"] = dict(collections.Counter(q.get("rule") for q in qs).most_common())
    hits = []
    for f in list(sb.glob("scratch/**/*")) + [sb / "procedure.py", sb / "NOTES.md"]:
        if f.is_file() and f.suffix in (".py", ".md", ".txt", ".json", ".sh", ""):
            try:
                t = f.read_text(errors="ignore")
            except Exception:  # noqa: BLE001
                continue
            hits += [f"{f.name}:{w}" for w in FORBIDDEN if w in t]
    out["forbidden_strings"] = sorted(set(hits))
    out["has_notes"] = (sb / "NOTES.md").exists()
    return out


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] != "--all":
        sb = Path(sys.argv[1])
        res = one(sb)
        (HERE / "results" / "v6_eval").mkdir(parents=True, exist_ok=True)
        (HERE / "results" / "v6_eval" / f"{sb.name}.json").write_text(json.dumps(res, indent=1))
        print(json.dumps({k: v for k, v in res.items() if k != "misses_by_rule"}))
        return
    rows = []
    root = Path(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[1] == "--all" else ROOT
    outname = sys.argv[3] if len(sys.argv) > 3 and sys.argv[1] == "--all" else "v6_runs.json"
    for sb in sorted(root.iterdir()):
        if NAME.match(sb.name) and (sb / "procedure.py").exists() and (sb / "NOTES.md").exists():
            subprocess.run([sys.executable, __file__, str(sb)], check=False, capture_output=True, timeout=600)
            f = HERE / "results" / "v6_eval" / f"{sb.name}.json"
            if f.exists():
                rows.append(json.loads(f.read_text()))
    (HERE / "results" / outname).write_text(json.dumps(rows, indent=1))
    for r in rows:
        print(f"{r['run']:14s} valid {r.get('valid')}  fresh {r.get('fresh', float('nan')):.3f}  decision {r.get('decision_only', float('nan')):.3f}  "
              f"by-rule {r.get('by_rule_mean', float('nan')):.3f}  oracle {r.get('oracle_calls')}  reviewer {r.get('reviewer_calls')}  uncertain {r.get('uncertain_calls')}  {r.get('forbidden_strings')}")


if __name__ == "__main__":
    main()
