"""Build SOP-Bench sandboxes.  python3 sop_build.py <domain> <arm> <rep> [n_cases]

Arm 'plain': the agent follows the SOP case by case with the tools (SOP-Bench's own setting).
Cases: the first n of a fixed shuffle (seed 0) of the domain's test set. Later arms draw labeled cases from the rest.
"""
import csv
import json
import os
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# SOPBENCH_DATA: the benchmarks/data folder of a sop-bench checkout. SOP_RUNS: where sandboxes are built.
DATA = Path(os.environ.get("SOPBENCH_DATA") or Path.home() / "ext/sop-bench/src/amazon_sop_bench/benchmarks/data")
ROOT = Path(os.environ.get("SOP_RUNS") or Path.home() / "sop_runs")


def main():
    domain, arm, rep = sys.argv[1], sys.argv[2], int(sys.argv[3])
    n = int(sys.argv[4]) if len(sys.argv) > 4 else 30
    meta = json.load(open(DATA / domain / "metadata.json"))
    rows = list(csv.DictReader(open(DATA / domain / "test_set_with_outputs.csv")))
    idx = list(range(len(rows)))
    random.Random(0).shuffle(idx)
    test = [rows[i] for i in idx[:n]]
    sb = ROOT / f"{domain}_{arm}_r{rep}"
    (sb / "scratch").mkdir(parents=True, exist_ok=True)
    (sb / "sop.txt").write_text((DATA / domain / "sop.txt").read_text())
    (sb / "toolspecs.json").write_text((DATA / domain / "toolspecs.json").read_text())
    inc = meta["input_columns"]
    (sb / "tasks.jsonl").write_text("\n".join(json.dumps({"task_id": f"T{k:03d}", "inputs": {c: r[c] for c in inc}}) for k, r in enumerate(test)))
    (sb / "tool.py").write_text("import sys\n" f"sys.path.insert(0, {str(HERE)!r})\n" "from sop_backend import call\n"
                                f"call({domain!r}, {sb.name!r}, sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else '{{}}')\n")
    outs = ", ".join(f'"{c}": ...' for c in meta["output_columns"])
    (sb / "README.md").write_text(
        "# Task: follow a standard operating procedure\n\n"
        "- `sop.txt` — the procedure.\n"
        "- `toolspecs.json` — the tools the procedure refers to. Call one with\n"
        "  `python3 tool.py <tool_name> '<json arguments>'`; it prints the result as JSON.\n"
        f"- `tasks.jsonl` — {len(test)} cases: `task_id` and `inputs`.\n\n"
        f"Deliverable: `answers.jsonl`, one line per case: {{\"task_id\": ..., \"outputs\": {{{outs}}}}}.\n"
        "Output values must use the exact labels the procedure uses.\n")
    json.dump({"domain": domain, "rows": idx[:n], "outputs": meta["output_columns"]}, open(ROOT / f"{sb.name}.key.json", "w"))
    print("built", sb.name, len(test), "cases, outputs", meta["output_columns"])


if __name__ == "__main__":
    main()
