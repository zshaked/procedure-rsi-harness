"""tau2-bench environment for the arms (used by A6 with --env tau2).

Two halves:
  Tau2Env       imported by arms.py (AppWorld venv). Same interface as AppWorldEnv: tasks(split),
                dev_tasks(n, seed), instruction(task), run(jobs). It hands jobs to the worker
                below in a subprocess under $TAU2_PYTHON (the tau2-bench venv's python).
  worker main   runs under tau2's venv: injects the harness by extending
                tau2.agent.llm_agent.AGENT_INSTRUCTION, runs each (task, seed) with
                run_single_task, grades with tau2's own evaluator (DB + action checks), and
                writes one record per run.

Models go through the lab proxy (LAB_PROXY_URL) via litellm's OpenAI-compatible route:
agent LAB_AGENT_MODEL (GLM-5.3), user simulator LAB_USER_MODEL (default the DeepSeek flash model).
Dry run (LAB_DRY_RUN=1): litellm mock_response, the agent says goodbye and the user stops; no calls.
Records: $LAB_RUNS_DIR/tau2/runs.jsonl (resumable; outside the repo).

    TAU2_PYTHON=~/tau2-bench/.venv/bin/python python lab/appworld_lab/arms.py a6 --env tau2 --dry-run
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOMAIN = os.environ.get("TAU2_DOMAIN", "airline")


class Tau2Env:
    name = "tau2"

    def __init__(self, a):
        self.a = a
        self.py = os.environ.get("TAU2_PYTHON", "")
        if not self.py or not Path(self.py).exists():
            raise SystemExit("set TAU2_PYTHON to the tau2-bench venv's python (see lab/README.md)")
        self._meta = None

    def _load_meta(self):
        if self._meta is None:
            out = subprocess.run([self.py, str(Path(__file__)), "meta", DOMAIN], capture_output=True, text=True,
                                 check=True).stdout
            self._meta = json.loads(out.strip().splitlines()[-1])
        return self._meta

    benchmark = f"tau2-{DOMAIN}"  # the value run records carry; the log is shared across domains

    def tasks(self, split: str) -> list[str]:
        m = self._load_meta()
        return sorted(m["splits"]["train" if split == "train" else "test"])

    def dev_tasks(self, n: int, seed: int = 0) -> list[str]:
        ids = self.tasks("dev")
        return sorted(random.Random(seed).sample(ids, n)) if n and n < len(ids) else ids

    def instruction(self, task: str) -> str:
        return self._load_meta()["instructions"].get(task, "")

    def run(self, jobs: list[dict]) -> list[dict]:
        import aw
        runs_dir = aw.agent.RUNS  # follows --dry-run's redirect
        log = runs_dir / "tau2" / "runs.jsonl"
        done = {}
        for l in log.read_text().splitlines() if log.is_file() else []:
            r = json.loads(l)
            if not str(r.get("error") or "").startswith("budget stop"):
                done[(r["tag"], r["task"], r["seed"], r["harness"])] = r
        out, todo = [], []
        for j in jobs:
            hv = aw.agent.harness_version(j.get("harness"))
            k = (j["tag"], j["task"], j["seed"], hv)
            if k in done:
                out.append(done[k])
            else:
                todo.append({**j, "harness_version": hv, "harness_text": aw.harness_text(j.get("harness"))})
        if todo:
            spec = runs_dir / "tau2" / f"jobs_{os.getpid()}_{int(time.time())}.json"
            spec.parent.mkdir(parents=True, exist_ok=True)
            spec.write_text(json.dumps({"jobs": todo, "workers": self.a.workers, "domain": DOMAIN,
                                        "max_steps": self.a.max_steps * 2, "log": str(log)}))
            s0 = aw.llm.spend()
            subprocess.run([self.py, str(Path(__file__)), "work", str(spec)], check=True)
            s1 = aw.llm.spend()
            keys = {(j["tag"], j["task"], j["seed"], j["harness_version"]) for j in todo}
            new = [r for r in map(json.loads, log.read_text().splitlines())
                   if (r["tag"], r["task"], r["seed"], r["harness"]) in keys]
            # litellm cannot price these models: charge each new run the batch's proxy-ledger average
            per = ((s1 - s0) / len(new)) if (new and s0 is not None and s1 is not None) else 0.0
            out += [dict(r, cost_usage=per, cost_source="proxy_batch_avg") for r in new]
            spec.unlink(missing_ok=True)
        return out


# ------------------------------------------------------------------- worker (tau2-bench venv)
def _llm_args(role: str) -> tuple[str, dict]:
    proxy = os.environ.get("LAB_PROXY_URL", "http://127.0.0.1:8766")
    model = (os.environ.get("LAB_AGENT_MODEL", "z-ai/glm-5.3") if role == "agent"
             else os.environ.get("LAB_USER_MODEL", "deepseek/deepseek-v4.1-flash"))
    args = {"api_base": f"{proxy}/v1", "api_key": "lab-proxy"}
    if os.environ.get("LAB_DRY_RUN"):
        args["mock_response"] = "Thank you, goodbye." if role == "agent" else "###STOP###"
    return f"openai/{model}", args


def _meta(domain: str):
    from tau2.registry import registry
    tasks = registry.get_tasks_loader(domain)()
    splits = (registry.get_task_splits_loader(domain) or (lambda: {"test": [t.id for t in tasks]}))()
    print(json.dumps({"splits": {"train": splits.get("train", []), "test": splits.get("test", [])},
                      "instructions": {t.id: str(t.user_scenario)[:2000] for t in tasks}}))


def _spend():
    import urllib.request
    try:
        with urllib.request.urlopen(os.environ.get("LAB_PROXY_URL", "http://127.0.0.1:8766") + "/lab/spend",
                                    timeout=10) as r:
            return float(json.loads(r.read()).get("spent_usd", 0))
    except Exception:  # noqa: BLE001
        return None


def _work(spec_path: str):
    import fcntl
    from concurrent.futures import ThreadPoolExecutor

    import tau2.agent.llm_agent as la
    from tau2.data_model.simulation import TextRunConfig
    from tau2.evaluator.evaluator import EvaluationType
    from tau2.registry import registry
    from tau2.runner.batch import run_single_task

    # tau2's own graders (semantic communicate checks, NL assertions) call OpenAI models directly.
    # Route them through the lab proxy to LAB_JUDGE_MODEL instead (a deviation from the official
    # grader, recorded in each record as grader_judge), and point any stray OpenAI call at the
    # proxy, which refuses models outside its allowlist.
    import tau2.evaluator.evaluator_communicate as ec
    import tau2.evaluator.evaluator_nl_assertions as en
    from tau2.utils.llm_utils import generate as _generate
    proxy = os.environ.get("LAB_PROXY_URL", "http://127.0.0.1:8766")
    os.environ["OPENAI_API_BASE"] = os.environ["OPENAI_BASE_URL"] = f"{proxy}/v1"
    os.environ.setdefault("OPENAI_API_KEY", "lab-proxy")
    judge = os.environ.get("LAB_JUDGE_MODEL", "deepseek/deepseek-v4.1-flash")

    def judged(*args, model=None, messages=None, call_name=None, **_kw):
        kw = {"api_base": f"{proxy}/v1", "api_key": "lab-proxy"}
        if os.environ.get("LAB_DRY_RUN"):
            kw["mock_response"] = ('{"results": []}' if call_name == "nl_assertions_eval"
                                   else '{"met": false, "reasoning": "dry run"}')
        return _generate(model=f"openai/{judge}", messages=messages, call_name=call_name, **kw)

    ec.generate = en.generate = judged

    spec = json.loads(Path(spec_path).read_text())
    tasks = {t.id: t for t in registry.get_tasks_loader(spec["domain"])()}
    base_instr = la.AGENT_INSTRUCTION
    log = Path(spec["log"])
    traj_dir = log.parent / "traj"
    traj_dir.mkdir(parents=True, exist_ok=True)
    dry = bool(os.environ.get("LAB_DRY_RUN"))
    budget = float(os.environ.get("LAB_BUDGET_USD", "30")) - float(os.environ.get("LAB_BUDGET_RESERVE_USD", "0.25"))

    def one(j):
        task = tasks[j["task"]]
        err, sim = None, None
        s = None if dry else _spend()
        if s is not None and s >= budget:
            err = f"budget stop: spend {s:.2f} >= {budget:.2f}"
        else:
            am, aa = _llm_args("agent")
            um, ua = _llm_args("user")
            cfg = TextRunConfig(domain=spec["domain"], agent="llm_agent", user="user_simulator", llm_agent=am,
                                llm_args_agent=aa, llm_user=um, llm_args_user=ua, max_steps=spec["max_steps"],
                                max_errors=10, seed=j["seed"])
            t0 = time.time()
            try:
                sim = run_single_task(cfg, task, seed=j["seed"], evaluation_type=EvaluationType.ALL)
            except Exception as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {str(e)[:300]}"
        ri = sim.reward_info if sim else None
        tests = []
        if ri:
            if ri.db_check is not None:
                tests.append({"requirement": "database state matches the goal", "label": "db",
                              "passed": bool(ri.db_check.db_match)})
            for c in ri.action_checks or []:
                tests.append({"requirement": f"calls {c.action.name}", "label": "action", "passed": bool(c.action_match)})
        steps = []
        for i, m in enumerate((sim.messages or []) if sim else []):
            calls = getattr(m, "tool_calls", None) or []
            code = (m.content or "") + "".join(f"\n{c.name}({json.dumps(c.arguments)[:400]})" for c in calls) \
                if m.role == "assistant" else ""
            steps.append({"step": i, "role": m.role, "code": code,
                          "output": "" if m.role == "assistant" else (m.content or "")[:2000]})
        tp = traj_dir / f"{j['tag']}__{j['task']}__s{j['seed']}__{j['harness_version']}.jsonl".replace("/", "_")
        tp.write_text("".join(json.dumps(s_) + "\n" for s_ in steps))
        reward = float(ri.reward) if ri else 0.0
        rec = {"benchmark": f"tau2-{spec['domain']}", "task": j["task"], "tag": j["tag"], "seed": j["seed"],
               "arm": j.get("arm"), "parent_version": j.get("parent"), "edit_diff": j.get("diff"),
               "instruction": str(task.user_scenario)[:2000], "synthetic": False,
               "model": "dry-run" if dry else os.environ.get("LAB_AGENT_MODEL", "z-ai/glm-5.3"),
               "harness": j["harness_version"], "steps": len(steps), "success": reward >= 1.0,
               "pass_count": sum(t["passed"] for t in tests), "num_tests": len(tests), "tests": tests,
               "cost_usage": float((sim.agent_cost or 0) + (sim.user_cost or 0)) if sim else 0.0,
               "termination": str(sim.termination_reason) if sim else None, "grader_judge": judge, "error": err,
               "trajectory": str(tp), "t": time.time(), "score": reward}
        with log.open("a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.write(json.dumps(rec) + "\n")
        return rec

    by_h = {}
    for j in spec["jobs"]:
        by_h.setdefault(j["harness_text"], []).append(j)
    for text, jobs in by_h.items():  # AGENT_INSTRUCTION is module-global: one harness at a time
        la.AGENT_INSTRUCTION = base_instr + (f"\n\n# Additional guidance\n{text}\n" if text else "")
        with ThreadPoolExecutor(max(1, spec["workers"])) as ex:
            list(ex.map(one, jobs))
    la.AGENT_INSTRUCTION = base_instr


if __name__ == "__main__":
    if sys.argv[1] == "meta":
        _meta(sys.argv[2])
    elif sys.argv[1] == "work":
        _work(sys.argv[2])
