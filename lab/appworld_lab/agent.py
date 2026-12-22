"""Plain code-acting agent for AppWorld, with an optional harness (extra always-on guidance).

Each turn the model writes one ```python block; AppWorld executes it and returns the output.
The task ends when the code calls apis.supervisor.complete_task(...) or after --max-steps.
A "harness" is a directory with guidance.md (and optionally more files later); the plain
agent uses none. Every run is graded by AppWorld's own tests and appended to the run log.

Runs on AppWorld's own venv (APPWORLD_ROOT holds its data, outside this public repo).
AppWorld data and anything derived from it (trajectories) must not be published unencrypted,
so outputs go to LAB_RUNS_DIR (default ~/lab_runs), never into the repo.

    LAB_DRY_RUN=1 python lab/appworld_lab/agent.py --tasks 50e1ac9_1 --tag dry   # no paid calls
    python lab/appworld_lab/agent.py --split dev --first 3 --tag aw_plain_dev3
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baseline  # noqa: E402
import llm  # noqa: E402

RUNS = Path(os.environ.get("LAB_RUNS_DIR", Path.home() / "lab_runs"))

SYSTEM = """You are an AI assistant who completes tasks for a person (your supervisor) by operating
their apps through Python code. You act in a Python REPL where the variable `apis` gives access
to every app's API.

Work in small steps. In each reply, write exactly one ```python code block, then stop and wait: you
will see what it prints. Never write the output yourself. Useful calls:
- apis.api_docs.show_app_descriptions()
- apis.api_docs.show_api_descriptions(app_name="...")
- apis.api_docs.show_api_doc(app_name="...", api_name="...")
- apis.supervisor.show_account_passwords() and apis.supervisor.show_profile() for credentials
  and personal details; log in to an app with its login API before using its other APIs.

Always look up an API's documentation before calling it. Check results before moving on; many
APIs are paginated. Do not guess values you can look up. When the task is done, call
apis.supervisor.complete_task(answer=...) with the answer if the task asks a question, or
apis.supervisor.complete_task() if it does not."""


def harness_text(h: str | None) -> str:
    if not h:
        return ""
    p = Path(h) / "guidance.md"
    return p.read_text() if p.is_file() else ""


def harness_version(h: str | None) -> str:
    if not h:
        return "plain"
    txt = "\n".join(f"{p.relative_to(h)}\n{p.read_text()}" for p in sorted(Path(h).rglob("*.md")))
    return hashlib.sha256(txt.encode()).hexdigest()[:12]


def code_of(text: str) -> str | None:
    """The FIRST python block: anything after it is the model imagining outputs."""
    m = re.search(r"```(?:python|py)\s*\n(.*?)```", text, re.S)
    return m.group(1) if m else None


AGENT_TEMP = float(os.environ["LAB_AGENT_TEMPERATURE"]) if os.environ.get("LAB_AGENT_TEMPERATURE") else None
STOP = ["```output", "Output:\n```"]  # the model must not write the REPL's output itself


def run_task(task_id: str, *, tag: str, harness: str | None, max_steps: int = 40, seed: int = 100,
             arm: str = "plain", parent: str | None = None, edit_diff: str | None = None,
             instruction_override: str | None = None, check_code: str | None = None,
             parallel: bool = False, contract: str | None = None,
             obs_char_limit: int | None = None) -> dict:
    """Run and grade one task. With check_code (synthetic tasks, A8) the grade is that check:
    code run in the same world after the agent finishes, printing CHECK PASS or CHECK FAIL."""
    from appworld import AppWorld  # imported late so --help works without AppWorld
    # contract=None keeps the archived loop below untouched; a named contract (baseline.py) is opt-in
    bc = baseline.get(contract, obs_char_limit) if contract else None
    if obs_char_limit is not None and not bc:
        raise ValueError("obs_char_limit needs a named contract")
    if bc and (instruction_override or check_code):
        # the override changes only the prompt text: the supervisor and the grader stay on the stored task
        raise ValueError("a baseline contract cannot be combined with instruction_override or check_code")
    hv = harness_version(harness)
    # unique per execution: repeats of the same (tag, task, seed, harness) never share an output
    # folder or an AppWorld experiment (concurrent copies once overwrote each other's files)
    run_id = uuid.uuid4().hex[:10]
    out_dir = RUNS / "appworld" / tag / task_id / f"s{seed}_{hv}" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    traj = out_dir / "trajectory.jsonl"
    traj.write_text("")
    t0, toks_in, toks_out, cost, steps, err = time.time(), 0, 0, 0.0, 0, None
    spend0 = None if parallel else llm.spend()
    with AppWorld(task_id=task_id, experiment_name=f"lab_{tag}_s{seed}_{hv}_{run_id}", random_seed=seed) as world:
        sup = world.task.supervisor
        guide = harness_text(harness)
        system = (bc.system if bc else SYSTEM) + (f"\n\n# Additional guidance\n{guide}" if guide else "")
        instruction = instruction_override or world.task.instruction
        user = (f"Supervisor: {sup.first_name} {sup.last_name} ({sup.email}, {sup.phone_number})\n"
                f"Task: {instruction}")
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            for steps in range(1, max_steps + 1):
                r = llm.chat(msgs, stop=list(bc.stop) if bc else STOP, temperature=AGENT_TEMP, dry_reply=None if steps < 2 else
                             "```python\napis.supervisor.complete_task()\n```")
                toks_in += r["prompt_tokens"]
                toks_out += r["completion_tokens"]
                cost += r["cost"]
                status = None
                if bc:
                    act = bc.parse_action(r["text"])
                    code, status = act.code, act.status
                    obs = bc.clip(str(world.execute(code) if code is not None else bc.format_feedback(act)))
                else:
                    code = code_of(r["text"])
                    obs = (world.execute(code) if code else
                           "No ```python block found. Reply with exactly one python code block.")
                    obs = str(obs)
                    if len(obs) > 6000:
                        obs = obs[:6000] + f"\n...[truncated {len(obs) - 6000} chars]"
                with traj.open("a") as fh:
                    fh.write(json.dumps({"step": steps, "reply": r["text"], "code": code,
                                         "output": obs, **({"action_status": status} if bc else {}),
                                         "tokens_in": r["prompt_tokens"],
                                         "tokens_out": r["completion_tokens"], "cost": r["cost"]}) + "\n")
                msgs += [{"role": "assistant", "content": r["text"]},
                         {"role": "user", "content": f"Output:\n```\n{obs}\n```"}]
                if world.task_completed():
                    break
        except llm.BudgetStop as e:
            err = f"budget stop: {e}"
        except Exception as e:  # recorded, never silently a zero
            err = f"{type(e).__name__}: {str(e)[:300]}"
        if check_code:
            out = str(world.execute(check_code))
            ok = "CHECK PASS" in out
            ev = {"success": ok, "pass_count": int(ok), "num_tests": 1,
                  "passes" if ok else "failures": [{"requirement": "synthetic executable check",
                                                    "label": "synthetic"}]}
        else:
            tracker = world.evaluate()
            ev = tracker.to_dict()  # keep requirement and label only; `trace` quotes ground truth
            ev["pass_count"], ev["num_tests"] = tracker.pass_count, tracker.total_count
    spend1 = None if parallel else llm.spend()
    rec = {"benchmark": "appworld", "task": task_id, "tag": tag, "seed": seed, "arm": arm,
           "parent_version": parent, "edit_diff": edit_diff, "instruction": instruction,
           "synthetic": bool(check_code),
           "model": "dry-run" if llm.dry() else (f"local:{llm.LOCAL_MODEL}" if llm.local() else llm.MODEL),
           "temperature": AGENT_TEMP, "harness": hv, "max_steps": max_steps,
           "contract": bc.identity() if bc else None,
           "harness_dir": harness, "completed": bool(steps and not err), "steps": steps,
           "success": bool(ev.get("success")), "pass_count": ev.get("pass_count"),
           "num_tests": ev.get("num_tests"),
           "tests": [{"requirement": str(t.get("requirement", ""))[:300], "label": t.get("label"),
                      "passed": ok} for ok, key in ((True, "passes"), (False, "failures"))
                     for t in ev.get(key, [])],
           "tokens_in": toks_in, "tokens_out": toks_out, "cost_usage": round(cost, 5),
           "cost_ledger": None if spend0 is None or spend1 is None else round(spend1 - spend0, 5),
           "secs": round(time.time() - t0, 1), "error": err, "trajectory": str(traj), "run_id": run_id,
           "t": time.strftime("%Y-%m-%dT%H:%M:%S")}
    rec["score"] = (rec["pass_count"] / rec["num_tests"]) if rec["num_tests"] else 0.0
    (out_dir / "result.json").write_text(json.dumps(rec, indent=1))
    log = RUNS / "appworld" / "runs.jsonl"
    with log.open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.write(json.dumps(rec) + "\n")
        fcntl.flock(fh, fcntl.LOCK_UN)
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--tasks", default="", help="comma list of task ids (overrides --split)")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--harness", default="", help="dir with guidance.md; default: plain agent")
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--seed", type=int, default=100)
    ap.add_argument("--contract", default="", help="baseline contract id (baseline.py); default: archived loop")
    ap.add_argument("--obs-char-limit", type=int, default=None, help="required with a non-legacy --contract")
    ap.add_argument("--max-usd", type=float, default=0.0, help="stop starting tasks past this spend")
    a = ap.parse_args()
    if a.tasks:
        tasks = a.tasks.split(",")
    else:
        from appworld import load_task_ids
        tasks = load_task_ids(a.split)
    if a.first:
        tasks = tasks[: a.first]
    total = 0.0
    for t in tasks:
        if a.max_usd and total >= a.max_usd:
            print(f"stopping: ${total:.2f} >= --max-usd {a.max_usd}", flush=True)
            break
        r = run_task(t, tag=a.tag, harness=a.harness or None, max_steps=a.max_steps, seed=a.seed,
                     contract=a.contract or None, obs_char_limit=a.obs_char_limit)
        total += r["cost_ledger"] if r["cost_ledger"] is not None else r["cost_usage"]
        print(f"{t}: success={r['success']} tests={r['pass_count']}/{r['num_tests']} steps={r['steps']} "
              f"tok={r['tokens_in']}/{r['tokens_out']} ${r['cost_ledger']} ({r['cost_usage']} by usage) "
              f"{r['secs']}s {r['error'] or ''}", flush=True)
        if r["error"] and r["error"].startswith("budget stop"):
            break


if __name__ == "__main__":
    main()
