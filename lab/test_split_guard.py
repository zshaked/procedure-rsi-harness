"""Offline regression check for the train-only guard (synthetic rows; no AppWorld, no model calls).

    python3 lab/test_split_guard.py
"""
import re
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent
sys.path.insert(0, str(LAB / "appworld_lab"))
import split_guard as G  # noqa: E402

TRAIN = ["t1_1", "t1_2", "t2_1"]
ROWS = [{"task": "t1_1", "score": 1.0}, {"task": "t1_2", "score": 0.0}, {"task": "d9_1", "score": 1.0},
        {"task": "t2_1", "score": 0.5}, {"task": "d9_2", "score": 0.0}, {"task": "synth:x", "score": 1.0, "synthetic": True},
        {"task": None, "score": 1.0}]


def test_evaluation_rows_never_pass():
    kept, rep = G.train_only(ROWS, TRAIN)
    assert [r["task"] for r in kept] == ["t1_1", "t1_2", "t2_1"]
    assert rep == {"rows_in": 7, "kept": 3, "dropped_not_train": 3, "dropped_excluded": 0, "dropped_synthetic": 1}
    G.assert_train_only(kept, TRAIN)


def test_mixed_log_is_caught_before_a_fit():
    try:
        G.assert_train_only(ROWS, TRAIN)
        raise SystemExit("mixed log reached a fit")
    except AssertionError as e:
        assert "3 rows" in str(e)


def test_exclusion_and_synthetic_switch():
    kept, rep = G.train_only(ROWS, TRAIN, exclude=["t1_2"], allow_synthetic=True)
    assert [r["task"] for r in kept] == ["t1_1", "t2_1", "synth:x"] and rep["dropped_excluded"] == 1
    assert rep["rows_in"] == rep["kept"] + rep["dropped_not_train"] + rep["dropped_excluded"] + rep["dropped_synthetic"]


def test_no_train_list_is_refused():
    try:
        G.train_only(ROWS, [])
        raise SystemExit("unfiltered pass-through")
    except ValueError:
        pass


def test_learned_judge_arm_filters_before_fitting():
    src = (LAB / "appworld_lab" / "arms.py").read_text()
    body = src[src.index("def arm_a6("):]
    body = body[: body.index("\ndef ", 10)]
    guard, fit = body.index("logged_train_runs(env, report=guard)"), body.index('Scorer("learned"')
    assert guard < body.index("split_guard.assert_train_only(") < fit, "the judge must be fitted on guarded rows"
    assert re.search(r'Scorer\("learned", train_runs=train_runs', body)
    assert "judge_split_guard" in body, "the guard's counts must be recorded with the result"


def _log(rows):
    import json
    import tempfile
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write("\n".join(json.dumps(r) for r in rows) + "\n")
    f.close()
    return Path(f.name)


LOG = [{"benchmark": "appworld", "task": "t1_1", "score": 1.0, "harness": "plain"},
       {"benchmark": "appworld", "task": "d9_1", "score": 1.0, "harness": "plain"},              # evaluation row
       {"benchmark": "appworld", "task": "d9_1", "score": 0.0, "harness": "h1", "parent_version": "plain", "edit_diff": "+x"},
       {"benchmark": "appworld", "task": "t1_2", "score": 0.5, "harness": "h1", "parent_version": "plain", "edit_diff": "+x"},
       {"benchmark": "appworld", "task": "t1_2", "score": 0.0, "harness": "plain"},
       {"benchmark": "tau2-airline", "task": "t1_1", "score": 0.0, "harness": "plain"},          # same id, other benchmark
       {"benchmark": "appworld", "task": "t2_1", "score": None, "harness": "plain"},
       {"benchmark": "appworld", "task": "t2_1", "score": 0.0, "harness": "plain", "error": "budget stop: cap"},
       {"benchmark": "appworld", "task": "synth:a", "score": 1.0, "harness": "plain", "synthetic": True}]


def test_loader_requires_an_allowlist_and_filters_before_anything_else():
    import worldmodel as W
    path = _log(LOG)
    try:
        W.load_runs(path)
        raise SystemExit("load_runs ran without an allowlist")
    except TypeError:
        pass
    for bad in ([], None, "t1_1"):
        try:
            W.load_runs(path, allowed_tasks=bad)
            raise SystemExit(f"load_runs accepted allowlist {bad!r}")
        except ValueError:
            pass
    rep = {}
    rows = W.load_runs(path, allowed_tasks=TRAIN, report=rep)
    assert [(r["benchmark"], r["task"]) for r in rows] == [("appworld", "t1_1"), ("appworld", "t1_2"), ("appworld", "t1_2")]
    assert rep["dropped_not_train"] == 2 and rep["dropped_other_benchmark"] == 1 and rep["kept"] == 3
    assert rep["dropped_synthetic"] == 1
    assert len(W.load_runs(path, allowed_tasks=TRAIN, include_synthetic=True)) == 4
    # the parent mean and the pairs are built from filtered rows only
    pairs = W.build_pairs(rows)
    assert [p["task"] for p in pairs] == ["t1_2"] and pairs[0]["delta"] == 0.5
    # the same id under another benchmark is a different task
    tau = W.load_runs(path, allowed_tasks=TRAIN, benchmark="tau2-airline")
    assert [(r["benchmark"], r["task"]) for r in tau] == [("tau2-airline", "t1_1")]
    everything = W.load_runs(path, allowed_tasks=W.ALL_SPLITS)
    assert len(everything) == 5, "the explicit opt-out keeps every scored real row of the benchmark"


def test_synthetic_parent_cannot_move_a_real_parent_mean():
    """A synthetic run is logged under its base task id. It must not reach parent means,
    instructions, or the learned judge's training rows."""
    import worldmodel as W
    real = [{"benchmark": "appworld", "task": "t1_1", "score": 1.0, "harness": "plain", "instruction": "real", "trajectory": "x"},
            {"benchmark": "appworld", "task": "t1_1", "score": 0.75, "harness": "h1", "parent_version": "plain",
             "edit_diff": "+x", "instruction": "real", "trajectory": "x"}]
    synth = {"benchmark": "appworld", "task": "t1_1", "score": 0.0, "harness": "plain", "instruction": "made up",
             "synthetic": True, "trajectory": "x"}
    clean = W.build_pairs(W.load_runs(_log(real), allowed_tasks=TRAIN))
    mixed_rows = W.load_runs(_log([synth] + real), allowed_tasks=TRAIN)
    mixed = W.build_pairs(mixed_rows)
    assert len(clean) == len(mixed) == 1
    assert clean[0]["delta"] == mixed[0]["delta"] == -0.25, "a synthetic parent changed a real delta"
    assert mixed[0]["instruction"] == "real"
    assert all(not r.get("synthetic") for r in mixed_rows), "synthetic rows reached a training consumer"
    # the unguarded behaviour, to show the fixture really bites: +0.25 and the wrong instruction
    leaky = W.build_pairs(W.load_runs(_log([synth] + real), allowed_tasks=TRAIN, include_synthetic=True))
    assert leaky[0]["delta"] == 0.25 and leaky[0]["instruction"] == "made up"
    # the judge (a6) fits on logged_train_runs, which never asks for synthetic rows
    arms = (LAB / "appworld_lab" / "arms.py").read_text()
    helper = arms[arms.index("def logged_train_runs("): arms.index("class AppWorldEnv")]
    assert "include_synthetic" not in helper
    for f in (LAB / "appworld_lab").glob("*.py"):
        if f.name != "worldmodel.py":
            assert "include_synthetic=True" not in f.read_text(), f"{f.name} opts into synthetic rows"


def test_every_caller_names_its_allowlist():
    for f in sorted(LAB.rglob("*.py")):
        if f.name.startswith("test_"):
            continue
        src = f.read_text()
        for m in re.finditer(r"load_runs\(", src):
            if src[max(0, m.start() - 4): m.start()] == "def ":
                continue
            depth, i = 1, m.end()
            while depth:
                depth += {"(": 1, ")": -1}.get(src[i], 0)
                i += 1
            assert "allowed_tasks=" in src[m.end(): i], f"{f.name}: load_runs call without allowed_tasks"
    arms = (LAB / "appworld_lab" / "arms.py").read_text()
    assert arms.count("logged_train_runs(") >= 6 and 'allowed_tasks=env.tasks("train")' in arms
    assert "worldmodel.ALL_SPLITS" in (LAB / "appworld_lab" / "spread.py").read_text()
    uses = [f.name for f in (LAB / "appworld_lab").glob("*.py") if "ALL_SPLITS" in f.read_text()]
    assert sorted(uses) == ["spread.py", "worldmodel.py"], f"unfiltered opt-out used outside the diagnostic: {uses}"


def test_empty_run_list_does_not_fall_back_to_the_log():
    src = (LAB / "appworld_lab" / "rewards.py").read_text()
    assert "if runs is None:" in src and "runs or worldmodel.load_runs" not in src


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
