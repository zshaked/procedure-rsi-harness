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
CWD0 = Path.cwd()  # the caller's directory: relative paths on the command line mean this
os.chdir(H2)  # harness2 reads .env and relative runs/ from its root


def user_path(p: str | Path) -> Path:
    """A path the user typed, resolved against the directory the script was started from."""
    p = Path(p).expanduser()
    return p if p.is_absolute() else CWD0 / p

from harness2 import config  # noqa: E402
from harness2.benchmarks.jobbench import OC_BASE_HARNESS, JobBenchAdapter  # noqa: E402
from harness2.core import runmark as RM  # noqa: E402
from harness2.core import tree as HT  # noqa: E402
from harness2.substrate.claudecode import CLAUDECODE_SURFACE  # noqa: E402
from harness2.substrate.opencode import OPENCODE_SURFACE  # noqa: E402

SUBSTRATE = os.environ.get("LAB_SUBSTRATE", "cc")  # cc: Claude Code; oc: OpenCode (OpenRouter pilot)
SURFACE = OPENCODE_SURFACE if SUBSTRATE == "oc" else CLAUDECODE_SURFACE

SPLIT = LAB / "jb_lab_31_34.json"
RESULTS = Path(os.environ.get("LAB_RESULTS", LAB / "results"))
RESULTS.mkdir(parents=True, exist_ok=True)
LOG = RESULTS / "rollouts.jsonl"
_LOCK = threading.Lock()
IMPROVER = os.environ.get("LAB_IMPROVER_MODEL", config.IMPROVER_MODEL)


def split(name: str) -> list[str]:
    return list(json.loads(SPLIT.read_text())[name])


def adapter() -> JobBenchAdapter:
    return JobBenchAdapter(SUBSTRATE, split_file=SPLIT,
                           timeout=int(os.environ.get("LAB_TIMEOUT", 3600)))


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
            part = e.get("part") if isinstance(e.get("part"), dict) else {}
            if e.get("type") == "step_finish" or part.get("type") == "step-finish":
                turns += 1  # OpenCode: one model step
                tk = part.get("tokens") or {}
                tok_in += int(tk.get("input") or 0) + int((tk.get("cache") or {}).get("read") or 0)
                tok_out += int(tk.get("output") or 0)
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
    # harness.yaml is read-only metadata carried by clean_copy; allowed only if unchanged from base
    base_meta = base_harness() / "harness.yaml"
    rejected = [r for r in rejected if not (
        str(r) == "harness.yaml" and base_meta.is_file() and (d / "harness.yaml").is_file()
        and (d / "harness.yaml").read_bytes() == base_meta.read_bytes())]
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


def opencode_session(prompt: str, cwd: Path, *, log: Path, timeout: int = 2400) -> str:
    """One agentic improver session in OpenCode on the pilot's agent model (via the proxy)."""
    oc = config.OPENCODE_DIR / "packages" / "opencode"
    cmd = ["timeout", "--kill-after=30s", str(timeout), str(config.BUN), "run", "--cwd", str(oc),
           "--conditions=browser", "src/index.ts", "run", prompt, "--dir", str(cwd),
           "--model", config.IMPROVER_MODEL, "--format", "json"]
    env = {**os.environ, "PATH": f"{LAB / 'bin'}:{os.environ.get('PATH', '')}",
           "OPENCODE_PERMISSION": json.dumps({"external_directory": {"*": "deny"}})}
    p = subprocess.run(cmd, text=True, capture_output=True, cwd=oc, env=env)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(p.stdout + "\n--- stderr ---\n" + p.stderr[-4000:])
    texts = []
    for ln in p.stdout.splitlines():
        try:
            e = json.loads(ln)
        except json.JSONDecodeError:
            continue
        part = e.get("part") if isinstance(e.get("part"), dict) else {}
        if part.get("type") == "text" and part.get("text"):
            texts.append(part["text"])
    if p.returncode != 0 and not texts:
        raise RuntimeError(f"improver session failed rc={p.returncode}: {p.stderr[-300:]}")
    with _LOCK, (RESULTS / "improver_calls.jsonl").open("a") as fh:
        fh.write(json.dumps({"t": time.time(), "cwd": str(cwd), "model": config.IMPROVER_MODEL,
                             "rc": p.returncode}) + "\n")
    return texts[-1] if texts else ""


def improver_session(prompt: str, cwd: Path, *, log: Path, timeout: int = 2400) -> str:
    if os.environ.get("LAB_IMPROVER") == "opencode":
        return opencode_session(prompt, cwd, log=log, timeout=timeout)
    return claude_session(prompt, cwd, log=log, timeout=timeout)
