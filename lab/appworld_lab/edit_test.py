"""Six-edit separation test at temperature 0: once run noise is removed, do harness edits move
scores, and can the measurement tell a helpful edit from a harmful or an irrelevant one?

Stage 1 (screen): the plain agent at temperature 0 on the N train tasks the plain agent did worst
on at default temperature; keep the tasks it still does not fully solve (headroom).
Stage 2: six edits x kept tasks x 1 run, temperature 0, same AppWorld seed as the plain run, so
each edit is compared with plain on identical conditions. Edits:
  docs      hand-written: read API docs before first use of any API
  paging    hand-written: page through every result list until empty
  verify    hand-written: re-check every task requirement against fresh state before finishing
  pilot     the improver-written pilot variant with the highest mean (pilot data, default temp)
  null      control: irrelevant style instruction (should change nothing)
  harmful   control: rush, skip checks (should hurt)
Plus a repeat of plain on the kept tasks, for the run-to-run noise at this setting.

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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--screen", type=int, default=14, help="tasks screened at temperature 0")
    ap.add_argument("--max-kept", type=int, default=8)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--tag", default="edit6")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    os.environ["LAB_AGENT_TEMPERATURE"] = "0"
    if a.dry_run:
        os.environ["LAB_DRY_RUN"] = "1"
    import aw  # noqa: E402  (after env is set)
    import worldmodel  # noqa: E402
    aw.agent.AGENT_TEMP = 0.0
    if a.dry_run:
        aw.agent.RUNS = aw.agent.RUNS / "dryrun"
    real = aw.agent.RUNS.parent if a.dry_run else aw.agent.RUNS
    runs = worldmodel.load_runs(real / "appworld" / "runs.jsonl")
    plain = {}
    for r in runs:
        if r["harness"] == "plain" and str(r.get("model", "")).startswith("z-ai") and \
                not str(r.get("tag", "")).startswith("temp0"):
            plain.setdefault(r["task"], []).append(r["score"])
    worst = sorted(plain, key=lambda t: (sum(plain[t]) / len(plain[t]), t))[: a.screen]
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
    jobs = [dict(task_id=t, tag=f"{a.tag}_{k}", harness=str(h), arm=f"edit-{k}", seed=100, max_steps=40,
                 parent="plain", edit_diff=aw.diff("", aw.harness_text(h))) for k, h in hdirs.items() for t in kept]
    jobs += [dict(task_id=t, tag=f"{a.tag}_plain_rep", harness=None, arm="plain-t0", seed=100, max_steps=40)
             for t in kept]
    random.Random(0).shuffle(jobs)
    recs = aw.run_many(jobs, a.workers, 0)
    res = {"kept_tasks": len(kept), "plain_t0": {t: base[t] for t in kept}, "edits": {}}
    rep = {r["task"]: r["score"] for r in recs if r["tag"].endswith("_plain_rep") and not r.get("error")}
    res["repeat_noise_mean_abs"] = (sum(abs(rep[t] - base[t]) for t in rep) / len(rep)) if rep else None
    for k in edits:
        d = {r["task"]: r["score"] - base[r["task"]] for r in recs if r["tag"] == f"{a.tag}_{k}"
             and not r.get("error") and r["task"] in base}
        res["edits"][k] = {"n": len(d), "mean_delta": round(sum(d.values()) / len(d), 4) if d else None,
                           "deltas": {t: round(x, 3) for t, x in d.items()}}
    res["errors"] = sum(1 for r in recs + s1 if r.get("error"))
    res["cost_usage"] = round(sum(r.get("cost_usage") or 0 for r in recs + s1), 3)
    (work / "result.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "plain_t0"}, indent=1))


if __name__ == "__main__":
    main()
