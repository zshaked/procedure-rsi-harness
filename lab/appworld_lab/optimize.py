"""A0 baselines on AppWorld: ACE and a GEPA-style optimizer, plus `eval` for any harness.

All three write graded runs to $LAB_RUNS_DIR/appworld/runs.jsonl (arm, harness version, parent,
edit diff), so `python lab/runlog.py ingest-appworld` puts them in the shared run log next to
every other arm. A harness here is a directory holding guidance.md (the playbook / prompt
addendum the agent reads). Optimisation uses AppWorld's train split; evaluation uses dev.

  ace   Agentic Context Engineering (Zhang et al., 2025), offline mode: for each train task the
        generator (the agent with the current playbook) runs; a reflector reads the trajectory
        and the task's test results and extracts lessons; a curator turns them into delta
        operations (ADD / UPDATE / REMOVE of itemised bullets, each with helpful/harmful
        counters). No full rewrites, so the playbook grows incrementally.
  gepa  GEPA-style reflective evolution (Agrawal et al., 2025): a pool of candidate playbooks with
        per-task scores on a Pareto set; each iteration samples a parent from the Pareto front
        (weighted by how many tasks it is best on), runs it on a train minibatch, asks the
        reflector to rewrite the playbook from the failures, runs the child on the same
        minibatch, and keeps it (then scores it on the Pareto set) only if it improves.
  eval  run a harness on dev tasks.

Every subcommand takes --dry-run (no network, canned model replies; AppWorld still executes)
and --budget-usd (stops starting new work past this much spend in this invocation).

    python lab/appworld_lab/optimize.py ace  --train 10 --dry-run
    python lab/appworld_lab/optimize.py gepa --iters 4 --minibatch 3 --pareto 6 --dry-run
    python lab/appworld_lab/optimize.py eval --harness DIR --dev 10 --tag aw_ace_eval
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent  # noqa: E402
import llm  # noqa: E402

TRAJ_CHARS = 24_000


def task_ids(split: str, n: int, seed: int) -> list[str]:
    from appworld import load_task_ids
    ids = load_task_ids(split)
    if n and n < len(ids):
        ids = sorted(random.Random(seed).sample(ids, n))
    return ids


def write_harness(d: Path, text: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "guidance.md").write_text(text)
    return d


def diff(a: str, b: str) -> str:
    return "\n".join(difflib.unified_diff(a.splitlines(), b.splitlines(), "parent/guidance.md",
                                          "child/guidance.md", lineterm=""))


def evidence(rec: dict) -> str:
    traj = Path(rec["trajectory"])
    steps = [json.loads(l) for l in traj.read_text().splitlines()] if traj.is_file() else []
    parts = [f"### step {e['step']}\n{(e.get('code') or '(no code)')[:1500]}\n--- output ---\n"
             f"{(e.get('output') or '')[:1500]}" for e in steps]
    text = "\n".join(parts)
    if len(text) > TRAJ_CHARS:
        text = text[:TRAJ_CHARS // 2] + "\n...[middle omitted]...\n" + text[-TRAJ_CHARS // 2:]
    tests = "\n".join(f"- {'PASS' if t['passed'] else 'FAIL'}: {t.get('requirement')}" for t in rec["tests"])
    return (f"Task: {rec.get('instruction', '')}\nScore: {rec['pass_count']}/{rec['num_tests']} tests"
            f"{' (error: ' + rec['error'] + ')' if rec.get('error') else ''}\n\nTests:\n{tests}\n\n"
            f"Trajectory:\n{text}")


def json_block(text: str):
    m = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


class Spend:
    def __init__(self, cap: float):
        self.cap, self.start = cap, llm.spend() or 0.0

    def used(self) -> float:
        return (llm.spend() or 0.0) - self.start

    def ok(self) -> bool:
        if self.cap and self.used() >= self.cap:
            print(f"budget for this run reached (${self.used():.2f} >= ${self.cap:.2f}); stopping",
                  flush=True)
            return False
        return True


# ---------------------------------------------------------------------------------------- ACE
REFLECT = """You review one attempt by an AI agent that operates apps through Python code
(AppWorld). Below are the task, the tests that grade it (PASS/FAIL), and the agent's trajectory.

{evidence}

The agent currently follows this playbook (bullets with ids):
{playbook}

Diagnose what went wrong or right and why, citing steps. Then extract lessons that would help on
OTHER tasks in these apps (API usage patterns, pagination, checking results, answer format,
common pitfalls). Also say which existing bullets helped or misled the agent.
Reply with a ```json block: {{"diagnosis": "...", "lessons": ["..."],
"bullet_feedback": [{{"id": "...", "tag": "helpful|harmful|neutral"}}]}}"""

CURATE = """You maintain a playbook of short, general, actionable bullets for an AI agent that
operates apps through Python code. Current playbook:
{playbook}

New lessons from a reflection:
{lessons}

Propose delta operations only (no rewrite). Add a bullet only if no existing bullet covers it;
prefer UPDATE to sharpen an existing bullet; REMOVE bullets that are wrong or redundant. Bullets
must be general: never mention a specific task, person or value.
Reply with a ```json block: {{"operations": [{{"op": "ADD", "section": "...", "content": "..."}},
{{"op": "UPDATE", "id": "...", "content": "..."}}, {{"op": "REMOVE", "id": "..."}}]}}"""

DRY_REFLECT = '```json\n{"diagnosis": "dry run", "lessons": ["Check pagination."], "bullet_feedback": []}\n```'
DRY_CURATE = ('```json\n{"operations": [{"op": "ADD", "section": "apis", "content": '
              '"Loop over page_index until an API returns an empty page."}]}\n```')


def render(pb: dict) -> str:
    if not pb["bullets"]:
        return "(empty)"
    out, by = [], {}
    for b in pb["bullets"]:
        by.setdefault(b["section"], []).append(b)
    for sec, bs in by.items():
        out.append(f"## {sec}")
        out += [f"- [{b['id']}] helpful={b['helpful']} harmful={b['harmful']} :: {b['content']}" for b in bs]
    return "\n".join(out)


def guidance_from(pb: dict) -> str:
    return "Playbook of lessons from earlier tasks (apply where relevant):\n" + render(pb)


def ace(a) -> None:
    work = Path(a.work) / "ace"
    state_p = work / "state.json"
    S = json.loads(state_p.read_text()) if state_p.is_file() else {
        "bullets": [], "next_id": 1, "done": [], "versions": []}
    spend = Spend(a.budget_usd)
    tasks = task_ids("train", a.train, a.seed) * a.epochs
    for i, t in enumerate(tasks):
        key = f"{i}:{t}"
        if key in S["done"]:
            continue
        if not spend.ok():
            break
        parent_txt = guidance_from(S)
        ver = len(S["versions"])
        h = write_harness(work / f"h{ver:03d}", parent_txt)
        rec = agent.run_task(t, tag=f"{a.tag}_ace", harness=str(h), arm="A0-ace", max_steps=a.max_steps,
                             parent=S["versions"][-1] if S["versions"] else None)
        if ver == 0 or not S["versions"] or S["versions"][-1] != rec["harness"]:
            S["versions"].append(rec["harness"])
        try:
            r = llm.chat([{"role": "user", "content": REFLECT.format(evidence=evidence(rec), playbook=render(S))}],
                         dry_reply=DRY_REFLECT)
            refl = json_block(r["text"]) or {}
            for fb in refl.get("bullet_feedback") or []:
                for b in S["bullets"]:
                    if b["id"] == fb.get("id") and fb.get("tag") in ("helpful", "harmful"):
                        b[fb["tag"]] += 1
            c = llm.chat([{"role": "user", "content": CURATE.format(
                playbook=render(S), lessons="\n".join(f"- {x}" for x in refl.get("lessons") or []))}],
                dry_reply=DRY_CURATE)
            ops = (json_block(c["text"]) or {}).get("operations") or []
        except llm.BudgetStop as e:
            print(f"budget stop: {e}", flush=True)
            break
        for op in ops[: a.max_ops]:
            kind = str(op.get("op", "")).upper()
            if kind == "ADD" and op.get("content"):
                S["bullets"].append({"id": f"b{S['next_id']}", "section": str(op.get("section") or "general")[:40],
                                     "content": str(op["content"])[:400], "helpful": 0, "harmful": 0})
                S["next_id"] += 1
            elif kind == "UPDATE":
                for b in S["bullets"]:
                    if b["id"] == op.get("id") and op.get("content"):
                        b["content"] = str(op["content"])[:400]
            elif kind == "REMOVE":
                S["bullets"] = [b for b in S["bullets"] if b["id"] != op.get("id")]
        S["bullets"] = [b for b in S["bullets"] if b["harmful"] - b["helpful"] < 3]  # prune
        S["done"].append(key)
        work.mkdir(parents=True, exist_ok=True)
        state_p.write_text(json.dumps(S, indent=1))
        print(f"[ace] {i + 1}/{len(tasks)} {t}: score {rec['score']:.2f}; playbook {len(S['bullets'])} bullets; "
              f"spent ${spend.used():.3f}", flush=True)
    final = write_harness(work / "final", guidance_from(S))
    print(f"[ace] final playbook -> {final}/guidance.md ({len(S['bullets'])} bullets)", flush=True)
    if a.dev:
        evaluate(final, a.dev, f"{a.tag}_ace_eval", "A0-ace", a, spend, parent_text="")


# --------------------------------------------------------------------------------------- GEPA
MUTATE = """You improve the instructions ("playbook") given to an AI agent that operates apps
through Python code (AppWorld). Current playbook:
<<<
{playbook}
>>>

Here are attempts that used it, with their tests and trajectories:
{evidence}

Identify what the agent got wrong and what general guidance would have prevented it, keeping what
already works. Write the complete improved playbook. Keep it general (no task-specific names or
values), concise (under 600 words), and actionable.
Reply with the new playbook inside a ```text block."""

DRY_MUTATE = "```text\nAlways read an API's documentation before calling it, and page through results.\n```"


def gepa(a) -> None:
    work = Path(a.work) / "gepa"
    work.mkdir(parents=True, exist_ok=True)
    state_p = work / "state.json"
    rng = random.Random(a.seed)
    train = task_ids("train", 0, a.seed)
    pareto = sorted(rng.sample(train, a.pareto))
    pool_tasks = [t for t in train if t not in pareto]
    spend = Spend(a.budget_usd)
    S = json.loads(state_p.read_text()) if state_p.is_file() else {"cands": [], "iter": 0}

    def score_on(text: str, tasks: list[str], tag: str, parent: str | None, d: str | None) -> dict:
        h = write_harness(work / f"c{len(S['cands']):03d}_{tag}", text)
        out = {}
        for t in tasks:
            if not spend.ok():
                break
            r = agent.run_task(t, tag=f"{a.tag}_gepa_{tag}", harness=str(h), arm="A0-gepa",
                               max_steps=a.max_steps, parent=parent, edit_diff=d)
            out[t] = r
        return out

    if not S["cands"]:
        seed_text = ""  # GEPA starts from the plain agent's prompt
        recs = score_on(seed_text, pareto, "seed", None, None)
        S["cands"].append({"text": seed_text, "parent": None, "version": agent.harness_version(None),
                           "scores": {t: r["score"] for t, r in recs.items()}})
        state_p.write_text(json.dumps(S, indent=1))
    while S["iter"] < a.iters and spend.ok():
        S["iter"] += 1
        # Pareto front: candidates that are best on at least one Pareto task, weighted by count
        best = {t: max(c["scores"].get(t, 0) for c in S["cands"]) for t in pareto}
        wins = [sum(1 for t in pareto if c["scores"].get(t, -1) >= best[t] and best[t] > 0) for c in S["cands"]]
        weights = [w if w else 0.0 for w in wins]
        pi = rng.choices(range(len(S["cands"])), weights=weights)[0] if sum(weights) else 0
        parent = S["cands"][pi]
        mb = rng.sample(pool_tasks, a.minibatch)
        p_recs = score_on(parent["text"], mb, f"i{S['iter']}p", parent["parent"], None)
        if not p_recs:
            break
        ev = "\n\n".join(evidence(r) for r in p_recs.values())
        try:
            m = llm.chat([{"role": "user", "content": MUTATE.format(playbook=parent["text"] or "(empty: the agent has no extra instructions)",
                                                                   evidence=ev[: 3 * TRAJ_CHARS])}],
                         dry_reply=DRY_MUTATE)
        except llm.BudgetStop as e:
            print(f"budget stop: {e}", flush=True)
            break
        mm = re.search(r"```(?:text|markdown)?\s*\n(.*?)```", m["text"], re.S)
        child = (mm.group(1) if mm else m["text"]).strip()[:6000]
        c_recs = score_on(child, mb, f"i{S['iter']}c", parent["version"], diff(parent["text"], child))
        ps = sum(r["score"] for r in p_recs.values()) / len(p_recs)
        cs = sum(r["score"] for r in c_recs.values()) / max(1, len(c_recs))
        line = f"[gepa] iter {S['iter']}: parent {pi} minibatch {ps:.2f} -> child {cs:.2f}"
        if c_recs and cs > ps:
            full = score_on(child, pareto, f"i{S['iter']}pareto", parent["version"], diff(parent["text"], child))
            S["cands"].append({"text": child, "parent": parent["version"],
                               "version": agent.harness_version(str(work / f"c{len(S['cands']):03d}_i{S['iter']}pareto")),
                               "scores": {t: r["score"] for t, r in full.items()}})
            line += f"; kept as candidate {len(S['cands']) - 1} (Pareto mean {sum(r['score'] for r in full.values()) / max(1, len(full)):.2f})"
        else:
            line += "; rejected"
        state_p.write_text(json.dumps(S, indent=1))
        print(line + f"; spent ${spend.used():.3f}", flush=True)
    agg = [sum(c["scores"].values()) / max(1, len(c["scores"])) for c in S["cands"]]
    bi = max(range(len(agg)), key=lambda i: agg[i])
    final = write_harness(work / "final", S["cands"][bi]["text"])
    print(f"[gepa] best candidate {bi} (Pareto mean {agg[bi]:.2f}) -> {final}/guidance.md", flush=True)
    if a.dev:
        evaluate(final, a.dev, f"{a.tag}_gepa_eval", "A0-gepa", a, spend, parent_text="")


# --------------------------------------------------------------------------------------- eval
def evaluate(h: Path | None, n: int, tag: str, arm: str, a, spend: Spend, parent_text: str = "") -> None:
    txt = (h / "guidance.md").read_text() if h and (h / "guidance.md").is_file() else ""
    d = diff(parent_text, txt) if txt else None
    scores = []
    for t in task_ids("dev", n, a.seed):
        if not spend.ok():
            break
        r = agent.run_task(t, tag=tag, harness=str(h) if h else None, arm=arm, max_steps=a.max_steps,
                           parent=agent.harness_version(None) if txt else None, edit_diff=d)
        scores.append(r["score"])
        print(f"[eval {tag}] {t}: {r['score']:.2f} (${r['cost_ledger']})", flush=True)
    if scores:
        print(f"[eval {tag}] mean task-goal score {sum(scores) / len(scores):.3f} over {len(scores)} dev tasks", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("ace", "gepa", "eval"):
        s = sub.add_parser(name)
        s.add_argument("--work", default="", help="default: $LAB_RUNS_DIR/appworld/optim")
        s.add_argument("--tag", default="aw")
        s.add_argument("--seed", type=int, default=0)
        s.add_argument("--max-steps", type=int, default=40)
        s.add_argument("--dev", type=int, default=0 if name != "eval" else 10, help="dev tasks to evaluate on")
        s.add_argument("--budget-usd", type=float, default=0.0)
        s.add_argument("--dry-run", action="store_true")
        if name == "ace":
            s.add_argument("--train", type=int, default=10)
            s.add_argument("--epochs", type=int, default=1)
            s.add_argument("--max-ops", type=int, default=4)
        if name == "gepa":
            s.add_argument("--iters", type=int, default=4)
            s.add_argument("--minibatch", type=int, default=3)
            s.add_argument("--pareto", type=int, default=6)
        if name == "eval":
            s.add_argument("--harness", default="", help="dir with guidance.md (default: plain agent)")
            s.add_argument("--arm", default="eval")
    a = ap.parse_args()
    a.work = a.work or str(agent.RUNS / "appworld" / "optim")
    if a.dry_run:
        os.environ["LAB_DRY_RUN"] = "1"
        a.work = a.work.rstrip("/") + "_dryrun"
        a.tag = a.tag + "_dry"
        agent.RUNS = agent.RUNS / "dryrun"  # dry-run records never mix with real ones
    if a.cmd == "ace":
        ace(a)
    elif a.cmd == "gepa":
        gepa(a)
    else:
        evaluate(Path(a.harness) if a.harness else None, a.dev, a.tag, a.arm, a, Spend(a.budget_usd))


if __name__ == "__main__":
    main()
