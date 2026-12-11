"""Shared lab plumbing: one frozen setup for every arm.

Everything here goes through Harness²'s own JobBench adapter (executor, staging, judge, scoring)
with the Claude Code substrate, so the arms differ only in how they produce a harness tree.
Every rollout is appended to results/rollouts.jsonl (arm, harness fingerprint, task, score,
seconds, notional tokens) -- the shared log the plan asks for.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LAB = Path(__file__).resolve().parent
H2 = Path(os.environ.get("HARNESS2_ROOT", LAB.parents[1] / "external" / "harness2"))
sys.path.insert(0, str(H2))
os.chdir(H2)  # harness2 reads .env and relative runs/ from its root

from harness2 import config  # noqa: E402
from harness2.benchmarks.jobbench import OC_BASE_HARNESS, JobBenchAdapter  # noqa: E402
from harness2.core import runmark as RM  # noqa: E402
from harness2.core import tree as HT  # noqa: E402
from harness2.substrate.claudecode import CLAUDECODE_SURFACE as SURFACE  # noqa: E402

SPLIT = LAB / "jb_lab_31_34.json"
RESULTS = LAB / "results"
RESULTS.mkdir(exist_ok=True)
LOG = RESULTS / "rollouts.jsonl"
_LOCK = threading.Lock()
IMPROVER = os.environ.get("LAB_IMPROVER_MODEL", config.IMPROVER_MODEL)


def split(name: str) -> list[str]:
    return list(json.loads(SPLIT.read_text())[name])


def adapter() -> JobBenchAdapter:
    return JobBenchAdapter("cc", split_file=SPLIT, timeout=int(os.environ.get("LAB_TIMEOUT", 3600)))


def base_harness() -> Path:
    return Path(OC_BASE_HARNESS)


def fingerprint(harness_dir: Path) -> str:
    return RM.fingerprint(Path(harness_dir))[:12]


def _traj_stats(ad: JobBenchAdapter, run_dir: Path) -> dict:
    task_id, label = ad._task_and_label(run_dir)
    td = ad.store / task_id / "model_traj" / label
    turns = tok_in = tok_out = 0
    cost = 0.0
    for f in td.glob("*.jsonl") if td.is_dir() else []:
        for ln in f.read_text(errors="replace").splitlines():
            try:
                e = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if e.get("type") == "result":
                turns += int(e.get("num_turns") or 0)
                u = e.get("usage") or {}
                tok_in += int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0)
                tok_in += int(u.get("cache_creation_input_tokens") or 0)
                tok_out += int(u.get("output_tokens") or 0)
                cost += float(e.get("total_cost_usd") or 0)
    return {"turns": turns, "tok_in": tok_in, "tok_out": tok_out, "notional_usd": round(cost, 4)}


def frac(s: dict | None) -> float | None:
    if not s or not s.get("n_criteria"):
        return None
    return float(s["n_passed"]) / float(s["n_criteria"])


def rollout(ad, arm: str, tag: str, harness_dir: Path, task: str) -> dict:
    """Execute + judge one task with one harness; append to the shared log."""
    run_id = f"lab-{arm}/{tag}/{task}"
    t0 = time.time()
    rec = {"arm": arm, "tag": tag, "task": task, "harness": fingerprint(harness_dir)}
    try:
        run_dir = ad.execute(task, Path(harness_dir), run_id)
        rec["exec_s"] = round(time.time() - t0, 1)
        s = ad.score(run_dir, task)
        rec.update({"score": frac(s), "judge_ok": s is not None, **_traj_stats(ad, run_dir)})
        rec["run_dir"] = str(run_dir)
    except Exception as e:  # recorded, never silently a zero
        rec.update({"score": None, "error": f"{type(e).__name__}: {str(e)[:300]}"})
    rec["secs"] = round(time.time() - t0, 1)
    with _LOCK, LOG.open("a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec


def evaluate(arm: str, tag: str, harness_dir: Path, tasks: list[str], workers: int = 3) -> dict:
    ad = adapter()
    with ThreadPoolExecutor(workers) as ex:
        recs = list(ex.map(lambda t: rollout(ad, arm, tag, harness_dir, t), tasks))
    scores = {r["task"]: r["score"] for r in recs}
    ok = [v for v in scores.values() if v is not None]
    return {"mean": (sum(ok) / len(ok)) if ok else None, "n_ok": len(ok), "scores": scores,
            "records": recs}


def trajectory_text(run_dir: str | Path, max_chars: int = 60_000) -> str:
    ad = adapter()
    return ad.trajectory(Path(run_dir), obs_trunc=1500)[:max_chars]


def validate_dir(d: Path) -> list[str]:
    """Harness² framework rules for a candidate tree; [] means valid."""
    rejected: list[str] = []
    tree = HT.read_tree(SURFACE, d, rejected=rejected)
    errs = [f"off-surface file: {r}" for r in rejected]
    try:
        HT.autotrigger(SURFACE, tree)
        HT.validate(SURFACE, tree, allow_subagents=True)
    except ValueError as e:
        errs.append(str(e))
    return errs


def clean_copy(src: Path, dst: Path) -> Path:
    """Copy only the editable surface of a tree (drops stray files the proposer left)."""
    tree = HT.read_tree(SURFACE, src)
    HT.autotrigger(SURFACE, tree)
    if dst.exists():
        shutil.rmtree(dst)
    HT.write_tree(SURFACE, tree, dst)
    if (src / "harness.yaml").is_file():
        shutil.copy(src / "harness.yaml", dst / "harness.yaml")
    return dst


def claude_session(prompt: str, cwd: Path, *, log: Path, model: str = IMPROVER,
                   timeout: int = 2400, tools: str = "Read,Write,Edit,Glob,Grep,Bash") -> str:
    """One agentic improver session on the subscription (no API key in the env)."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")}
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    cmd = [shutil.which("claude") or "claude", "-p", "--model", model, "--output-format", "json",
           "--setting-sources", "project", "--strict-mcp-config", "--tools", tools,
           "--dangerously-skip-permissions"]
    p = subprocess.run(cmd, input=prompt, text=True, capture_output=True, cwd=cwd, env=env,
                       timeout=timeout)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(p.stdout + "\n--- stderr ---\n" + p.stderr[-4000:])
    try:
        d = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"improver session failed rc={p.returncode}: {p.stderr[-300:]}")
    if d.get("is_error"):
        raise RuntimeError(f"improver session error: {d.get('subtype')} {str(d.get('result'))[:300]}")
    with _LOCK, (RESULTS / "improver_calls.jsonl").open("a") as fh:
        u = d.get("usage") or {}
        fh.write(json.dumps({"t": time.time(), "cwd": str(cwd), "model": model,
                             "turns": d.get("num_turns"), "notional_usd": d.get("total_cost_usd"),
                             "out_tokens": u.get("output_tokens")}) + "\n")
    return str(d.get("result") or "")
