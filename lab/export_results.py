"""Make a small, sanitized results export to carry off the work machine.

Keeps numbers and harness edits; drops everything that could quote the benchmark or identify the
machine. Kept: per-run scores, turns and tokens (rollouts.jsonl), re-judge scores and pass/fail
vectors (rejudge.jsonl), endpoint token counts, noise/paired/base summaries, RSI state with the
curator's harness edits. Dropped: trajectories, deliverables, judge reasoning and rubric text,
endpoint URLs, hostnames and absolute paths (run dirs are reduced to their run label).

    python lab/export_results.py                       # -> lab_export_<run>_<date>.tar.gz in $LAB_RESULTS
    python lab/export_results.py --check FILE.tar.gz   # list contents and re-run the leak scan
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import tarfile
import time
from pathlib import Path

RES = Path(os.environ.get("LAB_RESULTS", Path(__file__).resolve().parent / "results"))
# Anything matching these in the export aborts it.
BAD = re.compile(r"(RUBRICS|criteria_results|\"reasoning\"|\"evidence\"|https?://|\bsk-[A-Za-z0-9_-]{16,}|"
                 r"AKIA[0-9A-Z]{12}|/Users/|/home/|\.amazonaws\.com|BEGIN [A-Z ]*PRIVATE KEY)")


def label(p: str | None) -> str | None:
    return Path(p).name if p else None


def jsonl(path: Path, keep: tuple[str, ...], relabel: tuple[str, ...] = ("run_dir",)) -> bytes:
    out = []
    for l in path.read_text().splitlines() if path.is_file() else []:
        try:
            r = json.loads(l)
        except json.JSONDecodeError:
            continue
        r = {k: r[k] for k in keep if k in r}
        for k in relabel:
            if k in r:
                r[k] = label(r[k])
        out.append(json.dumps(r))
    return ("\n".join(out) + "\n").encode() if out else b""


def rsi_state(p: Path) -> bytes:
    S = json.loads(p.read_text())
    keep = {k: S.get(k) for k in ("V", "floor", "noise_sd", "cur", "cur_V", "last_L", "step", "accepted", "no_gate")}
    keep["history"] = [{k: h.get(k) for k in ("step", "batch", "budget", "outcome", "candidate", "gain",
                                              "regressions", "turns_up", "need", "note")} |
                       {"edits": [{k: e.get(k) for k in ("id", "type", "file", "summary", "predicts_fix",
                                                         "predicts_no_effect")} for e in h.get("edits") or []]}
                       for h in S.get("history") or []]
    return json.dumps(keep, indent=1).encode()


def screen_files(d: Path) -> dict[str, bytes]:
    """Screen numbers, frozen predictions and candidate harness texts; no evidence or sessions."""
    out = {}
    S = json.loads((d / "state.json").read_text())
    out[f"{d.name}/state.json"] = json.dumps({k: S.get(k) for k in (
        "tasks", "stages_done", "base_tags", "learn_tasks", "predictions_sha256", "predictions_frozen_at",
        "confirm_names", "confirm_tags", "rejudged_tags")}, indent=1).encode()
    for name in ("analysis.json", "predictions.json", "report.md"):
        if (d / name).is_file():
            out[f"{d.name}/{name}"] = (d / name).read_bytes()
    for m in sorted(d.glob("cands/*/meta.json")):
        out[str(m.relative_to(d.parent))] = m.read_bytes()
        for f in sorted((m.parent / "harness").glob("*.md")):
            out[str(f.relative_to(d.parent))] = f.read_bytes()
    return out


def build(run: str) -> Path:
    files: dict[str, bytes] = {}
    files["rollouts.jsonl"] = jsonl(RES / "rollouts.jsonl", (
        "arm", "tag", "task", "harness", "exec_s", "score", "judge_ok", "turns", "tok_in", "tok_out",
        "secs", "error", "run_dir"))
    files["rejudge.jsonl"] = jsonl(RES / "rejudge.jsonl", ("tag", "task", "judge", "rep", "score", "vec", "run_dir"))
    for name in ("agent_calls.jsonl", "or_calls.jsonl"):
        files[name] = jsonl(RES / name, ("t", "secs", "model", "status", "prompt_tokens", "cached_tokens",
                                         "completion_tokens", "usd_est", "cost"), ())
    for p in sorted(RES.glob("*.json")) + sorted((RES / "base").glob("*.json")):
        try:
            d = json.loads(p.read_text())
        except json.JSONDecodeError:
            continue
        if p.name == "leak_audit.json":  # counts only; the hits themselves quote trajectories
            d = {"n_trajectories": d.get("n_trajectories"), "n_sessions": d.get("n_sessions"),
                 "n_hits": len(d.get("hits") or [])}
        files[str(p.relative_to(RES))] = json.dumps(d, indent=1).encode()
    for p in sorted(RES.glob("*/state.json")):
        if "stages_done" in (json.loads(p.read_text()) or {}):  # a viability screen (lab/screen.py)
            files.update(screen_files(p.parent))
        else:
            files[f"{p.parent.name}/state.json"] = rsi_state(p)
    for p in sorted(RES.glob("*/h[0-9][0-9][0-9]/*.md")):  # accepted/candidate harness texts (edits are public-safe by design)
        files[str(p.relative_to(RES))] = p.read_bytes()
    # AppWorld data engine: numbers only (AppWorld data, trajectories and test text stay behind)
    aw_runs = Path(os.environ.get("LAB_RUNS_DIR", Path.home() / "lab_runs")) / "appworld" / "variants"
    for p in sorted(aw_runs.glob("*/summary.json")):
        files[f"appworld_variants/{p.parent.name}/summary.json"] = p.read_bytes()
        vm = p.parent / "variants.json"
        if vm.is_file():
            keep = [{k: v.get(k) for k in ("i", "condition", "anchor", "harness", "improver_cost")}
                    for v in json.loads(vm.read_text())]
            files[f"appworld_variants/{p.parent.name}/variants.json"] = json.dumps(keep, indent=1).encode()
    # AppWorld plain/edit runs: one sanitized line per run (no task text, no trajectory, no paths)
    aw_log = aw_runs.parent / "runs.jsonl"
    if aw_log.is_file():
        keep_k = ("tag", "task", "seed", "harness", "arm", "model", "temperature", "score", "success", "pass_count",
                  "num_tests", "steps", "tokens_in", "tokens_out", "secs", "t")
        rows = []
        for line in aw_log.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("model") == "dry-run":
                continue
            row = {k: r.get(k) for k in keep_k}
            row["temperature"] = r.get("temperature", "unrecorded")  # runs before 2026-12-17 lack the field
            row["error"] = None if not r.get("error") else ("budget_stop" if str(r["error"]).startswith("budget stop")
                                                            else "error")
            rows.append(json.dumps(row))
        files["appworld_runs.jsonl"] = ("\n".join(rows) + "\n").encode() if rows else b""
    for p in sorted((aw_runs.parent / "edit_test").glob("*/*result.json")):
        files[f"appworld_edit_test/{p.parent.name}/{p.name}"] = p.read_bytes()
    files = {k: v for k, v in files.items() if v}
    hits = [k for k, v in files.items() if BAD.search(v.decode(errors="replace"))]
    if hits:
        raise SystemExit(f"leak scan failed, nothing written; offending files: {hits}")
    manifest = {"run": run, "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "files": {k: len(v) for k, v in files.items()}}
    files["MANIFEST.json"] = json.dumps(manifest, indent=1).encode()
    out = RES / f"lab_export_{run}_{time.strftime('%Y%m%d_%H%M')}.tar.gz"
    with tarfile.open(out, "w:gz") as tf:
        for k, v in files.items():
            ti = tarfile.TarInfo(f"lab_export_{run}/{k}")
            ti.size, ti.mtime = len(v), int(time.time())
            tf.addfile(ti, io.BytesIO(v))
    return out


def check(p: Path) -> None:
    with tarfile.open(p) as tf:
        for m in tf.getmembers():
            data = tf.extractfile(m).read().decode(errors="replace")
            flag = " LEAK?" if BAD.search(data) else ""
            print(f"{m.size:>9}  {m.name}{flag}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default=os.environ.get("LAB_RUN_NAME", RES.name.replace("results_", "") or "lab"))
    ap.add_argument("--check", default="")
    a = ap.parse_args()
    if a.check:
        return check(Path(a.check))
    out = build(a.run)
    print(f"wrote {out} ({out.stat().st_size // 1024} KB)")
    check(out)


if __name__ == "__main__":
    main()
