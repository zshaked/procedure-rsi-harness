"""Offline checks for the AppWorld data engine and its queue entry (no model calls, no AppWorld).

    python3 lab/test_appworld_engine.py
"""
import json
import re
import subprocess
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent


def runner_rules():
    src = (LAB / "queue_runner.py").read_text()
    allow = eval(re.search(r"ALLOW = (\{.*?\n\})", src, re.S).group(1))
    arg_re = re.compile(re.search(r'ARG_RE = re.compile\(r"(.*?)"\)', src).group(1))
    return allow, arg_re


def test_queue_entry():
    allow, arg_re = runner_rules()
    assert allow.get("variants") == "variants.py" and (LAB / "variants.py").is_file()
    jobs = json.loads((LAB / "queue" / "jobs.json").read_text())["jobs"]
    ids = [j["id"] for j in jobs]
    assert len(ids) == len(set(ids)), "duplicate job ids"
    j = next(j for j in jobs if j["id"] == "004-appworld-variants-pilot")
    assert j["cmd"] in allow and arg_re.match(j["id"])
    for x in j["args"]:
        assert arg_re.match(x) and not x.startswith(("/", "~")) and ".." not in x.split("/"), x


def test_pilot_plan_parses_queue_args():
    j = next(j for j in json.loads((LAB / "queue" / "jobs.json").read_text())["jobs"]
             if j["id"] == "004-appworld-variants-pilot")
    out = subprocess.run([sys.executable, str(LAB / "variants.py"), *j["args"], "--plan"],
                         capture_output=True, text=True, check=True).stdout
    plan = json.loads(out)
    assert plan["agent_runs"] == {"learn": 10, "base": 90, "variants": 1350}, plan
    assert plan["improver_calls"] == 20


def test_no_namespace_shadowing():
    # a lab/appworld/ directory would shadow the real package as a namespace package
    assert not (LAB / "appworld").exists()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
