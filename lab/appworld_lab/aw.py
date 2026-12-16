"""Shared pieces for the AppWorld data engine (lab/variants.py) and the AppWorld arms.

- run_many: graded runs in parallel worker processes, resumable, each appended to
  $LAB_RUNS_DIR/appworld/runs.jsonl and (when pyarrow is installed) to the shared run log
- views: what an improver is shown, under three information conditions
    scores        per-task score only
    summaries     per-task score, failed tests and a behaviour summary (no raw trajectory)
    trajectories  failed tasks' raw trajectories with their test results (Meta-Harness style)
- improve: one improver call that returns a new guidance.md (the harness)
- embed: MiniLM on CPU when the model is available locally, else TF-IDF + SVD (no network)
Credentials and endpoints come only from the environment (see llm.py).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import random
import re
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import agent  # noqa: E402
import llm  # noqa: E402

TRAJ_CHARS = 12_000


# ------------------------------------------------------------------------------ tasks and runs
def task_ids(split: str, n: int = 0, seed: int = 0) -> list[str]:
    from appworld import load_task_ids
    ids = sorted(load_task_ids(split))
    if n and n < len(ids):
        ids = sorted(random.Random(seed).sample(ids, n))
    return ids


def write_harness(d: Path, text: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "guidance.md").write_text(text)
    return d


def harness_text(d: str | Path | None) -> str:
    if not d:
        return ""
    p = Path(d) / "guidance.md"
    return p.read_text() if p.is_file() else ""


def diff(a: str, b: str) -> str:
    return "\n".join(difflib.unified_diff(a.splitlines(), b.splitlines(), "parent/guidance.md",
                                          "child/guidance.md", lineterm=""))


def done_index() -> dict[tuple, dict]:
    p = agent.RUNS / "appworld" / "runs.jsonl"
    out = {}
    for l in p.read_text().splitlines() if p.is_file() else []:
        try:
            r = json.loads(l)
        except json.JSONDecodeError:
            continue
        if r.get("error", "") and str(r["error"]).startswith("budget stop"):
            continue
        out[(r["tag"], r["task"], r.get("seed"), r.get("harness"), r.get("instruction") if r.get("synthetic") else None)] = r
    return out


def _job(kw: dict) -> dict:
    if kw.pop("_dry", False):
        os.environ["LAB_DRY_RUN"] = "1"
    runs = kw.pop("_runs", None)
    if runs:
        agent.RUNS = Path(runs)
    return agent.run_task(**kw)


def _log(rec: dict) -> None:
    try:
        import runlog
    except ImportError:  # pyarrow missing: runs.jsonl still has it; ingest later
        return
    if rec.get("model") != "dry-run":
        runlog.append([runlog.from_appworld(rec)], f"appworld/{rec['tag']}")


def run_many(jobs: list[dict], workers: int = 1, budget_usd: float = 0.0) -> list[dict]:
    """jobs: run_task kwargs. Skips finished ones; returns all records (finished + new)."""
    idx = done_index()
    out, todo = [], []
    for j in jobs:
        key = (j["tag"], j["task_id"], j.get("seed", 100), agent.harness_version(j.get("harness")),
               j.get("instruction_override"))
        if key in idx:
            out.append(idx[key])
        else:
            todo.append(j)
    if not todo:
        return out
    spent = 0.0
    extra = {"_dry": llm.dry(), "_runs": str(agent.RUNS), "parallel": workers > 1}
    if workers <= 1:
        for j in todo:
            if budget_usd and spent >= budget_usd:
                print(f"  run budget ${budget_usd:.2f} reached; {len(todo) - len(out)} runs not started", flush=True)
                break
            r = agent.run_task(**j, parallel=False)
            spent += r["cost_usage"]
            _log(r)
            out.append(r)
            if r.get("error", "") and str(r["error"]).startswith("budget stop"):
                break
        return out
    with ProcessPoolExecutor(workers) as ex:
        futs = {}
        it = iter(todo)
        for j in [next(it, None) for _ in range(workers)]:
            if j:
                futs[ex.submit(_job, {**j, **extra})] = j
        while futs:
            for f in as_completed(list(futs)):
                futs.pop(f)
                r = f.result()
                spent += r["cost_usage"]
                _log(r)
                out.append(r)
                stop = (budget_usd and spent >= budget_usd) or str(r.get("error") or "").startswith("budget stop")
                nxt = None if stop else next(it, None)
                if nxt:
                    futs[ex.submit(_job, {**nxt, **extra})] = nxt
                break
    return out


def mean(xs) -> float:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else float("nan")


def by_task(recs: list[dict]) -> dict[str, float]:
    per = {}
    for r in recs:
        per.setdefault(r["task"], []).append(r["score"])
    return {t: mean(v) for t, v in per.items()}


# --------------------------------------------------------------------------------- evidence views
def summary_line(r: dict) -> str:
    traj = Path(r["trajectory"])
    steps, apis, errs = 0, {}, 0
    for l in traj.read_text().splitlines() if traj.is_file() else []:
        e = json.loads(l)
        steps += 1
        for m in re.findall(r"apis\.(\w+)\.(\w+)\(", e.get("code") or ""):
            apis[".".join(m)] = apis.get(".".join(m), 0) + 1
        errs += "Traceback" in (e.get("output") or "")
    top = ", ".join(f"{k} x{v}" for k, v in sorted(apis.items(), key=lambda kv: -kv[1])[:6])
    return f"{steps} steps, {errs} with errors; API calls: {top or 'none'}"


def trajectory_view(r: dict) -> str:
    traj = Path(r["trajectory"])
    steps = [json.loads(l) for l in traj.read_text().splitlines()] if traj.is_file() else []
    text = "\n".join(f"### step {e['step']}\n{(e.get('code') or '(no code)')[:1200]}\n--- output ---\n"
                     f"{(e.get('output') or '')[:1200]}" for e in steps)
    if len(text) > TRAJ_CHARS:
        text = text[:TRAJ_CHARS // 2] + "\n...[middle omitted]...\n" + text[-TRAJ_CHARS // 2:]
    return text


def tests_view(r: dict) -> str:
    return "\n".join(f"  - {'PASS' if t['passed'] else 'FAIL'}: {t.get('requirement')}" for t in r.get("tests", []))


def view(recs: list[dict], condition: str, max_traj: int = 4) -> str:
    """Evidence for an improver under one information condition."""
    recs = sorted(recs, key=lambda r: (r["score"], r["task"]))
    if condition == "scores":
        return "\n".join(f"- task: {r.get('instruction', '')[:300]}\n  score: {r['score']:.2f}" for r in recs)
    if condition == "summaries":
        return "\n".join(f"- task: {r.get('instruction', '')[:300]}\n  score: {r['score']:.2f}; "
                         f"{summary_line(r)}\n  failed tests:\n" +
                         "\n".join(f"  - {t.get('requirement')}" for t in r.get("tests", []) if not t["passed"])
                         for r in recs)
    if condition == "trajectories":
        failed = [r for r in recs if r["score"] < 1.0][:max_traj] or recs[:max_traj]
        rest = "\n".join(f"- task: {r.get('instruction', '')[:200]} score {r['score']:.2f}" for r in recs)
        return ("Scores on all tasks:\n" + rest + "\n\nFailed tasks in full:\n" +
                "\n\n".join(f"## Task: {r.get('instruction', '')}\nScore {r['score']:.2f}\nTests:\n"
                            f"{tests_view(r)}\nTrajectory:\n{trajectory_view(r)}" for r in failed))
    raise ValueError(condition)


IMPROVE = """You improve the HARNESS of an AI agent that completes tasks for a person by operating
their apps (email, music, shopping, payments, notes, ...) through Python code in AppWorld. The
harness is extra guidance the agent always reads. Current harness:
<<<
{harness}
>>>

Evidence from the agent's recent attempts ({condition}):
{evidence}

{focus}Write the complete improved harness: general, actionable guidance that would raise the
agent's success on OTHER tasks in these apps. Never mention a specific task, person or value.
Keep it under {words} words. Reply with the harness inside a ```text block."""

DRY_IMPROVE = "```text\n- Read each API's documentation before calling it.\n- Page through results until empty.\n```"


def improve(harness: str, evidence: str, condition: str, *, focus: str = "", words: int = 600,
            temperature: float | None = 1.0) -> tuple[str, dict]:
    prompt = IMPROVE.format(harness=harness or "(empty: the agent has no extra guidance)", condition=condition,
                            evidence=evidence[:60_000], focus=focus + "\n\n" if focus else "", words=words)
    r = llm.chat([{"role": "user", "content": prompt}], temperature=temperature, dry_reply=DRY_IMPROVE)
    m = re.search(r"```(?:text|markdown)?\s*\n(.*?)```", r["text"], re.S)
    return (m.group(1) if m else r["text"]).strip()[:8000], r


def json_block(text: str):
    m = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


# ------------------------------------------------------------------------------------- embeddings
_EMB = {}


def embed(texts: list[str]):
    """L2-normalised vectors. MiniLM if it loads without network, else TF-IDF + SVD on these texts."""
    import numpy as np
    if "m" not in _EMB:
        try:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            from sentence_transformers import SentenceTransformer
            _EMB["m"] = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu")
            _EMB["kind"] = "minilm"
        except Exception:
            _EMB["m"], _EMB["kind"] = None, "tfidf"
    if _EMB["m"] is not None:
        return np.asarray(_EMB["m"].encode([t[:4000] or "(empty)" for t in texts], normalize_embeddings=True))
    from sklearn.decomposition import TruncatedSVD
    from sklearn.feature_extraction.text import TfidfVectorizer
    X = TfidfVectorizer(max_features=20000, ngram_range=(1, 2)).fit_transform([t or "(empty)" for t in texts])
    k = max(2, min(128, X.shape[0] - 1, X.shape[1] - 1))
    V = TruncatedSVD(k, random_state=0).fit_transform(X) if X.shape[0] > 2 else X.toarray()
    return V / (np.linalg.norm(V, axis=1, keepdims=True) + 1e-9)


def embed_kind() -> str:
    return _EMB.get("kind", "unloaded")


def spearman(x, y) -> float | None:
    from scipy.stats import spearmanr
    if len(x) < 3:
        return None
    r = spearmanr(x, y).statistic
    return None if r != r else float(r)


def short_hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:12]
