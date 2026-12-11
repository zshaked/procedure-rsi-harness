"""Plain-agent baseline: the unedited shell harness on a task list (test split by default).

    python lab/run_base.py --tag base_test_r1            # all 34 test tasks
    python lab/run_base.py --tag smoke --tasks statisticians/task1
"""
import argparse, json
import common as C

ap = argparse.ArgumentParser()
ap.add_argument("--tag", required=True)
ap.add_argument("--split", default="test")
ap.add_argument("--tasks", default="")
ap.add_argument("--workers", type=int, default=3)
a = ap.parse_args()
tasks = a.tasks.split(",") if a.tasks else C.split(a.split)
d = C.RESULTS / "base"; d.mkdir(exist_ok=True)
h = C.clean_copy(C.base_harness(), d / "harness")
res = C.evaluate("base", a.tag, h, tasks, a.workers)
(d / f"{a.tag}.json").write_text(json.dumps({k: res[k] for k in ("mean", "n_ok", "scores")}, indent=1))
print(json.dumps({k: res[k] for k in ("mean", "n_ok")}), flush=True)
