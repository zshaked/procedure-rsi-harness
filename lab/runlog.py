"""Shared run log: one append-only Parquet table, one row per graded run, every benchmark.

Lives OUTSIDE the public repo (LAB_RUNLOG, default ~/lab_runs/runlog): rows hold rubric
and test text, AppWorld-derived material and trajectory paths. Append-only: each append writes a
new part file; nothing is rewritten. A run_id already in the log is refused, so re-running a
backfill is safe. Read the whole table with `read()` (pyarrow dataset over the part files).

Columns: run_id, benchmark, task, seed, model, judge, arm, tag, harness_version,
parent_version, edit_diff, tests (list of {name, passed}), score (0-1), success, tokens_in,
tokens_out, dollars, dollars_source (ledger | usage | estimate | none), secs, behavior_summary,
trajectory_path, logged_at, source.

    python lab/runlog.py ingest-appworld                 # from $LAB_RUNS_DIR/appworld/runs.jsonl
    python lab/runlog.py ingest-jsonl FILE               # rows already in runlog form
    python lab/runlog.py show [--benchmark appworld]
Needs pyarrow (the lab tools venv, not Harness²'s).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

ROOT = Path(os.environ.get("LAB_RUNLOG", Path.home() / "lab_runs" / "runlog"))
RUNS_DIR = Path(os.environ.get("LAB_RUNS_DIR", Path.home() / "lab_runs"))

TEST = pa.struct([("name", pa.string()), ("passed", pa.bool_())])
SCHEMA = pa.schema([
    ("run_id", pa.string()), ("benchmark", pa.string()), ("task", pa.string()), ("seed", pa.int64()),
    ("model", pa.string()), ("judge", pa.string()), ("arm", pa.string()), ("tag", pa.string()),
    ("harness_version", pa.string()), ("parent_version", pa.string()), ("edit_diff", pa.string()),
    ("tests", pa.list_(TEST)), ("score", pa.float64()), ("success", pa.bool_()),
    ("tokens_in", pa.int64()), ("tokens_out", pa.int64()), ("dollars", pa.float64()),
    ("dollars_source", pa.string()), ("secs", pa.float64()), ("behavior_summary", pa.string()),
    ("trajectory_path", pa.string()), ("logged_at", pa.string()), ("source", pa.string()),
])


def read(benchmark: str | None = None):
    """-> pandas DataFrame of every row (first row wins per run_id)."""
    files = sorted(ROOT.glob("part-*.parquet"))
    if not files:
        return SCHEMA.empty_table().to_pandas()
    df = ds.dataset([str(f) for f in files], schema=SCHEMA, format="parquet").to_table().to_pandas()
    df = df.drop_duplicates("run_id", keep="first")
    return df[df.benchmark == benchmark] if benchmark else df


def existing_ids() -> set[str]:
    files = sorted(ROOT.glob("part-*.parquet"))
    if not files:
        return set()
    return set(ds.dataset([str(f) for f in files], format="parquet").to_table(columns=["run_id"])
               .column("run_id").to_pylist())


def append(rows: list[dict], source: str) -> int:
    """Append new rows (unknown run_ids only). Returns the number written."""
    have = existing_ids()
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    new = []
    for r in rows:
        if r["run_id"] in have:
            continue
        have.add(r["run_id"])
        new.append({f.name: r.get(f.name) for f in SCHEMA} | {"logged_at": now, "source": source})
    if not new:
        return 0
    ROOT.mkdir(parents=True, exist_ok=True)
    out = ROOT / f"part-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}.parquet"
    pq.write_table(pa.Table.from_pylist(new, schema=SCHEMA), out)
    return len(new)


def run_id(*parts) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def appworld_summary(traj: Path) -> str:
    """Deterministic behaviour summary from an AppWorld trajectory (no model call)."""
    steps, apis, errs = 0, {}, 0
    for l in traj.read_text().splitlines() if traj.is_file() else []:
        e = json.loads(l)
        steps += 1
        for m in __import__("re").findall(r"apis\.(\w+)\.(\w+)\(", e.get("code") or ""):
            apis[".".join(m)] = apis.get(".".join(m), 0) + 1
        if "Traceback" in (e.get("output") or "") or "Exception" in (e.get("output") or ""):
            errs += 1
    top = ", ".join(f"{k} x{v}" for k, v in sorted(apis.items(), key=lambda kv: -kv[1])[:8])
    return f"{steps} steps; {errs} steps raised errors; API calls: {top or 'none'}"


def from_appworld(rec: dict) -> dict:
    dollars, src = rec.get("cost_ledger"), "ledger"  # ledger delta: exact when runs are serial
    if dollars is None:  # parallel runs: OpenRouter's per-call usage.cost, summed
        dollars, src = rec.get("cost_usage"), "usage"
    if rec.get("model") == "dry-run":
        src = "none"
    return {"run_id": run_id("appworld", rec["tag"], rec["task"], rec.get("seed"), rec.get("t")),
            "benchmark": "appworld", "task": rec["task"], "seed": rec.get("seed"),
            "model": rec.get("model"), "judge": "appworld-tests", "arm": rec.get("arm", "plain"),
            "tag": rec["tag"], "harness_version": rec.get("harness"),
            "parent_version": rec.get("parent_version"), "edit_diff": rec.get("edit_diff"),
            "tests": [{"name": f"{t.get('label')}: {t.get('requirement')}", "passed": t["passed"]}
                      for t in rec.get("tests", [])],
            "score": rec.get("score"), "success": rec.get("success"),
            "tokens_in": rec.get("tokens_in"), "tokens_out": rec.get("tokens_out"),
            "dollars": dollars, "dollars_source": src, "secs": rec.get("secs"),
            "behavior_summary": appworld_summary(Path(rec["trajectory"])) + (
                f"; error: {rec['error']}" if rec.get("error") else ""),
            "trajectory_path": rec.get("trajectory")}


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest-appworld")
    j = sub.add_parser("ingest-jsonl")
    j.add_argument("file")
    j.add_argument("--source", default="")
    s = sub.add_parser("show")
    s.add_argument("--benchmark", default="")
    a = ap.parse_args()
    if a.cmd == "ingest-appworld":
        p = RUNS_DIR / "appworld" / "runs.jsonl"
        recs = [json.loads(l) for l in p.read_text().splitlines()] if p.is_file() else []
        recs = [r for r in recs if r.get("model") != "dry-run"]
        print(f"appended {append([from_appworld(r) for r in recs], 'appworld/runs.jsonl')} rows -> {ROOT}")
    elif a.cmd == "ingest-jsonl":
        rows = [json.loads(l) for l in Path(a.file).read_text().splitlines() if l.strip()]
        print(f"appended {append(rows, a.source or Path(a.file).name)} rows -> {ROOT}")
    else:
        df = read(a.benchmark or None)
        cols = ["benchmark", "tag", "task", "harness_version", "score", "tokens_in", "tokens_out",
                "dollars", "dollars_source", "secs"]
        print(df[cols].to_string(max_rows=200) if len(df) else "(empty)")
        print(f"{len(df)} rows")


if __name__ == "__main__":
    main()
