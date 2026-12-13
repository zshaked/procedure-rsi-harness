"""Re-judge finished runs to measure judge noise (no new agent runs; judge calls only).

For every logged rollout matching --tags, run the upstream JobBench judge --reps more times with
the configured judge (or --judge-model / --api-base for a second judge family) and record the
weighted score plus a per-criterion pass/fail vector. The original judge file is never touched:
re-judgements go to eval_<label>/rejudge/<judge>_r<i>.json.

    python lab/rejudge.py --tags or_floor3,or_base12b --reps 2
    python lab/rejudge.py --tags or_base12b --reps 1 --judge-model qwen/qwen3.6-plus --tag-judge qwen

Output: $LAB_RESULTS/rejudge.jsonl (one row per run x judge x rep; booleans only, no rubric text).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import common as C
from harness2 import config
from harness2.benchmarks.jobbench import _parse_details

OUT = C.RESULTS / "rejudge.jsonl"
_LOCK = threading.Lock()


def _vector(details: dict) -> list[int]:
    """Flattened per-criterion verdicts (1 pass / 0 fail), in rubric order."""
    v = []
    for r in details.get("rubrics") or []:
        for c in (r.get("result") or {}).get("criteria_results") or []:
            v.append(1 if c.get("passed") else 0)
    return v


def judge_once(ad, task: str, run_dir: Path, out: Path, model: str, base: str, key: str) -> dict | None:
    if out.is_file():  # resumable
        try:
            return json.loads(out.read_text())
        except json.JSONDecodeError:
            out.unlink()
    rubrics = ad._dataset_task(task) / "RUBRICS.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(config.JB_JUDGE_PYTHON), str(config.jb_repo() / "eval" / "judge.py"),
           "--output-dir", str(run_dir), "--rubrics-file", str(rubrics),
           "--details-file", str(out), "--judge-model", model, "--api-base", base,
           "--max-workers", "8", "--max-retries", "3", "--timeout-per-rubric", "240",
           "--evaluated-model", run_dir.name]
    env = {**config.scrub_env(), "JUDGE_API_KEY": key,
           "JUDGE_REASONING_EFFORT": config.JB_JUDGE_REASONING_EFFORT}
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not out.is_file():
        print(f"  judge failed {task} {run_dir.name}: {r.stderr[-200:]}", flush=True)
        return None
    return json.loads(out.read_text())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tags", required=True, help="comma list of rollout tags to re-judge")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--judge-model", default=config.JB_JUDGE_MODEL)
    ap.add_argument("--api-base", default=config.JB_JUDGE_API_BASE)
    ap.add_argument("--api-key-env", default="", help="env var holding the judge key (default: configured)")
    ap.add_argument("--tag-judge", default="", help="short name for this judge in the output")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    key = os.environ.get(a.api_key_env, "") if a.api_key_env else config.JB_JUDGE_API_KEY
    jname = a.tag_judge or a.judge_model.split("/")[-1].replace(".", "-")
    tags = set(a.tags.split(","))
    rows = [json.loads(l) for l in C.LOG.read_text().splitlines() if l.strip()]
    runs = {}
    for r in rows:  # last record per (tag, task) with a run dir
        if r.get("tag") in tags and r.get("run_dir") and r.get("score") is not None:
            runs[(r["tag"], r["task"])] = r
    ad = C.adapter()
    jobs = []
    for (tag, task), r in sorted(runs.items()):
        rd = Path(r["run_dir"])
        task_id, label = ad._task_and_label(rd)
        base_dir = ad.store / task_id / "eval_result" / f"eval_{label}" / "rejudge"
        for i in range(a.reps):
            jobs.append((tag, task, rd, base_dir / f"{jname}_r{i}.json", i))
        if a.judge_model == config.JB_JUDGE_MODEL:  # the original verdict counts as rep -1 (free)
            _rep, own = ad._details_candidates(task_id, label)
            d = ad._read_details(own)
            if d:
                with OUT.open("a") as fh:
                    fh.write(json.dumps({"tag": tag, "task": task, "run_dir": str(rd), "judge": jname,
                                         "rep": -1, "score": C.frac(_parse_details(d)),
                                         "vec": _vector(d)}) + "\n")
    print(f"{len(runs)} runs x {a.reps} reps = {len(jobs)} judge passes with {a.judge_model}", flush=True)

    def go(j):
        tag, task, rd, out, i = j
        d = judge_once(ad, task, rd, out, a.judge_model, a.api_base, key)
        s = _parse_details(d) if d else None
        rec = {"tag": tag, "task": task, "run_dir": str(rd), "judge": jname, "rep": i,
               "score": C.frac(s), "vec": _vector(d) if d else None}
        with _LOCK, OUT.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
        return rec

    with ThreadPoolExecutor(a.workers) as ex:
        done = list(ex.map(go, jobs))
    ok = sum(1 for d in done if d["score"] is not None)
    print(f"done: {ok}/{len(done)} judged -> {OUT}", flush=True)


if __name__ == "__main__":
    main()
