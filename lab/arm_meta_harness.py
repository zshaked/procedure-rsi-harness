"""Meta-Harness on JobBench (port of stanford-iris-lab/meta-harness, terminal_bench_2 example).

Faithful to the reference loop: each iteration one Claude Code proposer session reads the whole
archive on disk (every prior candidate's harness files, per-task scores, trajectories and
deliverable listings), forms one falsifiable hypothesis per candidate, and writes C new
candidates. The outer loop evaluates them on the search set and keeps a frontier; the final
harness is the best mean on the search set. Information: train-half scores only. The proposer
never sees rubric text or judge reasoning (Harness² ran Meta-Harness the same way).

Search space mapping: the reference evolves a Python agent class; here it is the same c1..c7
harness tree every other arm edits (system prompt, guardrails, memory, tool guidance, subagents,
skills, scripts), so the executor and shell are identical across arms.

    python lab/arm_meta_harness.py --iters 10 --cands 2 --search-tasks 31   # plan budget: 620
    python lab/arm_meta_harness.py --iters 3 --cands 2 --search-tasks 10    # validation scale
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import time
from pathlib import Path

import common as C

PROPOSER_PROMPT = """You are the proposer in Meta-Harness: run ONE iteration of harness evolution.

You do NOT run benchmarks. You analyze results and trajectories in this directory, propose
{n} new harness candidate(s), and implement them. The outer loop evaluates them.

## The setting
An agent (Claude Code, model fixed) solves professional office tasks: it reads reference files
(xlsx, csv, docx, pdf, ...) in a task folder and must write final deliverables to an output
directory. An LLM grader scores the deliverables against a hidden weighted rubric (0-1).
The harness is the only thing you change. A harness is a directory of files:
  systemprompt.md, guardrails.md, LongTermMEMORY.md, tool_descriptions/tool_guidance.md
      -> always-on text (CLAUDE.md), max 24,000 chars combined
  skills/<name>/SKILL.md   (frontmatter `name:` = dir name, `description:`) -> on-demand skills
  sub_agents/<name>/AGENT.md (frontmatter `description:`) -> delegated subagents
  scripts/<name>.py        -> deterministic helpers the agent can run
No other files or directories are loaded.

## Archive (read it; this is your evidence)
  archive/<cand>/harness/            the candidate's files
  archive/<cand>/meta.json           hypothesis, parent, changes
  archive/<cand>/scores.json         per-task score on the search set and the mean
  archive/<cand>/traces/<task>.txt   the agent's trajectory on that task (truncated)
  archive/<cand>/outputs/<task>.txt  the deliverable files it wrote (names and sizes)
  frontier.json                      best candidate per task and overall
  evolution_summary.jsonl            what has been tried and what each scored

## Workflow
1. Read frontier.json and evolution_summary.jsonl. Deep-read failed AND successful
   trajectories of the strongest candidates. Find a specific failure mode.
2. For each new candidate: one mechanism, one falsifiable hypothesis. Copy an existing
   candidate's harness/ as a starting point to new/<name>/harness/ and make targeted changes.
3. Write new/<name>/meta.json: {{"name","parent","hypothesis","changes","prediction"}}.

## Rules
- Produce exactly {n} candidate(s) under new/, named in snake_case. Do not stop early or
  declare the frontier optimal.
- No task-specific hints. Never mention task names, occupations' specific files or data
  values. General guidance that would help a professional on MANY unfamiliar tasks is fine.
- Do not modify anything under archive/. Do not look for the benchmark data or its rubrics
  anywhere on this machine or online; your evidence is this directory only.
"""


def _write_candidate_record(arch: Path, name: str, res: dict) -> None:
    d = arch / name
    (d / "traces").mkdir(parents=True, exist_ok=True)
    (d / "outputs").mkdir(exist_ok=True)
    (d / "scores.json").write_text(json.dumps(
        {"mean": res["mean"], "n_ok": res["n_ok"], "scores": res["scores"]}, indent=1))
    for r in res["records"]:
        safe = r["task"].replace("/", "__")
        if r.get("run_dir"):
            (d / "traces" / f"{safe}.txt").write_text(C.trajectory_text(r["run_dir"]))
            files = [f"{p.relative_to(r['run_dir'])}\t{p.stat().st_size} bytes"
                     for p in sorted(Path(r["run_dir"]).rglob("*")) if p.is_file()]
            (d / "outputs" / f"{safe}.txt").write_text("\n".join(files) or "(no files)")
        else:
            (d / "traces" / f"{safe}.txt").write_text(f"(rollout failed: {r.get('error')})")


def _update_frontier(work: Path, name: str, res: dict) -> None:
    fp = work / "frontier.json"
    fr = json.loads(fp.read_text()) if fp.exists() else {}
    for t, s in res["scores"].items():
        if s is not None and s > fr.get(t, {}).get("score", -1):
            fr[t] = {"best": name, "score": s}
    if res["mean"] is not None and res["mean"] > fr.get("_best", {}).get("mean", -1):
        fr["_best"] = {"candidate": name, "mean": res["mean"]}
    fp.write_text(json.dumps(fr, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--iters", type=int, default=10)
    ap.add_argument("--cands", type=int, default=2)
    ap.add_argument("--search-tasks", type=int, default=31)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--work", default=str(C.RESULTS / "meta_harness"))
    ap.add_argument("--skip-test", action="store_true")
    a = ap.parse_args()

    work = Path(a.work)
    arch = work / "archive"
    arch.mkdir(parents=True, exist_ok=True)
    train = C.split("train")
    search = sorted(random.Random(a.seed).sample(train, min(a.search_tasks, len(train))))
    (work / "search_tasks.json").write_text(json.dumps(search, indent=1))

    if not (arch / "base" / "scores.json").exists():
        C.clean_copy(C.base_harness(), arch / "base" / "harness")
        (arch / "base" / "meta.json").write_text(json.dumps({"name": "base", "parent": None,
                                                              "hypothesis": "shell defaults"}))
        res = C.evaluate("mh", "base", arch / "base" / "harness", search, a.workers)
        _write_candidate_record(arch, "base", res)
        _update_frontier(work, "base", res)

    for it in range(1, a.iters + 1):
        if any((arch / p.name / "scores.json").exists() for p in arch.glob(f"i{it}_*")):
            continue  # resume
        new = work / "new"
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir()
        t0 = time.time()
        try:
            C.improver_session(PROPOSER_PROMPT.format(n=a.cands), work,
                             log=work / "sessions" / f"iter{it}.json")
        except Exception as e:
            print(f"iter {it}: proposer failed: {e}", flush=True)
            continue
        made = sorted(p for p in new.iterdir() if (p / "harness").is_dir())[: a.cands]
        for p in made:
            name = f"i{it}_{p.name}"
            errs = C.validate_dir(p / "harness")
            meta = {}
            if (p / "meta.json").exists():
                try:
                    meta = json.loads((p / "meta.json").read_text())
                except json.JSONDecodeError:
                    meta = {"raw": (p / "meta.json").read_text()[:2000]}
            meta.update({"name": name, "iteration": it, "invalid": errs,
                         "propose_s": round(time.time() - t0, 1)})
            (arch / name).mkdir(parents=True, exist_ok=True)
            (arch / name / "meta.json").write_text(json.dumps(meta, indent=1))
            if errs:
                with (work / "evolution_summary.jsonl").open("a") as fh:
                    fh.write(json.dumps({"iteration": it, "name": name, "outcome": "invalid",
                                         "errors": errs[:5]}) + "\n")
                continue
            C.clean_copy(p / "harness", arch / name / "harness")
            res = C.evaluate("mh", name, arch / name / "harness", search, a.workers)
            _write_candidate_record(arch, name, res)
            best = json.loads((work / "frontier.json").read_text())["_best"]["mean"]
            _update_frontier(work, name, res)
            with (work / "evolution_summary.jsonl").open("a") as fh:
                fh.write(json.dumps({"iteration": it, "name": name, "parent": meta.get("parent"),
                                     "hypothesis": meta.get("hypothesis"), "mean": res["mean"],
                                     "delta_vs_best": None if res["mean"] is None
                                     else round(res["mean"] - best, 4)}) + "\n")

    best = json.loads((work / "frontier.json").read_text())["_best"]["candidate"]
    print(f"Meta-Harness final candidate: {best}", flush=True)
    if not a.skip_test:
        res = C.evaluate("mh", f"final_{best}_test", arch / best / "harness", C.split("test"),
                         a.workers)
        (work / "test_scores.json").write_text(json.dumps(
            {"candidate": best, "mean": res["mean"], "n_ok": res["n_ok"],
             "scores": res["scores"]}, indent=1))
        print(f"Meta-Harness test mean: {res['mean']}", flush=True)


if __name__ == "__main__":
    main()
