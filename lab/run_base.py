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
ap.add_argument("--tasks-file", default="", help="JSON with a `tasks` list")
ap.add_argument("--first", type=int, default=0, help="only the first N tasks")
ap.add_argument("--workers", type=int, default=3)
ap.add_argument("--harness", default="", help="harness dir to evaluate (default: the plain base harness)")
ap.add_argument("--arm", default="base")
a = ap.parse_args()
tasks = (a.tasks.split(",") if a.tasks else
         json.load(open(C.user_path(a.tasks_file)))["tasks"] if a.tasks_file else C.split(a.split))
if a.first:
    tasks = tasks[: a.first]
d = C.RESULTS / "base"; d.mkdir(exist_ok=True)
h = C.user_path(a.harness) if a.harness else C.clean_copy(C.base_harness(), d / "harness")
res = C.evaluate(a.arm, a.tag, h, tasks, a.workers)
(d / f"{a.tag}.json").write_text(json.dumps({k: res[k] for k in ("mean", "n_ok", "scores")}, indent=1))
print(json.dumps({k: res[k] for k in ("mean", "n_ok")}), flush=True)
