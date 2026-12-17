"""Data engine: many harness variants, graded on AppWorld, one run-log row per graded run.

The improver (one model call per variant, lab/appworld_lab/aw.py) writes each variant's guidance
from evidence about the plain agent, under one of three INFORMATION CONDITIONS, assigned in
rotation so the conditions are balanced. That factor doubles as the Meta-Harness comparison
(raw failed-task trajectories vs summaries vs scores only):
    scores        per-task score only
    summaries     score, failed tests and a behaviour summary
    trajectories  failed tasks' raw trajectories with their tests
Evidence comes from the plain agent on separate LEARNING tasks (--learn-tasks, disjoint from the
evaluation tasks), so no variant is written from the tasks it is graded on. Every variant and
the plain agent then run on the evaluation tasks x seeds; the first --anchor-variants variants
(fixed in advance by index) get --anchor-seeds seeds to measure seed noise. AppWorld's own tests
grade every run.

Credentials and endpoints come only from the environment (llm.py: LAB_PROXY_URL,
LAB_AGENT_MODEL); LAB_BUDGET_USD and --budget-usd stop new work. Outputs go to $LAB_RUNS_DIR
(default ~/lab_runs), never into the repo. Runs under AppWorld's venv: if `appworld` is not
importable here, the script re-executes itself with $APPWORLD_PYTHON.

    python lab/variants.py --benchmark appworld --split train --tasks 30 --variants 20 \
        --info-conditions scores,summaries,trajectories --seeds 2 --anchor-variants 5 \
        --anchor-seeds 3 --base-seeds 3 --workers 4 --tag engine_pilot [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

LAB = Path(__file__).resolve().parent


def _ensure_appworld() -> None:
    try:
        import appworld  # noqa: F401
    except ImportError:
        py = os.environ.get("APPWORLD_PYTHON", "")
        if py and Path(py).is_file() and Path(py).resolve() != Path(sys.executable).resolve():
            os.execv(py, [py, __file__, *sys.argv[1:]])
        raise SystemExit("appworld is not importable: run with AppWorld's python or set APPWORLD_PYTHON")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--benchmark", default="appworld", choices=["appworld"])
    ap.add_argument("--split", default="train", help="AppWorld split for learning and evaluation tasks")
    ap.add_argument("--tasks", type=int, default=30, help="evaluation tasks")
    ap.add_argument("--learn-tasks", type=int, default=10, help="tasks whose plain-agent runs are the evidence")
    ap.add_argument("--variants", type=int, default=20)
    ap.add_argument("--info-conditions", default="scores,summaries,trajectories")
    ap.add_argument("--seeds", type=int, default=2)
    ap.add_argument("--anchor-variants", type=int, default=5)
    ap.add_argument("--anchor-seeds", type=int, default=3)
    ap.add_argument("--base-seeds", type=int, default=3)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tag", default="engine")
    ap.add_argument("--budget-usd", type=float, default=0.0, help="stop starting runs past this spend")
    ap.add_argument("--dry-run", action="store_true", help="no network: canned model replies")
    ap.add_argument("--plan", action="store_true", help="print run counts and exit")
    a = ap.parse_args()
    conds = [c for c in a.info_conditions.split(",") if c]
    n_anchor = min(a.anchor_variants, a.variants)
    runs = {"learn": a.learn_tasks, "base": a.tasks * a.base_seeds,
            "variants": a.tasks * (n_anchor * a.anchor_seeds + (a.variants - n_anchor) * a.seeds)}
    plan = {"agent_runs": runs, "agent_runs_total": sum(runs.values()), "improver_calls": a.variants,
            "usd_at_0.054_per_run": round(sum(runs.values()) * 0.054, 2)}
    if a.plan:
        return print(json.dumps(plan, indent=1))
    _ensure_appworld()
    if a.dry_run:
        os.environ["LAB_DRY_RUN"] = "1"
    sys.path.insert(0, str(LAB / "appworld_lab"))
    import aw
    import power
    power.require(model=aw.llm.MODEL, temperature=power.temperature_label(aw.agent.AGENT_TEMP),
                  what="variants")
    if a.dry_run:
        aw.agent.RUNS = aw.agent.RUNS / "dryrun"
    work = aw.agent.RUNS / "appworld" / "variants" / a.tag
    work.mkdir(parents=True, exist_ok=True)
    print(json.dumps(plan), flush=True)

    pool = aw.task_ids(a.split)
    rng = random.Random(a.seed)
    chosen = rng.sample(pool, min(len(pool), a.tasks + a.learn_tasks))
    evals, learn = sorted(chosen[: a.tasks]), sorted(chosen[a.tasks:])
    (work / "tasks.json").write_text(json.dumps({"eval": evals, "learn": learn}, indent=1))

    # 1. evidence: the plain agent on the learning tasks
    lrec = aw.run_many([dict(task_id=t, tag=f"{a.tag}_learn", harness=None, arm="plain", seed=100,
                             max_steps=a.max_steps) for t in learn], a.workers, a.budget_usd)
    print(f"[learn] {len(lrec)} runs, mean {aw.mean(r['score'] for r in lrec):.3f}", flush=True)

    # 2. variants
    vdir = work / "harnesses"
    meta_p = work / "variants.json"
    meta = json.loads(meta_p.read_text()) if meta_p.is_file() else []
    for i in range(len(meta), a.variants):
        cond = conds[i % len(conds)]
        sub = random.Random(a.seed * 1000 + i).sample(lrec, min(len(lrec), max(3, len(lrec) * 2 // 3)))
        try:
            text, r = aw.improve("", aw.view(sub, cond), cond)
        except aw.llm.BudgetStop as e:
            print(f"budget stop while writing variants: {e}", flush=True)
            break
        h = aw.write_harness(vdir / f"v{i:03d}", text)
        meta.append({"i": i, "condition": cond, "anchor": i < n_anchor, "harness": aw.agent.harness_version(str(h)),
                     "dir": f"harnesses/v{i:03d}", "evidence_tasks": sorted(x["task"] for x in sub),
                     "improver_cost": r["cost"]})
        meta_p.write_text(json.dumps(meta, indent=1))
    counts = ", ".join(f"{c}: {sum(m['condition'] == c for m in meta)}" for c in conds)
    print(f"[variants] {len(meta)} written ({counts})", flush=True)

    # 3. graded runs: plain baseline and every variant on the eval tasks x seeds, interleaved
    jobs = [dict(task_id=t, tag=f"{a.tag}_base", harness=None, arm="plain", seed=100 + s, max_steps=a.max_steps)
            for s in range(a.base_seeds) for t in evals]
    for m in meta:
        h = str(work / m["dir"])
        for s in range(a.anchor_seeds if m["anchor"] else a.seeds):
            jobs += [dict(task_id=t, tag=f"{a.tag}_v{m['i']:03d}", harness=h, arm=f"variant-{m['condition']}",
                          seed=100 + s, max_steps=a.max_steps, parent="plain",
                          edit_diff=aw.diff("", aw.harness_text(h))) for t in evals]
    random.Random(a.seed + 1).shuffle(jobs)
    recs = aw.run_many(jobs, a.workers, a.budget_usd)

    # 4. summary (numbers only)
    base = aw.by_task([r for r in recs if r["tag"] == f"{a.tag}_base"])
    rows = []
    for m in meta:
        mine = [r for r in recs if r["tag"] == f"{a.tag}_v{m['i']:03d}"]
        bt = aw.by_task(mine)
        d = [bt[t] - base[t] for t in bt if t in base]
        rows.append({"variant": m["i"], "condition": m["condition"], "anchor": m["anchor"], "runs": len(mine),
                     "mean": round(aw.mean(r["score"] for r in mine), 4),
                     "gain_vs_plain": round(aw.mean(d), 4) if d else None})
    by_cond = {c: round(aw.mean(r["gain_vs_plain"] for r in rows if r["condition"] == c), 4) for c in conds}
    out = {"tag": a.tag, "eval_tasks": len(evals), "learn_tasks": len(learn), "plain_mean": round(aw.mean(base.values()), 4),
           "graded_runs": len(recs) + len(lrec), "cost_usage": round(sum(r["cost_usage"] for r in recs + lrec), 4),
           "gain_by_condition": by_cond, "variants": rows, "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "dry_run": a.dry_run}
    (work / "summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("plain_mean", "graded_runs", "cost_usage", "gain_by_condition")}), flush=True)


if __name__ == "__main__":
    main()
