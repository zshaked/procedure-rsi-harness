"""A8 synthetic tasks: new tasks with executable checks, generated from AppWorld train tasks' apps.

For each synthetic task the generator LLM sees one real train task (its instruction, its
supervisor's name and the list of its allowed apps) and writes:
  - a NEW instruction in the same world, using the same apps (not a paraphrase);
  - a Python check, run in the same world after the agent stops, that prints CHECK PASS or
    CHECK FAIL by inspecting app state through `apis` (it may log in with the supervisor's
    passwords, as the agent can).
A task is valid only if its check runs without an error and prints CHECK FAIL in a fresh world
(before anyone acts): a check that already passes tests nothing.

Generated tasks are cached under $LAB_RUNS_DIR/appworld/synth/ (AppWorld derivatives: never
commit them).
"""
from __future__ import annotations

import hashlib
import json
import random

import aw

GEN = """You write a NEW practice task for an AI agent that operates apps through Python code
(AppWorld: `apis.<app>.<api>(...)`; app logins come from `apis.supervisor.show_account_passwords()`).

A real task in this world, for reference (do not copy or paraphrase it):
  supervisor: {sup}
  apps available: {apps}
  instruction: {instruction}

Write a different task for the same supervisor using one or two of those apps, that needs 3-10
API calls, and whose success can be checked from app state afterwards. Then write a check: Python
code run in the same world after the agent stops, that logs in as needed, inspects state with
`apis`, and prints exactly "CHECK PASS" or "CHECK FAIL". The check must print CHECK FAIL if the
agent did nothing.

Reply with a ```json block: {{"instruction": "...", "check": "<python code>"}}"""

DRY_GEN = ('```json\n{"instruction": "Add a note titled dry-run-check to my notes app.", '
           '"check": "print(\\"CHECK FAIL\\")"}\n```')


def _validate(base_task: str, check: str, tag: str) -> tuple[bool, str]:
    from appworld import AppWorld
    try:
        with AppWorld(task_id=base_task, experiment_name=f"lab_synthcheck_{tag}") as w:
            out = str(w.execute(check))
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {str(e)[:200]}"
    if "Traceback" in out or "Execution failed" in out:
        return False, out[-300:]
    if "CHECK FAIL" not in out:
        return False, "check does not fail before the agent acts"
    return True, "ok"


def generate(pool: list[str], n: int, seed: int = 0) -> list[dict]:
    from appworld.task import Task
    cache_dir = aw.agent.RUNS / "appworld" / "synth"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = cache_dir / f"synth_s{seed}_n{n}_{aw.short_hash(','.join(pool))}.json"
    if cache.is_file():
        return json.loads(cache.read_text())
    rng = random.Random(seed)
    out, cost = [], 0.0
    for i in range(n):
        base = rng.choice(pool)
        t = Task.load(task_id=base)
        apps = [a for a in t.allowed_apps if a not in ("api_docs", "supervisor")]
        r = aw.llm.chat([{"role": "user", "content": GEN.format(
            sup=f"{t.supervisor.first_name} {t.supervisor.last_name}", apps=", ".join(apps),
            instruction=t.instruction)}], temperature=1.0, max_tokens=4000, dry_reply=DRY_GEN)
        cost += r["cost"]
        j = aw.json_block(r["text"]) or {}
        if not j.get("instruction") or not j.get("check"):
            out.append({"id": f"synth:{i}", "base_task": base, "valid": False, "why": "unparseable"})
            continue
        sid = "synth:" + hashlib.sha1(f"{base}|{j['instruction']}".encode()).hexdigest()[:10]
        ok, why = _validate(base, j["check"], sid.replace(":", "_"))
        out.append({"id": sid, "base_task": base, "instruction": j["instruction"], "check": j["check"],
                    "valid": ok, "why": why, "gen_cost": r["cost"]})
        print(f"  synth {i + 1}/{n}: {'valid' if ok else 'invalid'} ({why[:60]})", flush=True)
    cache.write_text(json.dumps(out, indent=1))
    return out
