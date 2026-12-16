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


def test_all_job_args_pass_runner_rules():
    allow, arg_re = runner_rules()
    for j in json.loads((LAB / "queue" / "jobs.json").read_text())["jobs"]:
        assert j["cmd"] in allow and (LAB / allow[j["cmd"]]).is_file(), j["id"]
        for x in j["args"]:
            assert arg_re.match(x) and not x.startswith(("/", "~")) and ".." not in x.split("/"), (j["id"], x)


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


def _arms():
    sys.path.insert(0, str(LAB / "appworld_lab"))
    import arms
    return arms


def test_playbook_edits_respect_scope():
    arms = _arms()
    pb = {"rules": [], "sections": []}
    edits = [{"op": "ADD", "text": "a"}, {"op": "ADD", "text": "b"},
             {"op": "ADD_SECTION", "title": "T", "body": "x"}, {"op": "ADD", "text": "c"}]
    narrow, done = arms.apply_edits(pb, edits, 1, "narrow")
    assert [b["text"] for b in narrow["rules"]] == ["a"] and len(done) == 1
    wide, done = arms.apply_edits(pb, edits, 1, "wide")
    assert len(wide["rules"]) == 2 and wide["sections"][0]["title"] == "T" and len(done) == 3
    mod, _ = arms.apply_edits(wide, [{"op": "MODIFY", "id": "E1.1", "text": "A"}, {"op": "RETIRE", "id": "E1.2"}], 2, "wide")
    assert [b["text"] for b in mod["rules"]] == ["A"]
    assert pb == {"rules": [], "sections": []}, "apply_edits must not mutate its input"
    assert "[E1.1] A" in arms.render(mod)


def test_arms_cli_lists_every_arm():
    out = subprocess.run([sys.executable, str(LAB / "appworld_lab" / "arms.py"), "-h"],
                         capture_output=True, text=True, check=True).stdout
    for a in ("a1", "a2", "a3", "a5", "a6", "a8", "a9", "a11", "a12"):
        assert a in out, a


def test_tau2_dry_args_never_leave_the_proxy():
    import os
    sys.path.insert(0, str(LAB / "appworld_lab"))
    import tau2env
    os.environ["LAB_DRY_RUN"] = "1"
    try:
        for role in ("agent", "user"):
            model, args = tau2env._llm_args(role)
            assert model.startswith("openai/") and args["api_base"].endswith("/v1") and "mock_response" in args
    finally:
        del os.environ["LAB_DRY_RUN"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
