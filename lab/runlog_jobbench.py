"""Turn JobBench rollouts ($LAB_RESULTS/rollouts.jsonl) into run-log rows (JSONL).

Runs in Harness²'s venv (reads judge verdicts through the JobBench adapter); `runlog.py
ingest-jsonl` then appends the output to the Parquet log. Per-criterion pass/fail comes from the
run's own judge file. Dollars are an ESTIMATE from the run's tokens at the agent model's billed
rates, fitted on the proxy ledger (or_calls.jsonl), since the ledger does not record which run a
call belonged to. Judge cost is not included.

    python lab/runlog_jobbench.py --rsi-work $LAB_RESULTS/rsi_pilot --out /tmp/jb_rows.jsonl
"""
from __future__ import annotations

import argparse
import collections
import difflib
import json
import re
from pathlib import Path

import common as C
from arm_rsi import _details


def rates(model: str) -> tuple[float, float]:
    """$ per input token and per output token for `model`, least squares over its ledger rows."""
    rows = [json.loads(l) for l in (C.RESULTS / "or_calls.jsonl").read_text().splitlines()]
    rows = [r for r in rows if r.get("model") == model and r.get("cost") and r.get("status") == 200]
    # least squares for cost = a*prompt + b*completion (2x2 normal equations)
    sxx = sum(r.get("prompt_tokens", 0) ** 2 for r in rows)
    syy = sum(r.get("completion_tokens", 0) ** 2 for r in rows)
    sxy = sum(r.get("prompt_tokens", 0) * r.get("completion_tokens", 0) for r in rows)
    sxc = sum(r.get("prompt_tokens", 0) * r["cost"] for r in rows)
    syc = sum(r.get("completion_tokens", 0) * r["cost"] for r in rows)
    det = sxx * syy - sxy * sxy
    a, b = (sxc * syy - syc * sxy) / det, (syc * sxx - sxc * sxy) / det
    return float(a), float(b)


def tree_diff(a: Path, b: Path) -> str:
    out = []
    fa = {p.relative_to(a): p for p in a.rglob("*") if p.is_file() and p.name != "harness.yaml"}
    fb = {p.relative_to(b): p for p in b.rglob("*") if p.is_file() and p.name != "harness.yaml"}
    for f in sorted(set(fa) | set(fb)):
        ta = fa[f].read_text(errors="replace") if f in fa else ""
        tb = fb[f].read_text(errors="replace") if f in fb else ""
        if ta != tb:
            out += difflib.unified_diff(ta.splitlines(), tb.splitlines(), f"a/{f}", f"b/{f}", lineterm="")
    return "\n".join(out)


def summary(ad, run_dir: str, rec: dict) -> tuple[str, str]:
    task_id, label = ad._task_and_label(Path(run_dir))
    traj_dir = ad.store / task_id / "model_traj" / label
    text = C.trajectory_text(run_dir, 2_000_000)
    tools = collections.Counter(re.findall(r"^\[ACTION\] (\w+)\(", text, re.M))
    errs = len(re.findall(r"^\[OBSERVATION\].*(?:[Ee]rror|Traceback)", text, re.M))
    files = [p for p in Path(run_dir).rglob("*") if p.is_file()]
    top = ", ".join(f"{k} x{v}" for k, v in tools.most_common(8))
    return (f"{rec.get('turns')} turns; tools: {top or 'none'}; {errs} error observations; "
            f"{len(files)} deliverable files ({', '.join(sorted({p.suffix or '?' for p in files}))})",
            str(traj_dir))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rsi-work", required=True, help="the RSI work dir (h000, h001, state.json)")
    ap.add_argument("--agent-model", default="z-ai/glm-5.3")
    ap.add_argument("--judge", default="deepseek/deepseek-v4.1-flash")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    work = Path(a.rsi_work)
    pin, pout = rates(a.agent_model)
    fp = {C.fingerprint(d): d for d in sorted(work.glob("h[0-9][0-9][0-9]"))}
    base_fp = C.fingerprint(work / "h000")
    ad = C.adapter()
    rows = []
    for l in C.LOG.read_text().splitlines():
        r = json.loads(l)
        if not r.get("run_dir") or r.get("score") is None:
            continue
        d = _details(ad, r["run_dir"])
        tests = []
        for rb in (d or {}).get("rubrics") or []:
            for c in (rb.get("result") or {}).get("criteria_results") or []:
                tests.append({"name": str(c.get("criterion", ""))[:300], "passed": bool(c.get("passed"))})
        hv = r.get("harness")
        hdir = fp.get(hv)
        parent = edit = None
        if hdir is not None and hdir.name != "h000":
            parent = base_fp  # the pilot accepted one edit, on top of h000
            edit = tree_diff(work / "h000", hdir)
        summ, traj = summary(ad, r["run_dir"], r)
        rows.append({
            "run_id": f"jb-{Path(r['run_dir']).name}-{r['tag']}",
            "benchmark": "jobbench", "task": r["task"], "seed": None, "model": a.agent_model,
            "judge": a.judge, "arm": r.get("arm"), "tag": r["tag"],
            "harness_version": hv, "parent_version": parent, "edit_diff": edit, "tests": tests,
            "score": r["score"], "success": None, "tokens_in": r.get("tok_in"),
            "tokens_out": r.get("tok_out"),
            "dollars": round((r.get("tok_in") or 0) * pin + (r.get("tok_out") or 0) * pout, 4),
            "dollars_source": "estimate", "secs": r.get("secs"), "behavior_summary": summ,
            "trajectory_path": traj})
    Path(a.out).write_text("\n".join(json.dumps(x) for x in rows) + "\n")
    print(f"{len(rows)} rows -> {a.out}; agent rates ${pin * 1e6:.3f}/M in, ${pout * 1e6:.3f}/M out "
          f"(fitted on the ledger)")


if __name__ == "__main__":
    main()
