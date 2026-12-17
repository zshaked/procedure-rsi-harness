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


def test_power_check_blocks_and_passes():
    import os
    import tempfile
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import power
    old = {k: os.environ.pop(k, None) for k in ("LAB_RUNS_DIR", "LAB_DRY_RUN", "LAB_LOCAL", "LAB_PREREG")}
    try:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "appworld").mkdir()
            rows = [{"tag": "n_r", "task": f"t{i}", "seed": 1, "harness": "plain", "model": "m", "temperature": 0,
                     "score": sc} for i in range(6) for sc in (0.5, 0.6)]
            rows.append({"tag": "n_r", "task": "t0", "seed": 1, "harness": "plain", "model": "other", "score": 0.0})
            (Path(d) / "appworld" / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            os.environ["LAB_RUNS_DIR"] = d
            pre = {"id": "x", "model": "m", "temperature": "0", "expected_effect": 0.1, "tasks": 30,
                   "seeds_per_task_per_arm": 1, "alpha": 0.05, "power": 0.8,
                   "noise_source": {"tag_prefixes": ["n_r"]}}
            r = power.check(pre)
            assert r["launch"] and abs(r["sigma_run"] - 0.0707) < 1e-3 and r["mde"] < 0.1, r
            assert not power.check({**pre, "expected_effect": 0.02})["launch"]          # MDE > effect
            assert not power.check({**pre, "noise_source": None})["launch"]             # no noise source
            assert not power.check({**pre, "temperature": "default"})["launch"]         # no matching runs
            assert not power.check(pre, model="other")["launch"]                         # launch model differs
            try:
                power.require(model="m", temperature="0")
                raise AssertionError("paid run without LAB_PREREG must be refused")
            except SystemExit as e:
                assert "REFUSED" in str(e)
            os.environ["LAB_DRY_RUN"] = "1"
            assert power.require() is None                                               # dry runs exempt
    finally:
        for k, v in old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def test_paid_jobs_have_prereg_or_zero_spend():
    root = Path(__file__).resolve().parent.parent
    for j in json.loads((root / "lab" / "queue" / "jobs.json").read_text())["jobs"]:
        if j.get("prereg"):
            pre = json.loads((root / j["prereg"]).read_text())
            assert pre["id"] == j["id"] and pre["alpha"] == 0.05 and pre["power"] == 0.8 and pre["noise_source"]


def test_calibration_exemption_is_narrow():
    import os
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import power
    ok, runs, _ = power.calibration_plan("edit6", ["--mode", "noise", "--noise-tasks", "10", "--repeats", "3"])
    assert ok and runs == 60
    assert not power.calibration_plan("edit6", ["--mode", "noise"])[0]                      # count not stated
    assert not power.calibration_plan("edit6", ["--mode", "edits", "--noise-tasks", "10", "--repeats", "3"])[0]
    assert not power.calibration_plan("variants", ["--mode", "noise", "--noise-tasks", "1", "--repeats", "1"])[0]
    old = {k: os.environ.pop(k, None) for k in ("LAB_DRY_RUN", "LAB_LOCAL", "LAB_PREREG", "LAB_CALIBRATION")}
    try:
        os.environ["LAB_CALIBRATION"] = "1"
        assert power.require(what="noise", calibration_runs=60) is None                  # calibration path
        try:
            power.require(what="edits")                                                   # flag alone is not enough
            raise AssertionError("LAB_CALIBRATION must not exempt non-calibration launches")
        except SystemExit as e:
            assert "REFUSED" in str(e)
    finally:
        for k, v in old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def test_shards_cover_jobs_once_and_pod_args_pass_runner_rules():
    sys.path.insert(0, str(Path(__file__).resolve().parent / "appworld_lab"))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import edit_test
    import power
    import queue_runner as qr
    jobs = [{"k": i} for i in range(37)]
    for n in (1, 2, 4, 5):
        got = sorted(x["k"] for i in range(n) for x in edit_test.shard(jobs, f"{i}/{n}"))
        assert got == list(range(37)), n
    for bad in ("4/4", "1/0", "-1/2"):
        try:
            edit_test.shard(jobs, bad)
            raise AssertionError(bad)
        except (SystemExit, ValueError):
            pass
    root = Path(__file__).resolve().parent.parent
    for j in json.loads((root / "lab" / "queue" / "jobs.json").read_text())["jobs"]:
        if j.get("shards"):
            assert j.get("calibration") and power.calibration_plan(j["cmd"], j["args"])[0], j["id"]
            for i in range(int(j["shards"])):
                assert not any(qr.bad_arg(x) for x in [*j["args"], "--shard", f"{i}/{j['shards']}"])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
