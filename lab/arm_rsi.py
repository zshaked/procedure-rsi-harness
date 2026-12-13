"""Arm 1: the procedure-rsi-harness loop (DESIGN.md §6-7) ported to JobBench harness trees.

Mapping from the design:
  policy AOP_t       -> the c1..c7 harness tree the executor loads
  data roles (§7)    -> train split into Learning (L) and Search-validation (V); test untouched
  rollouts (§6.2)    -> k runs of the current harness per sampled learning task
  verifier (§4.2)    -> checklist verdicts per criterion. Mode `gold`: the train task's own rubric,
                        judged by the frozen grader (labels used = |L|+|V| train tasks). Other
                        modes are the plan's ablations and are not part of the first validation.
  critic + reflector -> one session reads failed criteria, trajectories and the within-task
                        contrast between the higher- and lower-scoring rollouts
  curator (§6.3)     -> typed edits, <= b_t per step (annealed 2 -> 1), each with rationale,
                        predicted-fix tasks and evidence; full edit history in context (RRSI)
  memory (§9)        -> knowledge_store.jsonl: every edit with provenance and its outcome
  gate (§7)          -> paired comparison on V vs the current harness: accept only if the mean
                        paired gain clears the noise floor (measured from two base runs on V),
                        at most one task regresses by more than 0.25, and a cost rule
                        (turns up >25% needs twice the floor)

    python lab/arm_rsi.py --steps 6 --batch 6 --k 2 --val 12
"""

from __future__ import annotations

import argparse
import json
import math
import random
import shutil
import statistics as st
from pathlib import Path

import common as C

EDIT_TYPES = {
    "playbook.add": "append a rule to guardrails.md (always-on) or a fact to LongTermMEMORY.md",
    "playbook.modify": "reword an existing rule/fact, keeping its [E..] id",
    "playbook.retire": "delete an existing rule/fact by its [E..] id",
    "prompt.edit": "change systemprompt.md",
    "tool_guidance.edit": "change tool_descriptions/tool_guidance.md",
    "skill.add": "add or change skills/<name>/SKILL.md (with a trigger line in guardrails.md)",
    "script.add": "add or change scripts/<name>.py (deterministic helper, documented)",
    "subagent.add": "add or change sub_agents/<name>/AGENT.md",
}

CURATOR_PROMPT = """You are the reflector and curator of a verifier-gated self-improvement loop.

An agent (Claude Code, fixed model) solves professional office tasks: it reads reference files
in a task folder and writes deliverables to an output directory. A grader checks deliverables
against a weighted checklist of criteria. You improve the agent's HARNESS -- the files in
./candidate/ (systemprompt.md, guardrails.md, LongTermMEMORY.md,
tool_descriptions/tool_guidance.md are always-on text, max 24,000 chars combined;
skills/<name>/SKILL.md, sub_agents/<name>/AGENT.md and scripts/<name>.py are optional).

## Evidence in this directory
  evidence/<task>/rollout_<i>.score         checklist score 0-1 for each rollout of this step
  evidence/<task>/rollout_<i>.verdicts.md   every criterion: PASS/FAIL, grader's reason
  evidence/<task>/rollout_<i>.trace.txt     the agent's trajectory
  evidence/<task>/rollout_<i>.outputs.txt   deliverable files written
  edit_history.md                           every earlier edit: type, rationale, gate outcome
  candidate/                                a copy of the CURRENT harness: edit this

## Do this
1. Critic: for each task, say in one line why the grader rejected what it rejected, grounded in
   the trajectory (not just restating the criterion).
2. Reflector: where a task has rollouts with different scores, contrast the better and worse
   ones. Extract general lessons: what a professional would do differently on MANY tasks.
3. Curator: make AT MOST {budget} typed edit(s) to ./candidate/. Allowed types:
{types}
   Every playbook line you add starts with an id `[E{step}.<n>]`. Prefer playbook edits; use
   skills/scripts only for a workflow that recurs across tasks. Do not re-propose an edit the
   history shows was rejected unless you have new evidence.
4. Write ./edits.json: a list of objects
   {{"id": "E{step}.<n>", "type": ..., "file": ..., "summary": ..., "rationale": ...,
     "predicts_fix": [task ids], "predicts_no_effect": [task ids], "evidence": [task ids]}}
   and ./lessons.md (critic lines + lessons).

## Rules
- No task-specific content in the harness: never name a task, a file name from a task, or a
  data value. Guidance must transfer to unseen tasks from other occupations.
- Do not touch anything outside this directory; do not look for benchmark data or rubrics.
"""


def _details(ad, run_dir: str) -> dict | None:
    task, label = ad._task_and_label(Path(run_dir))
    reporting, own = ad._details_candidates(task, label)
    for p in (reporting, own):
        if p is not None and p.is_file():
            got = ad._read_details(p)
            if got:
                return got
    return None


def _verdicts_md(details: dict | None) -> str:
    if not details:
        return "(no verdicts: judge failed or no output)"
    out = []
    for rb in details.get("rubrics") or []:
        res = rb.get("result") or {}
        ok = res.get("criteria_passed") == res.get("criteria_count")
        out.append(f"## [{'PASS' if ok else 'FAIL'}] weight {rb.get('weight')}: "
                   f"{rb.get('rubric', '')[:400]}")
        for c in res.get("criteria") or res.get("criteria_results") or []:
            mark = "PASS" if c.get("passed") else "FAIL"
            out.append(f"- {mark}: {str(c.get('criterion', ''))[:300]} -- "
                       f"{str(c.get('reasoning', ''))[:400]}")
    return "\n".join(out)


def _paired(cur: dict, cand: dict) -> list[float]:
    return [cand[t] - cur[t] for t in cur if cur.get(t) is not None and cand.get(t) is not None]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=6)
    ap.add_argument("--batch", type=int, default=6, help="learning tasks per step")
    ap.add_argument("--k", type=int, default=2, help="rollouts per learning task")
    ap.add_argument("--val", type=int, default=12, help="search-validation tasks (from train)")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--verifier", default="gold", choices=["gold"])
    ap.add_argument("--work", default=str(C.RESULTS / "rsi"))
    ap.add_argument("--skip-test", action="store_true")
    ap.add_argument("--test-file", default="", help="JSON with a `tasks` list; default: full test split")
    ap.add_argument("--no-gate", action="store_true",
                    help="budget pilot: accept any valid edit without search-validation (use --val 0); "
                         "the paired test comparison is then the only check")
    a = ap.parse_args()

    work = C.user_path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    state_p = work / "state.json"
    rng = random.Random(a.seed)
    train = C.split("train")
    shuffled = sorted(train)
    rng.shuffle(shuffled)
    V, L = sorted(shuffled[: a.val]), sorted(shuffled[a.val:])
    ad = C.adapter()

    if state_p.exists():
        S = json.loads(state_p.read_text())
    else:
        C.clean_copy(C.base_harness(), work / "h000")
        if a.no_gate:
            S = {"L": L, "V": [], "floor": None, "noise_sd": None, "cur": "h000", "cur_V": {},
                 "last_L": {}, "step": 0, "accepted": 0, "history": [], "no_gate": True}
            state_p.write_text(json.dumps(S, indent=1))
    if not state_p.exists():
        r1 = C.evaluate("rsi", "base_V1", work / "h000", V, a.workers)
        r2 = C.evaluate("rsi", "base_V2", work / "h000", V, a.workers)
        diffs = _paired(r1["scores"], r2["scores"])
        sd = st.pstdev(diffs) if len(diffs) > 1 else 0.1
        # noise floor of a paired mean difference on |V| tasks, one-sided ~80%
        floor = max(0.01, 0.84 * sd / math.sqrt(max(1, len(diffs))))
        cur_v = {t: (lambda xs: sum(xs) / len(xs) if xs else None)(
                     [x for x in (r1["scores"][t], r2["scores"][t]) if x is not None]) for t in V}
        S = {"L": L, "V": V, "floor": floor, "noise_sd": sd, "cur": "h000", "cur_V": cur_v,
             "last_L": {}, "step": 0, "accepted": 0, "history": []}
        state_p.write_text(json.dumps(S, indent=1))

    for step in range(S["step"] + 1, a.steps + 1):
        budget = 2 if step <= a.steps // 2 else 1
        cur_dir = work / S["cur"]
        # sample from the frontier: tasks not yet solved, unseen ones first
        pool = sorted(L, key=lambda t: (S["last_L"].get(t, -1.0) >= 0.95,
                                        S["last_L"].get(t, -1.0) >= 0, rng.random()))
        batch = sorted(pool[: a.batch])
        sd = work / f"step{step:02d}"
        shutil.rmtree(sd, ignore_errors=True)
        (sd / "evidence").mkdir(parents=True)
        jobs = [(t, i) for t in batch for i in range(a.k)]
        recs = []
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(a.workers) as ex:
            recs = list(ex.map(lambda ti: C.rollout(ad, "rsi", f"s{step}_r{ti[1]}", cur_dir,
                                                    ti[0]), jobs))
        for (t, i), r in zip(jobs, recs):
            ed = sd / "evidence" / t.replace("/", "__")
            ed.mkdir(exist_ok=True)
            (ed / f"rollout_{i}.score").write_text(str(r.get("score")))
            if r.get("run_dir"):
                (ed / f"rollout_{i}.verdicts.md").write_text(_verdicts_md(_details(ad, r["run_dir"])))
                (ed / f"rollout_{i}.trace.txt").write_text(C.trajectory_text(r["run_dir"], 40_000))
                files = [f"{p.relative_to(r['run_dir'])}\t{p.stat().st_size} bytes"
                         for p in sorted(Path(r["run_dir"]).rglob("*")) if p.is_file()]
                (ed / f"rollout_{i}.outputs.txt").write_text("\n".join(files) or "(none)")
        for t in batch:
            xs = [r["score"] for (tt, _), r in zip(jobs, recs) if tt == t and r.get("score") is not None]
            if xs:
                S["last_L"][t] = sum(xs) / len(xs)

        hist = ["# Edit history (newest last)"] + [
            f"- step {h['step']}: {h['outcome']} (paired gain {h.get('gain')}, floor "
            f"{round(S['floor'], 4) if S.get('floor') is not None else 'n/a'}). Edits: " + "; ".join(
                f"{e.get('id')} {e.get('type')}: {e.get('summary')}" for e in h.get("edits", []))
            for h in S["history"]]
        (sd / "edit_history.md").write_text("\n".join(hist))
        C.clean_copy(cur_dir, sd / "candidate")
        types = "\n".join(f"   - {k}: {v}" for k, v in EDIT_TYPES.items())
        try:
            C.improver_session(CURATOR_PROMPT.format(budget=budget, types=types, step=step), sd,
                             log=sd / "curator_session.json")
        except Exception as e:
            S["history"].append({"step": step, "outcome": f"curator failed: {e}", "edits": []})
            S["step"] = step
            state_p.write_text(json.dumps(S, indent=1))
            continue
        try:
            edits = json.loads((sd / "edits.json").read_text())
        except (OSError, json.JSONDecodeError):
            edits = []
        errs = C.validate_dir(sd / "candidate")
        rec = {"step": step, "batch": batch, "edits": edits, "budget": budget}
        if errs or not edits:
            rec["outcome"] = "invalid" if errs else "no edit"
            rec["errors"] = errs[:5]
        else:
            name = f"h{step:03d}"
            C.clean_copy(sd / "candidate", work / name)
            if a.no_gate:
                rec.update({"candidate": name, "outcome": "accepted (no gate)"})
                S["cur"] = name
                S["accepted"] += 1
                res = None
        if not (errs or not edits) and not a.no_gate:
            res = C.evaluate("rsi", f"gate_{name}", work / name, V, a.workers)
            diffs = _paired(S["cur_V"], res["scores"])
            gain = sum(diffs) / len(diffs) if diffs else None
            regress = sum(1 for d in diffs if d < -0.25)
            cur_turns = [r.get("turns") or 0 for r in recs]
            cand_turns = [r.get("turns") or 0 for r in res["records"]]
            turns_up = (sum(cand_turns) / max(1, len(cand_turns))) > 1.25 * (
                sum(cur_turns) / max(1, len(cur_turns)))
            need = S["floor"] * (2 if turns_up else 1)
            ok = gain is not None and gain >= need and regress <= 1
            rec.update({"candidate": name, "gain": None if gain is None else round(gain, 4),
                        "regressions": regress, "turns_up": turns_up, "need": round(need, 4),
                        "outcome": "accepted" if ok else "rejected"})
            if ok:
                S["cur"], S["cur_V"] = name, res["scores"]
                S["accepted"] += 1
        S["history"].append(rec)
        with (work / "knowledge_store.jsonl").open("a") as fh:
            for e in edits:
                fh.write(json.dumps({**e, "step": step, "outcome": rec["outcome"],
                                     "gain": rec.get("gain")}) + "\n")
        S["step"] = step
        state_p.write_text(json.dumps(S, indent=1))
        print(f"step {step}: {rec['outcome']} gain={rec.get('gain')} need={rec.get('need')}",
              flush=True)

    print(f"RSI final harness: {S['cur']} ({S['accepted']} accepted edits)", flush=True)
    if not a.skip_test:
        tests = (json.loads(C.user_path(a.test_file).read_text())["tasks"] if a.test_file
                 else C.split("test"))
        res = C.evaluate("rsi", f"final_{S['cur']}_test", work / S["cur"], tests, a.workers)
        (work / "test_scores.json").write_text(json.dumps(
            {"harness": S["cur"], "mean": res["mean"], "n_ok": res["n_ok"],
             "scores": res["scores"]}, indent=1))
        print(f"RSI test mean: {res['mean']}", flush=True)


if __name__ == "__main__":
    main()
