"""Grade SOP-Bench sandboxes under $SOP_RUNS (default ~/sop_runs): exact match (case and surrounding space ignored) on every output column."""
import csv
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("SOPBENCH_DATA") or Path.home() / "ext/sop-bench/src/amazon_sop_bench/benchmarks/data")
ROOT = Path(os.environ.get("SOP_RUNS") or Path.home() / "sop_runs")
norm = lambda v: str(v).strip().lower()
res = []
for key in sorted(ROOT.glob("*.key.json")):
    k = json.load(open(key))
    sb = ROOT / key.name.replace(".key.json", "")
    rows = list(csv.DictReader(open(DATA / k["domain"] / "test_set_with_outputs.csv")))
    gold = {f"T{j:03d}": rows[i] for j, i in enumerate(k["rows"])}
    ans = {}
    if (sb / "answers.jsonl").exists():
        for line in (sb / "answers.jsonl").read_text().splitlines():
            try:
                a = json.loads(line)
                ans[a["task_id"]] = a.get("outputs", {})
            except Exception:  # noqa: BLE001
                pass
    ok = sum(all(norm(ans.get(t, {}).get(c, "")) == norm(g[c]) for c in k["outputs"]) for t, g in gold.items())
    log = HERE / "results" / "tool_logs" / f"{sb.name}.jsonl"
    calls = len(log.read_text().splitlines()) if log.exists() else 0
    res.append({"run": sb.name, "domain": k["domain"], "correct": ok, "n": len(gold), "accuracy": ok / len(gold), "answered": len(ans), "tool_calls": calls})
    print(f"{sb.name:42s} {ok:3d}/{len(gold)} = {ok / len(gold):.3f}  answered {len(ans)}  tool calls {calls}")
(HERE / "results").mkdir(exist_ok=True)
json.dump(res, open(HERE / "results" / "sop_runs.json", "w"), indent=1)
