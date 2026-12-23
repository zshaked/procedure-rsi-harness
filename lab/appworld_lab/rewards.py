"""A9 better reward: score the same logged edits with several rewards and ask which one best
predicts an edit's real (gold) effect on runs it never saw.

Data: logged AppWorld runs of child harnesses (parent_version + edit_diff) and of their parents
on the same tasks, with 2+ seeds. Seeds are split in two halves. For every edit and reward:
    reward delta  = mean reward(child) - mean reward(parent) on half A
    gold delta    = mean pass rate(child) - mean pass rate(parent) on half B
Reported per reward: Spearman(reward delta, gold delta) over edits, and split-half reliability
(Spearman of the reward delta on half A vs half B).

Rewards per run:
  pass       1 if every test passed (the plain success signal)
  partial    fraction of tests passed (per-test partial credit)
  critic     trajectory critic, 0-10, one LLM call (gold tests not shown)
  checklist  the judge writes a checklist from the instruction and marks each item from the
             trajectory; fraction met (gold tests not shown)
  ensemble   mean of 3 independent critic calls at temperature 1
The LLM rewards use LAB_JUDGE_MODEL (default deepseek/deepseek-v4.1-flash) and are cached
under $LAB_RUNS_DIR/appworld/rewards/.
"""
from __future__ import annotations

import json
import os
import random
from pathlib import Path

import aw

JUDGE = os.environ.get("LAB_JUDGE_MODEL", "deepseek/deepseek-v4.1-flash")

CRITIC = """An AI agent tried to do a task for a person by operating apps through Python code.
Task: {instruction}

Its last steps (code and outputs):
{traj}

How likely is it that the task was completed fully and correctly? Reply with a ```json block:
{{"score": <0-10>, "why": "<one sentence>"}}"""

CHECKLIST = """An AI agent tried to do a task for a person by operating apps through Python code.
Task: {instruction}

Its last steps (code and outputs):
{traj}

First write a checklist of 3-8 concrete things that must be true if the task was done right.
Then mark each item met or not met, from the steps above only. Reply with a ```json block:
{{"items": [{{"item": "...", "met": true}}]}}"""


def _traj(r: dict, n: int = 8) -> str:
    p = Path(r.get("trajectory") or "")
    steps = [json.loads(l) for l in p.read_text().splitlines() if l.strip()][-n:] if p.is_file() else []
    return "\n".join(f"[{s['step']}] {s.get('code') or ''}\n-> {(s.get('output') or '')[:600]}" for s in steps)[:12000]


class Rewarder:
    def __init__(self):
        self.dir = aw.agent.RUNS / "appworld" / "rewards"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.cache_p = self.dir / "cache.jsonl"
        self.cache = {}
        for l in self.cache_p.read_text().splitlines() if self.cache_p.is_file() else []:
            d = json.loads(l)
            self.cache[d["key"]] = d["value"]
        self.cost = 0.0
        self.calls = 0

    def _llm(self, kind: str, r: dict, i: int = 0) -> float | None:
        key = f"{kind}|{i}|{r['trajectory']}"
        if key in self.cache:
            return self.cache[key]
        prompt = (CRITIC if kind == "critic" else CHECKLIST).format(instruction=r.get("instruction", ""), traj=_traj(r))
        dry = ('```json\n{"score": %d, "why": "dry"}\n```' % round(10 * r["score"]) if kind == "critic" else
               '```json\n{"items": [{"item": "dry", "met": %s}]}\n```' % ("true" if r["score"] > 0.5 else "false"))
        res = aw.llm.chat([{"role": "user", "content": prompt}], model=JUDGE, max_tokens=1500,
                          temperature=0.0 if i == 0 else 1.0, dry_reply=dry)
        self.cost += res["cost"]
        self.calls += 1
        j = aw.json_block(res["text"]) or {}
        try:
            v = (float(j["score"]) / 10 if kind == "critic" else
                 sum(bool(x.get("met")) for x in j["items"]) / max(1, len(j["items"])))
        except (KeyError, TypeError, ValueError):
            v = None
        self.cache[key] = v
        with self.cache_p.open("a") as fh:
            fh.write(json.dumps({"key": key, "value": v}) + "\n")
        return v

    def all(self, r: dict) -> dict:
        crit = [self._llm("critic", r, i) for i in range(3)]
        return {"pass": float(bool(r.get("success"))), "partial": r["score"], "critic": crit[0],
                "checklist": self._llm("checklist", r), "ensemble": aw.mean(crit)}


REWARDS = ["pass", "partial", "critic", "checklist", "ensemble"]


def compare(max_runs: int = 300, seed: int = 0, runs: list | None = None) -> dict:
    import worldmodel
    if runs is None:  # an explicitly empty list stays empty: it must not fall back to the log
        runs = worldmodel.load_runs(allowed_tasks=aw.task_ids("train"))
    runs = [r for r in runs if not r.get("synthetic") and r.get("trajectory")]
    by_h, seen = {}, set()
    for r in runs:  # one run per (harness, task, seed): the same plain run is logged under many tags
        k = (r["harness"], r["task"], r["seed"])
        if k not in seen:
            seen.add(k)
            by_h.setdefault(r["harness"], []).append(r)
    edits = []  # (child harness, parent harness)
    for r in runs:
        if r.get("parent_version") and r.get("edit_diff") and r["parent_version"] in by_h:
            edits.append((r["harness"], r["parent_version"]))
    edits = sorted(set(edits))
    random.Random(seed).shuffle(edits)
    rw = Rewarder()
    used = 0
    rows = []
    for child, parent in edits:
        cr, pr = by_h[child], by_h[parent]
        tasks = {r["task"] for r in cr} & {r["task"] for r in pr}
        seeds = sorted({r["seed"] for r in cr if r["task"] in tasks} & {r["seed"] for r in pr if r["task"] in tasks})
        if len(seeds) < 2:
            continue
        halves = (set(seeds[0::2]), set(seeds[1::2]))
        need = [r for r in cr + pr if r["task"] in tasks]
        if used + len(need) > max_runs:
            break
        used += len(need)
        vals = {id(r): rw.all(r) for r in need}

        def delta(half, key):
            c = aw.mean(vals[id(r)][key] for r in cr if r["task"] in tasks and r["seed"] in half)
            p = aw.mean(vals[id(r)][key] for r in pr if r["task"] in tasks and r["seed"] in half)
            return c - p

        row = {"child": child, "parent": parent, "tasks": len(tasks), "seeds": len(seeds),
               "gold_B": delta(halves[1], "partial")}
        for k in REWARDS:
            row[f"{k}_A"], row[f"{k}_B"] = delta(halves[0], k), delta(halves[1], k)
        rows.append(row)
    res = {"n_edits": len(rows), "runs_scored": used, "judge_model": JUDGE, "llm_calls": rw.calls,
           "llm_cost": round(rw.cost, 4)}
    if len(rows) >= 3:
        for k in REWARDS:
            res[k] = {"spearman_vs_gold_heldout": aw.spearman([r[f"{k}_A"] for r in rows], [r["gold_B"] for r in rows]),
                      "split_half_reliability": aw.spearman([r[f"{k}_A"] for r in rows], [r[f"{k}_B"] for r in rows])}
    else:
        res["error"] = "need >= 3 edits with parent and child runs on 2+ shared seeds"
    (rw.dir / "a9_result.json").write_text(json.dumps({**res, "rows": rows}, indent=1, default=str))
    return res
