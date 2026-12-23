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
    guard, fit = body.index("split_guard.train_only("), body.index('Scorer("learned"')
    assert guard < body.index("split_guard.assert_train_only(") < fit, "the judge must be fitted on guarded rows"
    assert re.search(r'Scorer\("learned", train_runs=train_runs', body)
    assert "judge_split_guard" in body, "the guard's counts must be recorded with the result"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
