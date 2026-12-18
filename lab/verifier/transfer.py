"""Track T3, step 1: do verifiers transfer to tasks whose tests they never saw?

A self-improving harness can only improve as far as its verifier is right. AppWorld's own tests are
a correct verifier, but an optimizer may not read them on the tasks it is scored on. This script
scores candidate verifiers on logged runs, grouped by AppWorld split, so a verifier built from
TRAIN-split information is judged only on runs of DEV/TEST-split tasks.

Verifiers (each returns p = probability the run fully succeeded):
  self_report  1.0 if the agent called complete_task, else 0.0 (what an agent believes about itself)
  judge        zero-shot LLM judge: task instruction + trajectory -> p
  checklist    the same judge, also given a generic checklist distilled from TRAIN-split test
               requirements that runs failed (no task values; built by `checklist` below)

    # 1) build the generic checklist from train-split failures (no model calls)
    python lab/verifier/transfer.py checklist
    # 2) score runs with a verifier (model calls go through llm.py: LAB_LOCAL=1 for a pod model)
    python lab/verifier/transfer.py score --verifier judge --splits dev,test_normal --max-runs 400
    # 3) numbers only: AUROC, accept-a-failure rate, reject-a-success rate, by split
    python lab/verifier/transfer.py report

Outputs go to $LAB_RUNS_DIR/verifier/ (outside the repo: they hold AppWorld-derived text).
`report` prints numbers only and is safe to paste back.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "appworld_lab"))
sys.path.insert(0, str(HERE.parent))
import llm  # noqa: E402

RUNS = Path(os.environ.get("LAB_RUNS_DIR", Path.home() / "lab_runs"))
OUT = RUNS / "verifier"
SPLITS = ("train", "dev", "test_normal", "test_challenge")


def split_map() -> dict[str, str]:
    try:
        from appworld import load_task_ids
    except ImportError:
        raise SystemExit("needs AppWorld's python (for task splits): run with APPWORLD_PYTHON")
    m = {}
    for s in SPLITS:
        try:
            for t in load_task_ids(s):
                m[t] = s
        except Exception:  # noqa: BLE001  (a split may be missing from the local data)
            pass
    return m


def runs() -> list[dict]:
    p = RUNS / "appworld" / "runs.jsonl"
    out = []
    for line in p.read_text().splitlines() if p.is_file() else []:
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("completed") and r.get("score") is not None and r.get("model") != "dry-run" \
                and r.get("trajectory") and Path(r["trajectory"]).is_file():
            out.append(r)
    return out


def rid(r: dict) -> str:
    return f"{r['tag']}|{r['task']}|{r.get('seed', 100)}|{r.get('harness') or 'plain'}"


def traj_text(r: dict, limit: int = 12_000) -> str:
    steps = [json.loads(l) for l in Path(r["trajectory"]).read_text().splitlines() if l.strip()]
    text = "\n".join(f"### step {e.get('step')}\n{(e.get('code') or '(no code)')[:1200]}\n--- output ---\n"
                     f"{(e.get('output') or '')[:1200]}" for e in steps)
    return text if len(text) <= limit else text[: limit // 2] + "\n...[middle omitted]...\n" + text[-limit // 2:]


def self_report(r: dict) -> float:
    steps = Path(r["trajectory"]).read_text()
    return 1.0 if "complete_task(" in steps else 0.0


# ------------------------------------------------------------------------------------ checklist
def generic(req: str) -> str:
    """Strip anything task-specific from a test requirement (quoted values, numbers, names)."""
    s = re.sub(r"(['\"]).*?\1", "<value>", req or "")
    s = re.sub(r"\b\d[\d,.:/-]*\b", "<n>", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def build_checklist(top: int = 15) -> list[str]:
    sm = split_map()
    c = Counter()
    for r in runs():
        if sm.get(r["task"]) != "train":
            continue
        for t in r.get("tests", []):
            if not t.get("passed"):
                c[generic(t.get("requirement", ""))] += 1
    items = [k for k, _ in c.most_common(top) if k]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "checklist.json").write_text(json.dumps({"from_split": "train", "items": items,
                                                     "counts": dict(c.most_common(top))}, indent=1))
    return items


# ---------------------------------------------------------------------------------------- judge
JUDGE = """You check whether an AI agent FULLY and CORRECTLY completed a task in AppWorld (it
operates a person's apps through Python API calls). Judge only from the trajectory: the agent's
own claims are not evidence.

Task: {instruction}
{checklist}
Trajectory:
{trajectory}

Reply with JSON only: {{"p_success": <number between 0 and 1>, "reason": "<one sentence>"}}"""


def judge(r: dict, checklist: list[str] | None) -> tuple[float | None, dict]:
    cl = ""
    if checklist:
        cl = ("\nCommon ways runs fail (from other tasks; check each that applies):\n" +
              "\n".join(f"- {c}" for c in checklist) + "\n")
    msg = JUDGE.format(instruction=r.get("instruction", "")[:2000], checklist=cl, trajectory=traj_text(r))
    res = llm.chat([{"role": "user", "content": msg}], max_tokens=400, temperature=0.0,
                   dry_reply='{"p_success": 0.5, "reason": "dry run"}')
    m = re.search(r"\{.*\}", res["text"], re.S)
    try:
        p = float(json.loads(m.group(0))["p_success"]) if m else None
    except (ValueError, KeyError, TypeError):
        p = None
    if p is not None:
        p = min(1.0, max(0.0, p))
    return p, {"cost": res.get("cost", 0.0)}


def score(verifier: str, splits: list[str], max_runs: int) -> None:
    sm = split_map()
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"pred_{verifier}.jsonl"
    done = set()
    if out.is_file():
        done = {json.loads(l)["id"] for l in out.read_text().splitlines() if l.strip()}
    checklist = None
    if verifier == "checklist":
        cp = OUT / "checklist.json"
        if not cp.is_file():
            raise SystemExit("run `checklist` first")
        checklist = json.loads(cp.read_text())["items"]
    todo = [r for r in runs() if sm.get(r["task"]) in splits and rid(r) not in done][:max_runs]
    print(f"[verifier] {verifier}: {len(todo)} runs to score", flush=True)
    with out.open("a") as f:
        for i, r in enumerate(todo, 1):
            if verifier == "self_report":
                p, extra = self_report(r), {}
            else:
                p, extra = judge(r, checklist)
            f.write(json.dumps({"id": rid(r), "task": r["task"], "split": sm.get(r["task"]),
                                "success": bool(r.get("success")), "p": p, **extra}) + "\n")
            f.flush()
            if i % 25 == 0:
                print(f"[verifier] {i}/{len(todo)}", flush=True)


# --------------------------------------------------------------------------------------- report
def auroc(pos: list[float], neg: list[float]) -> float | None:
    if not pos or not neg:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def report(threshold: float) -> dict:
    out = {}
    for f in sorted(OUT.glob("pred_*.jsonl")):
        rows = [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
        by = {}
        for s in sorted({r["split"] for r in rows}):
            rs = [r for r in rows if r["split"] == s and r["p"] is not None]
            pos = [r["p"] for r in rs if r["success"]]
            neg = [r["p"] for r in rs if not r["success"]]
            by[s] = {"runs": len(rs), "unparsed": sum(1 for r in rows if r["split"] == s and r["p"] is None),
                     "base_success_rate": round(len(pos) / len(rs), 4) if rs else None,
                     "auroc": round(auroc(pos, neg), 4) if auroc(pos, neg) is not None else None,
                     "accepts_failure": round(sum(p >= threshold for p in neg) / len(neg), 4) if neg else None,
                     "rejects_success": round(sum(p < threshold for p in pos) / len(pos), 4) if pos else None,
                     "tasks": len({r["task"] for r in rs})}
        out[f.stem.replace("pred_", "")] = by
    print(json.dumps({"threshold": threshold, "verifiers": out}, indent=1))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("checklist")
    s = sub.add_parser("score")
    s.add_argument("--verifier", choices=["self_report", "judge", "checklist"], required=True)
    s.add_argument("--splits", default="dev,test_normal")
    s.add_argument("--max-runs", type=int, default=400)
    r = sub.add_parser("report")
    r.add_argument("--threshold", type=float, default=0.5)
    a = ap.parse_args()
    if a.cmd == "checklist":
        print(json.dumps(build_checklist(), indent=1))
    elif a.cmd == "score":
        score(a.verifier, [x.strip() for x in a.splits.split(",") if x.strip()], a.max_runs)
    else:
        report(a.threshold)


if __name__ == "__main__":
    main()
