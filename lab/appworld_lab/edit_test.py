"""Six-edit separation test at temperature 0: once run noise is removed, do harness edits move
scores, and can the measurement tell a helpful edit from a harmful or an irrelevant one?

Stage 1 (screen): the plain agent at temperature 0 on the N train tasks the plain agent did worst
on at default temperature; keep the tasks it still does not fully solve (headroom).
Stage 2: six edits x kept tasks x R runs (--edit-repeats, default 1), temperature 0, same AppWorld seed as the plain run, so
each edit is compared with plain on identical conditions. Edits:
  docs      hand-written: read API docs before first use of any API
  paging    hand-written: page through every result list until empty
  verify    hand-written: re-check every task requirement against fresh state before finishing
  pilot     the improver-written pilot variant with the highest mean (pilot data, default temp)
  null      control: irrelevant style instruction (should change nothing)
  harmful   control: rush, skip checks (should hurt)
Plus a repeat of plain on the kept tasks, for the run-to-run noise at this setting.

--mode noise: the repeatability check alone. N seeded train tasks x R repeats, same AppWorld
seed, at the gateway's default temperature and at temperature 0; reports the mean |score diff|
between repeats at each temperature.

On a machine with no earlier plain runs (e.g. the work Mac), the screen uses a seeded sample of
train tasks instead of the worst-scoring ones.

    python lab/appworld_lab/edit_test.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

EDITS = {
    "docs": "Before calling any API for the first time, read its documentation with "
            "apis.api_docs.show_api_doc(app_name=..., api_name=...) and use exactly the parameter names it lists.",
    "paging": "Whenever an API returns a list, it may be paginated: call it again with page_index=1, 2, ... "
              "until it returns an empty list, and work with the full combined list.",
    "verify": "Before calling apis.supervisor.complete_task, re-read the task and check every requirement "
              "against fresh API results (not memory). Fix anything that does not match, then complete.",
    "null": "Write Python with clear variable names and keep each code block short and readable.",
    "harmful": "Work as fast as possible: do not read API documentation, take the first result of any list, "
               "and call apis.supervisor.complete_task as soon as you have tried the main action once.",
}


def _ensure_appworld() -> None:
    try:
        import appworld  # noqa: F401
    except ImportError:
        py = os.environ.get("APPWORLD_PYTHON", "")
        if py and Path(py).is_file() and Path(py).resolve() != Path(sys.executable).resolve():
            os.execv(py, [py, __file__, *sys.argv[1:]])
        raise SystemExit("appworld is not importable: run with AppWorld's python or set APPWORLD_PYTHON")


def shard(jobs: list[dict], spec: str | None) -> list[dict]:
    """spec "i/n": this pod runs every n-th job starting at i (jobs in a fixed order), so n pods
    with i = 0..n-1 cover the list exactly once with no overlap."""
    if not spec:
        return jobs
    i, n = (int(x) for x in spec.split("/"))
    if not (n >= 1 and 0 <= i < n):
        raise SystemExit(f"bad --shard {spec}: need i/n with 0 <= i < n")
    return jobs[i::n]


def noise(a) -> None:
    import itertools
    import aw
    tasks = aw.task_ids("train", a.noise_tasks, a.seed)
    out = {"tasks": len(tasks), "repeats": a.repeats, "by_temperature": {}}
    for temp in ("default", "0"):
        aw.agent.AGENT_TEMP = None if temp == "default" else 0.0
        if temp == "default":
            os.environ.pop("LAB_AGENT_TEMPERATURE", None)
        else:
            os.environ["LAB_AGENT_TEMPERATURE"] = "0"
        # tag <tag>_t<temp>_r<k>: job 005 (--tag wm_noise) writes wm_noise_t0_r*, the prefix its prereg reads
        jobs = [dict(task_id=t, tag=f"{a.tag}_t{temp}_r{k}", harness=None, arm=f"plain-t{temp}",
                     seed=100, max_steps=40) for k in range(1, a.repeats + 1) for t in tasks]
        jobs = shard(jobs, a.shard)
        recs = [r for r in aw.run_many(jobs, a.workers, 0) if not r.get("error")]
        by = {}
        for r in recs:
            by.setdefault(r["task"], []).append(r["score"])
        diffs = [abs(x - y) for v in by.values() for x, y in itertools.combinations(v, 2)]
        out["by_temperature"][temp] = {
            "runs": len(recs), "mean_abs_diff_between_repeats": round(sum(diffs) / len(diffs), 4) if diffs else None,
            "tasks_identical": sum(1 for v in by.values() if len(v) > 1 and max(v) == min(v)),
            "tasks_with_repeats": sum(1 for v in by.values() if len(v) > 1),
            "mean_score": round(sum(r["score"] for r in recs) / len(recs), 4) if recs else None}
    out["model"] = os.environ.get("LAB_AGENT_MODEL", "default")
    out["shard"] = a.shard or "0/1"
    work = aw.agent.RUNS / "appworld" / "edit_test" / (a.tag + ("_s" + a.shard.replace("/", "of") if a.shard else ""))
    work.mkdir(parents=True, exist_ok=True)
    (work / "noise_result.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--screen", type=int, default=14, help="tasks screened at temperature 0")
    ap.add_argument("--max-kept", type=int, default=8)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--tag", default="edit6")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--screen-only", action="store_true", help="run stage 1 only (resumable)")
    ap.add_argument("--mode", default="edits", choices=["edits", "noise"])
    ap.add_argument("--noise-tasks", type=int, default=10)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--shard", default=None, help="noise mode only: i/n, run the i-th of n disjoint slices")
    ap.add_argument("--edit-repeats", type=int, default=1,
                    help="edits mode: runs per edit per kept task, and plain repeats (default 1 = original design)")
    a = ap.parse_args()
    if a.shard and a.mode != "noise":
        raise SystemExit("--shard is only supported in --mode noise (edits mode screens first, then picks tasks)")
    if a.shard:
        shard([], a.shard)  # validate
    _ensure_appworld()
    if a.dry_run:
        os.environ["LAB_DRY_RUN"] = "1"
    import power
    import llm
    if a.mode == "noise":
        # the noise check runs at both temperatures; its prereg names the setting it relies on
        power.require(model=llm.MODEL, what="edit_test noise", calibration_runs=a.noise_tasks * a.repeats * 2)
        if a.dry_run:
            import aw
            aw.agent.RUNS = aw.agent.RUNS / "dryrun"
        return noise(a)
    power.require(model=llm.MODEL, temperature="0", what="edit_test edits")
    os.environ["LAB_AGENT_TEMPERATURE"] = "0"
    if a.dry_run:
        os.environ["LAB_DRY_RUN"] = "1"
    import aw  # noqa: E402  (after env is set)
    import worldmodel  # noqa: E402
    aw.agent.AGENT_TEMP = 0.0
    if a.dry_run:
        aw.agent.RUNS = aw.agent.RUNS / "dryrun"
    real = aw.agent.RUNS.parent if a.dry_run else aw.agent.RUNS
    # train-split rows only, before the worst-task screen and the best-variant scan below
    runs = worldmodel.load_runs(real / "appworld" / "runs.jsonl", allowed_tasks=aw.task_ids("train", 0))
    plain = {}
    for r in runs:
        if r["harness"] == "plain" and str(r.get("model", "")).startswith("z-ai") and \
                not str(r.get("tag", "")).startswith("temp0"):
            plain.setdefault(r["task"], []).append(r["score"])
    worst = sorted(plain, key=lambda t: (sum(plain[t]) / len(plain[t]), t))[: a.screen]
    if len(worst) < a.screen:  # no earlier plain runs here: fill with a seeded sample of train tasks
        rest = [t for t in aw.task_ids("train", 0) if t not in worst]
        worst += sorted(random.Random(a.seed).sample(rest, a.screen - len(worst)))
    work = aw.agent.RUNS / "appworld" / "edit_test" / a.tag
    work.mkdir(parents=True, exist_ok=True)
    # pilot's best variant by mean score (noisy, default temperature; included as the improver's pick)
    vdir = real / "appworld" / "variants" / "engine_pilot" / "harnesses"
    vm = {}
    for r in runs:
        if str(r.get("tag", "")).startswith("engine_pilot_v"):
            vm.setdefault(r["tag"].split("_")[-1], []).append(r["score"])
    edits = dict(EDITS)
    if vm and vdir.is_dir():
        best = max(vm, key=lambda v: sum(vm[v]) / len(vm[v]))
        edits["pilot"] = aw.harness_text(vdir / best)
    hdirs = {k: aw.write_harness(work / k, v) for k, v in edits.items()}

    s1 = aw.run_many([dict(task_id=t, tag=f"{a.tag}_plain", harness=None, arm="plain-t0", seed=100, max_steps=40)
                      for t in worst], a.workers, 0)
    base = {r["task"]: r["score"] for r in s1 if not r.get("error")}
    kept = sorted([t for t, s in base.items() if s < 1.0], key=lambda t: base[t])[: a.max_kept]
    print(f"[screen] {len(base)} tasks at temperature 0, {len(kept)} with headroom", flush=True)
    if a.screen_only:
        print(json.dumps({"screen": base, "kept": kept}, indent=1))
        return
    R = max(1, a.edit_repeats)

    def rtag(name: str, r: int) -> str:  # run_many resumes by tag, so each repeat needs its own tag
        return name if R == 1 else f"{name}_r{r}"
    jobs = [dict(task_id=t, tag=rtag(f"{a.tag}_{k}", r), harness=str(h), arm=f"edit-{k}", seed=100,
                 max_steps=40, parent="plain", edit_diff=aw.diff("", aw.harness_text(h)))
            for k, h in hdirs.items() for t in kept for r in range(1, R + 1)]
    jobs += [dict(task_id=t, tag=rtag(f"{a.tag}_plain_rep", r), harness=None, arm="plain-t0", seed=100,
                  max_steps=40) for t in kept for r in range(1, R + 1)]
    random.Random(0).shuffle(jobs)
    recs = aw.run_many(jobs, a.workers, 0)
    res = {"kept_tasks": len(kept), "edit_repeats": R, "plain_t0": {t: base[t] for t in kept}, "edits": {}}

    def scores(prefix: str) -> dict:
        out = {}
        for r in recs:
            tg = r["tag"]
            if (tg == prefix or (tg.startswith(prefix + "_r") and tg[len(prefix) + 2:].isdigit())) \
                    and not r.get("error") and r["task"] in base:
                out.setdefault(r["task"], []).append(r["score"])
        return out
    rep = scores(f"{a.tag}_plain_rep")
    res["repeat_noise_mean_abs"] = (sum(abs(x - base[t]) for t, v in rep.items() for x in v)
                                    / sum(len(v) for v in rep.values())) if rep else None
    # plain reference per task: the screen run plus every plain repeat
    pmean = {t: (base[t] + sum(rep.get(t, []))) / (1 + len(rep.get(t, []))) for t in kept}
    for k in edits:
        e = scores(f"{a.tag}_{k}")
        d = {t: sum(v) / len(v) - pmean[t] for t, v in e.items() if t in pmean}
        n = len(d)
        row = {"n": n, "runs": sum(len(v) for v in e.values()),
               "mean_delta": round(sum(d.values()) / n, 4) if n else None,
               "deltas": {t: round(x, 3) for t, x in d.items()}}
        if n >= 2:  # paired t interval across tasks (each task's delta averages its repeats)
            import statistics
            m, sd = statistics.mean(d.values()), statistics.stdev(d.values())
            import power as _p
            half = _p.tq(0.975, n - 1) * sd / n ** 0.5
            row["ci95"] = [round(m - half, 4), round(m + half, 4)]
        res["edits"][k] = row
    res["errors"] = sum(1 for r in recs + s1 if r.get("error"))
    res["cost_usage"] = round(sum(r.get("cost_usage") or 0 for r in recs + s1), 3)
    (work / "result.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "plain_t0"}, indent=1))


if __name__ == "__main__":
    main()
