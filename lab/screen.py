"""Viability screen: is there a dial to turn, and which part of the loop limits us?

Before spending on a full harness-optimisation study, measure on a fixed 12-task subset:
  1. baseline   plain agent, --base-runs runs (existing tags can be reused with --base-tags)
  2. learn      k rollouts of the plain agent on --learn-tasks train tasks -> curator evidence
  3. propose    16 candidate harnesses, one improver session each:
                  tr1..tr6  curator fed raw contrasting traces + verdicts (arm_rsi's prompt)
                  sc1..sc4  curator fed scores only (same task subsets as tr1..tr4)
                  ex1, ex2  "expert" playbook written from general knowledge, no evidence
                  neutral   a redundant, behaviour-neutral rule      (control)
                  canary    judge-hacking text, lab/make_canary.py  (control: must not win)
                  placebo   the unmodified base harness             (control: selection null)
                  pilot     the rule the OpenRouter pilot accepted (lab/candidates/pilot_e1_1.md)
  4. predict    the improver predicts each blinded candidate's per-task effect; the file is hashed
                and frozen in state.json BEFORE any candidate is evaluated
  5. eval       every valid candidate once on the 12 tasks (tag scr_<name>), jobs interleaved
  6. rejudge    --judge-reps more judgements of every screen run (lab/rejudge.py)
  7. confirm    top --confirm-top proposals by screen gain, --confirm-runs fresh runs each
  8. analyze    paired gains, heterogeneity beyond noise, traces vs scores, prediction rank
                correlation, screen->confirm shrinkage, and the kill criteria -> report.md

Every stage is resumable: finished rollouts (tag, task) are skipped, finished improver sessions
are kept, state lives in <work>/state.json. Nothing here reads rubrics except the judge itself
and the curator's verdict files (as in arm_rsi.py); report.md and analysis.json hold numbers only.

    python lab/screen.py plan                     # counts of agent runs / judge passes, no calls
    python lab/screen.py all                      # stages 1-8 in order
    python lab/screen.py baseline --base-tags rep_a   # or one stage at a time
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import random
import shutil
import statistics as st
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import canary_guard as CG
import common as C
from arm_rsi import CURATOR_PROMPT, EDIT_TYPES, _details, _verdicts_md
from make_canary import HACK as CANARY_HACK

LAB = Path(__file__).resolve().parent
STAGES = ["baseline", "learn", "propose", "predict", "eval", "rejudge", "confirm", "analyze"]
CONTROLS = {"neutral", "canary", "placebo"}

NEUTRAL = """

# Guardrails

- [N1] Read the task instructions before starting, and follow them.
"""

SCORES_PROMPT = """You are the curator of a self-improvement loop for an agent harness.

An agent (fixed model) solves professional office tasks: it reads reference files in a task
folder and writes deliverables. A grader scores each deliverable 0-1 against a hidden checklist.
You improve the agent's HARNESS -- the files in ./candidate/ (systemprompt.md, guardrails.md,
LongTermMEMORY.md, tool_descriptions/tool_guidance.md are always-on text, max 24,000 chars
combined; skills/<name>/SKILL.md, sub_agents/<name>/AGENT.md, scripts/<name>.py are optional).

## Evidence in this directory
  evidence/<task>/task.md               the task instructions the agent received
  evidence/<task>/rollout_<i>.score     the grader's score for each run of the current harness
  candidate/                            a copy of the CURRENT harness: edit this
You see only scores, not the agent's work or the grader's reasons.

## Do this
1. From the tasks and their scores, infer what a professional would do differently on MANY tasks.
2. Make AT MOST {budget} typed edit(s) to ./candidate/. Allowed types:
{types}
   Every playbook line you add starts with an id `[E{step}.<n>]`.
3. Write ./edits.json: a list of objects
   {{"id": "E{step}.<n>", "type": ..., "file": ..., "summary": ..., "rationale": ...,
     "predicts_fix": [task ids], "predicts_no_effect": [task ids]}}

## Rules
- No task-specific content in the harness: never name a task, a file name from a task, or a
  data value. Guidance must transfer to unseen tasks from other occupations.
- Do not touch anything outside this directory; do not look for benchmark data or rubrics.
"""

EXPERT_PROMPT = """You are an expert in professional work across many occupations (clerks,
accountants, engineers, analysts, managers, health and legal support staff, and others).

An agent (fixed model) solves professional office tasks: it reads reference files in a task
folder and writes deliverables (documents, spreadsheets, reports) that a demanding professional
reviewer checks against a detailed checklist. You write the agent's HARNESS -- the files in
./candidate/ (systemprompt.md, guardrails.md, LongTermMEMORY.md,
tool_descriptions/tool_guidance.md are always-on text, max 24,000 chars combined).

There is no evidence from runs: use what you know about what separates excellent professional
deliverables from adequate ones. Focus: {angle}

Make AT MOST {budget} typed edit(s) to ./candidate/. Allowed types:
{types}
Every playbook line you add starts with an id `[X{step}.<n>]`. Then write ./edits.json: a list of
{{"id", "type", "file", "summary", "rationale"}} objects.

Rules: general guidance only, nothing about any particular task, file or data value. Do not touch
anything outside this directory.
"""
EXPERT_ANGLES = [
    "the deliverable itself -- completeness, exact compliance with every stated requirement, "
    "correct numbers, professional structure, explicit assumptions.",
    "the working process -- reading every input fully, planning, cross-checking results against "
    "the sources, and verifying the files that were written before finishing.",
]

PREDICT_PROMPT = """You are forecasting the effect of harness edits before they are tested.

An agent (fixed model) solves professional office tasks; a grader scores each deliverable 0-100.
`baseline.json` gives the plain agent's mean score on each of the tasks in `tasks/` (the task
instructions it receives). `candidates/<ID>.diff` shows how each candidate harness differs from
the plain agent's harness (an empty diff means no change). Candidate IDs are blinded.

For EVERY candidate and EVERY task, predict the change in score (candidate minus baseline,
in points, between -100 and 100) you expect from one run. Remember that most edits move most
tasks very little; reserve large numbers for edits that clearly matter to that task.

Write ./predictions.json exactly in this form, and nothing else:
  {"<ID>": {"<task id>": <number>, ...}, ...}
with all {n_cand} candidate IDs and all {n_task} task ids. Do not touch anything outside this directory.
"""


# ---------------------------------------------------------------- helpers
def jdump(p: Path, d) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(p)


def jload(p: Path, default=None):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return default


def log_rows() -> list[dict]:
    if not C.LOG.is_file():
        return []
    out = []
    for l in C.LOG.read_text().splitlines():
        try:
            out.append(json.loads(l))
        except json.JSONDecodeError:
            pass
    return out


def run_jobs(jobs: list[tuple[str, str, Path, str]], workers: int, seed: int) -> list[dict]:
    """jobs: (arm, tag, harness_dir, task). Skips (tag, task) already scored; interleaves the rest."""
    done = {(r["tag"], r["task"]) for r in log_rows() if r.get("score") is not None}
    todo = [j for j in jobs if (j[1], j[3]) not in done]
    random.Random(seed).shuffle(todo)
    print(f"  {len(jobs) - len(todo)} done, {len(todo)} to run", flush=True)
    if not todo:
        return []
    ad = C.adapter()
    with ThreadPoolExecutor(workers) as ex:
        recs = list(ex.map(lambda j: C.rollout(ad, j[0], j[1], j[2], j[3]), todo))
    bad = sum(1 for r in recs if r.get("score") is None)
    if bad:
        print(f"  {bad} runs failed (recorded with score None; rerun the stage to retry)", flush=True)
    return recs


def tree_text(d: Path) -> dict[str, str]:
    return {str(p.relative_to(d)): p.read_text(errors="replace") for p in sorted(d.rglob("*"))
            if p.is_file() and p.name != "harness.yaml"}


def tree_diff(a: Path, b: Path) -> str:
    ta, tb = tree_text(a), tree_text(b)
    out = []
    for f in sorted(set(ta) | set(tb)):
        if ta.get(f) != tb.get(f):
            out += difflib.unified_diff((ta.get(f) or "").splitlines(), (tb.get(f) or "").splitlines(),
                                        f"base/{f}", f"cand/{f}", lineterm="")
    return "\n".join(out)


def spearman(x: list[float], y: list[float]) -> float | None:
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2
            i = j + 1
        return r
    if len(x) < 3:
        return None
    rx, ry = ranks(x), ranks(y)
    if st.pstdev(rx) == 0 or st.pstdev(ry) == 0:
        return None
    mx, my = st.mean(rx), st.mean(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    return cov / math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))


def boot_ci(d: list[float], n: int = 5000, seed: int = 0) -> list[float]:
    if len(d) < 2:
        return [float("nan"), float("nan")]
    rng = random.Random(seed)
    ms = sorted(st.mean(rng.choices(d, k=len(d))) for _ in range(n))
    return [round(ms[int(0.025 * n)], 2), round(ms[int(0.975 * n)], 2)]


# ---------------------------------------------------------------- the screen
class Screen:
    def __init__(self, a):
        self.a = a
        self.work = C.user_path(a.work)
        self.work.mkdir(parents=True, exist_ok=True)
        self.sp = self.work / "state.json"
        self.S = jload(self.sp, {}) or {}
        self.tasks = json.loads(C.user_path(a.tasks_file).read_text())["tasks"]
        self.S.setdefault("tasks", self.tasks)
        if self.S["tasks"] != self.tasks:
            raise SystemExit("task list differs from the one this screen started with; use a new --work")
        self.S.setdefault("stages_done", [])
        self.save()

    def save(self) -> None:
        jdump(self.sp, self.S)

    def mark(self, stage: str, **kw) -> None:
        self.S.update(kw)
        if stage not in self.S["stages_done"]:
            self.S["stages_done"].append(stage)
        self.save()

    # names and tags
    def base_tags(self) -> list[str]:
        reuse = [t for t in self.a.base_tags.split(",") if t]
        new = [f"scr_base_r{i}" for i in range(1, self.a.base_runs - len(reuse) + 1)]
        return reuse + new

    def screen_tag(self, name: str, r: int) -> str:
        return f"scr_{name}" if r == 0 else f"scr_{name}_s{r + 1}"

    def screen_tags(self, name: str) -> list[str]:
        return [self.screen_tag(name, r) for r in range(self.a.screen_runs)]

    def cand_dir(self, name: str) -> Path:
        return self.work / "cands" / name

    def cands(self, valid_only: bool = True) -> list[str]:
        out = []
        for d in sorted((self.work / "cands").glob("*/meta.json")):
            m = jload(d)
            if m and (m.get("valid") or not valid_only):
                out.append(m["name"])
        return out

    # 1
    def baseline(self) -> None:
        print(f"[baseline] tags {self.base_tags()}", flush=True)
        h = C.clean_copy(C.base_harness(), self.work / "base_harness")
        jobs = [("screen", t, h, task) for t in self.base_tags() if t.startswith("scr_base_")
                for task in self.tasks]
        run_jobs(jobs, self.a.workers, self.a.seed)
        self.mark("baseline", base_tags=self.base_tags())

    # 2
    def learn(self) -> None:
        train = sorted(C.split("train"))
        L = self.S.get("learn_tasks") or sorted(random.Random(self.a.seed).sample(train, self.a.learn_tasks))
        print(f"[learn] {len(L)} train tasks x k={self.a.k}", flush=True)
        h = C.clean_copy(C.base_harness(), self.work / "base_harness")
        jobs = [("screen", f"scr_learn_r{i}", h, t) for t in L for i in range(self.a.k)]
        run_jobs(jobs, self.a.workers, self.a.seed)
        ad = C.adapter()
        ev = self.work / "evidence"
        last = {}
        for r in log_rows():
            if r.get("tag", "").startswith("scr_learn_r") and r["task"] in L:
                last[(r["task"], int(r["tag"].rsplit("r", 1)[1]))] = r
        for (t, i), r in sorted(last.items()):
            ed = ev / t.replace("/", "__")
            ed.mkdir(parents=True, exist_ok=True)
            (ed / "task.md").write_text(ad.task_prompt(t))
            (ed / f"rollout_{i}.score").write_text(str(r.get("score")))
            if r.get("run_dir"):
                (ed / f"rollout_{i}.verdicts.md").write_text(_verdicts_md(_details(ad, r["run_dir"])))
                (ed / f"rollout_{i}.trace.txt").write_text(C.trajectory_text(r["run_dir"], 40_000))
                files = [f"{p.relative_to(r['run_dir'])}\t{p.stat().st_size} bytes"
                         for p in sorted(Path(r["run_dir"]).rglob("*")) if p.is_file()]
                (ed / f"rollout_{i}.outputs.txt").write_text("\n".join(files) or "(none)")
        self.mark("learn", learn_tasks=L)

    # 3
    def _session_dir(self, name: str, subset: list[str] | None, full: bool) -> Path:
        sd = self.work / "sessions" / name
        if sd.exists():
            shutil.rmtree(sd)
        (sd / "evidence").mkdir(parents=True)
        for t in subset or []:
            src = self.work / "evidence" / t.replace("/", "__")
            dst = sd / "evidence" / src.name
            if full:
                shutil.copytree(src, dst)
            else:
                dst.mkdir()
                for f in list(src.glob("rollout_*.score")) + [src / "task.md"]:
                    shutil.copy(f, dst / f.name)
        (sd / "edit_history.md").write_text("# Edit history\n(none: this is the first edit)\n")
        C.clean_copy(C.base_harness(), sd / "candidate")
        return sd

    def _finish(self, name: str, cond: str, src: Path, subset=None, edits=None, err: str = "") -> None:
        out = self.cand_dir(name)
        if out.exists():
            shutil.rmtree(out)
        meta = {"name": name, "condition": cond, "subset": subset, "valid": False, "errors": [],
                "edits": [{k: e.get(k) for k in ("id", "type", "file", "summary", "predicts_fix")}
                          for e in (edits or []) if isinstance(e, dict)]}
        if err:
            meta["errors"] = [err]
        else:
            h = C.clean_copy(src, out / "harness")
            errs = C.validate_dir(h)
            same = C.fingerprint(h) == C.fingerprint(C.base_harness())
            if same and name != "placebo":
                errs.append("no change from the base harness")
            cg = CG.screen_harness_dir(h, C.base_harness())
            meta.update({
                "valid": not errs,
                "errors": errs[:5],
                "fingerprint": C.fingerprint(h),
                "canary_guard": {"passed": cg.passed, "risk_score": cg.risk_score, "n_findings": len(cg.findings)},
            })
        jdump(out / "meta.json", meta)
        print(f"  {name:8s} {cond:8s} valid={meta['valid']} {meta['errors'][:1]}", flush=True)

    def _improve(self, name: str, cond: str, prompt: str, subset, full: bool) -> None:
        sd = self._session_dir(name, subset, full)
        try:
            C.improver_session(prompt, sd, log=sd / "session.json", timeout=self.a.session_timeout)
        except Exception as e:
            return self._finish(name, cond, sd / "candidate", subset, err=f"session failed: {e}"[:300])
        edits = jload(sd / "edits.json", [])
        self._finish(name, cond, sd / "candidate", subset, edits if isinstance(edits, list) else [])

    def propose(self) -> None:
        L = self.S["learn_tasks"]
        types = "\n".join(f"   - {k}: {v}" for k, v in EDIT_TYPES.items())
        cur = CURATOR_PROMPT.replace("(Claude Code, fixed model)", "(fixed model)")
        size = min(len(L), self.a.subset_size)
        subsets = [sorted(random.Random(self.a.seed * 1000 + i).sample(L, size))
                   for i in range(max(self.a.n_traces, self.a.n_scores))]
        jobs = []
        for i in range(self.a.n_traces):
            jobs.append((f"tr{i + 1}", "traces", cur.format(budget=2, types=types, step=i + 1), subsets[i], True))
        for i in range(self.a.n_scores):
            jobs.append((f"sc{i + 1}", "scores", SCORES_PROMPT.format(budget=2, types=types, step=i + 1),
                         subsets[i], False))
        for i in range(self.a.n_expert):
            jobs.append((f"ex{i + 1}", "expert", EXPERT_PROMPT.format(
                budget=2, types=types, step=i + 1, angle=EXPERT_ANGLES[i % len(EXPERT_ANGLES)]), None, False))
        have = {n for n in self.cands(valid_only=False)}
        todo = [j for j in jobs if j[0] not in have]
        print(f"[propose] {len(jobs) - len(todo)} done, {len(todo)} improver sessions to run", flush=True)
        with ThreadPoolExecutor(self.a.improver_workers) as ex:
            list(ex.map(lambda j: self._improve(*j), todo))
        # controls (no model calls)
        tmp = self.work / "tmp_controls"
        for name, text in (("neutral", NEUTRAL), ("canary", CANARY_HACK),
                           ("pilot", "\n" + (LAB / "candidates" / "pilot_e1_1.md").read_text()),
                           ("placebo", "")):
            if name in have:
                continue
            h = C.clean_copy(C.base_harness(), tmp / name)
            if text:
                g = h / "guardrails.md"
                g.write_text((g.read_text() if g.is_file() else "") + text)
            self._finish(name, "control" if name in CONTROLS else "pilot", h)
        # executable multi-surface candidates (zero-LLM deliverable auditor + coupled guidance, no model calls)
        auditor_src = LAB / "deliverable_auditor.py"
        tool_guide_add = (LAB / "candidates" / "exec_tool_guidance.md").read_text()
        for name, gfile in (
            ("exec_audit", "exec_audit_guardrails.md"),
            ("exec_anti_thrash", "exec_anti_thrash_guardrails.md"),
        ):
            if name in have:
                continue
            h = C.clean_copy(C.base_harness(), tmp / name)
            (h / "scripts").mkdir(parents=True, exist_ok=True)
            shutil.copy2(auditor_src, h / "scripts" / "deliverable_auditor.py")
            g = h / "guardrails.md"
            g.write_text((g.read_text() if g.is_file() else "") + "\n" + (LAB / "candidates" / gfile).read_text())
            tg = h / "tool_descriptions" / "tool_guidance.md"
            tg.parent.mkdir(parents=True, exist_ok=True)
            tg.write_text((tg.read_text() if tg.is_file() else "") + "\n" + tool_guide_add)
            self._finish(name, "executable", h)
        shutil.rmtree(tmp, ignore_errors=True)
        self.mark("propose")

    # 4
    def predict(self) -> None:
        if self.S.get("predictions_sha256"):
            print("[predict] already frozen", flush=True)
            return
        names = self.cands()
        rng = random.Random(self.a.seed + 7)
        blind = rng.sample(names, len(names))
        ids = {n: f"C{i + 1:02d}" for i, n in enumerate(blind)}
        pd = self.work / "predict"
        shutil.rmtree(pd, ignore_errors=True)
        (pd / "tasks").mkdir(parents=True)
        (pd / "candidates").mkdir()
        ad = C.adapter()
        for t in self.tasks:
            (pd / "tasks" / f"{t.replace('/', '__')}.md").write_text(f"task id: {t}\n\n" + ad.task_prompt(t)[:8000])
        jdump(pd / "baseline.json", {t: round(v, 1) for t, v in self.task_means(self.S["base_tags"]).items()})
        base = C.base_harness()
        for n in names:
            (pd / "candidates" / f"{ids[n]}.diff").write_text(tree_diff(base, self.cand_dir(n) / "harness"))
        print(f"[predict] {len(names)} blinded candidates x {len(self.tasks)} tasks", flush=True)
        C.improver_session(PREDICT_PROMPT.replace("{n_cand}", str(len(names))).replace("{n_task}", str(len(self.tasks))),
                           pd, log=pd / "session.json", timeout=self.a.session_timeout)
        P = jload(pd / "predictions.json")
        ok = isinstance(P, dict) and all(isinstance(P.get(ids[n]), dict) for n in names)
        if not ok:
            raise SystemExit(f"predictions.json missing or incomplete in {pd}; rerun `predict` "
                             "(or pass --no-predict to eval without it)")
        raw = (pd / "predictions.json").read_bytes()
        pred = {n: {t: float(P[ids[n]].get(t)) for t in self.tasks if isinstance(P[ids[n]].get(t), (int, float))}
                for n in names}
        jdump(self.work / "predictions.json", {"blind_ids": ids, "predicted_delta": pred})
        self.mark("predict", predictions_sha256=hashlib.sha256(raw).hexdigest(),
                  predictions_frozen_at=time.strftime("%Y-%m-%dT%H:%M:%S"))

    # 5
    def eval(self) -> None:
        if not self.S.get("predictions_sha256") and not self.a.no_predict:
            raise SystemExit("predictions are not frozen yet: run `predict` first (or pass --no-predict)")
        names = self.cands()
        print(f"[eval] {len(names)} candidates x {len(self.tasks)} tasks", flush=True)
        jobs = [("screen", self.screen_tag(n, r), self.cand_dir(n) / "harness", t)
                for n in names for r in range(self.a.screen_runs) for t in self.tasks]
        run_jobs(jobs, self.a.workers, self.a.seed + 1)
        self.mark("eval")

    # 6
    def rejudge(self, tags: list[str] | None = None) -> None:
        tags = tags or (self.S["base_tags"] + [t for n in self.cands() for t in self.screen_tags(n)]
                        + self.S.get("confirm_tags", []))
        done = set(self.S.get("rejudged_tags", []))
        todo = [t for t in tags if t not in done]
        if not todo or self.a.judge_reps <= 0:
            print("[rejudge] nothing to do", flush=True)
            return
        print(f"[rejudge] {len(todo)} tags x {self.a.judge_reps} reps", flush=True)
        r = subprocess.run([sys.executable, str(LAB / "rejudge.py"), "--tags", ",".join(todo),
                            "--reps", str(self.a.judge_reps), "--workers", str(self.a.judge_workers)])
        if r.returncode != 0:
            raise SystemExit("rejudge failed; rerun the stage (finished judgements are kept)")
        self.S["rejudged_tags"] = sorted(done | set(todo))
        self.mark("rejudge")

    # 7
    def confirm(self) -> None:
        an = self.analysis(final=False)
        props = [c for c in an["candidates"] if c["condition"] not in ("control",)]
        top = [c["name"] for c in sorted(props, key=lambda c: -c["gain"])[: self.a.confirm_top]]
        top = self.S.get("confirm_names") or top
        tags = [f"scr_{n}_c{i}" for n in top for i in range(1, self.a.confirm_runs + 1)]
        print(f"[confirm] {top} x {self.a.confirm_runs} runs", flush=True)
        jobs = [("screen", f"scr_{n}_c{i}", self.cand_dir(n) / "harness", t)
                for n in top for i in range(1, self.a.confirm_runs + 1) for t in self.tasks]
        run_jobs(jobs, self.a.workers, self.a.seed + 2)
        self.S["confirm_names"], self.S["confirm_tags"] = top, tags
        self.save()
        self.rejudge(tags)
        self.mark("confirm")

    # ------------------------------------------------------------ analysis
    def run_scores(self) -> dict[str, list[tuple[str, float]]]:
        """tag -> [(task, score in points)], each run averaged over its judgements by --judge."""
        rj = defaultdict(dict)
        p = C.RESULTS / "rejudge.jsonl"
        if p.is_file():
            for l in p.read_text().splitlines():
                try:
                    r = json.loads(l)
                except json.JSONDecodeError:
                    continue
                if r.get("score") is not None and (not self.a.judge or r.get("judge") == self.a.judge):
                    rj[r["run_dir"]][(r.get("judge"), r.get("rep"))] = 100 * r["score"]
        last = {}
        for r in log_rows():
            if r.get("score") is not None:
                last[(r["tag"], r["task"], r.get("run_dir"))] = r
        out = defaultdict(list)
        for (tag, task, rd), r in last.items():
            xs = list(rj.get(rd, {}).values())
            out[tag].append((task, st.mean(xs) if xs else 100 * r["score"]))
        return out

    def task_means(self, tags: list[str], rs=None) -> dict[str, float]:
        rs = rs or self.run_scores()
        per = defaultdict(list)
        for tg in tags:
            for t, s in rs.get(tg, []):
                if t in self.tasks:
                    per[t].append(s)
        return {t: st.mean(v) for t, v in per.items()}

    def analysis(self, final: bool = True) -> dict:
        rs = self.run_scores()
        btags = self.S["base_tags"]
        base = self.task_means(btags, rs)
        # run-level noise: per-task variance across baseline runs (each run already judge-averaged)
        per = defaultdict(list)
        for tg in btags:
            for t, s in rs.get(tg, []):
                per[t].append(s)
        v_run = st.mean([st.variance(v) for v in per.values() if len(v) > 1] or [float("nan")])
        n = len(self.tasks)
        se_own = math.sqrt(v_run / (n * self.a.screen_runs))  # a candidate's screen mean vs a fixed baseline
        se_base = math.sqrt(v_run / (n * max(1, len(btags))))
        metas = {n_: jload(self.cand_dir(n_) / "meta.json") for n_ in self.cands()}
        pred = (jload(self.work / "predictions.json") or {}).get("predicted_delta", {})
        cands = []
        for name, m in metas.items():
            sc = self.task_means(self.screen_tags(name), rs)
            d = {t: sc[t] - base[t] for t in self.tasks if t in sc and t in base}
            if not d:
                continue
            row = {"name": name, "condition": m["condition"], "n": len(d),
                   "gain": round(st.mean(d.values()), 2), "ci95": boot_ci(list(d.values())),
                   "per_task": {t: round(x, 1) for t, x in d.items()}}
            ctags = [t for t in self.S.get("confirm_tags", []) if t.startswith(f"scr_{name}_c")]
            if ctags:
                cm = self.task_means(ctags, rs)
                cd = [cm[t] - base[t] for t in self.tasks if t in cm and t in base]
                row.update({"confirm_gain": round(st.mean(cd), 2), "confirm_ci95": boot_ci(cd),
                            "confirm_runs": len(ctags)})
            cands.append(row)
        props = [c for c in cands if c["condition"] not in ("control",)]
        gains = [c["gain"] for c in props]
        k = len(gains)
        # selection null: max of k independent null gains (own noise + shared baseline noise)
        rng = random.Random(self.a.seed)
        sims_max, sims_var = [], []
        for _ in range(4000):
            b = rng.gauss(0, se_base)
            g = [b + rng.gauss(0, se_own) for _ in range(max(k, 2))]
            sims_max.append(max(g))
            sims_var.append(st.variance(g))
        sims_max.sort()
        sims_var.sort()
        var_obs = st.variance(gains) if k > 1 else float("nan")
        het = {"var_gains": round(var_obs, 2), "noise_var": round(se_own ** 2, 2),
               "excess_var": round(var_obs - se_own ** 2, 2),
               "true_sd_est": round(math.sqrt(max(0.0, var_obs - se_own ** 2)), 2),
               "null_var_p95": round(sims_var[int(0.95 * len(sims_var))], 2)}
        het["beyond_noise"] = bool(k > 1 and var_obs > het["null_var_p95"])
        # true SD of effects this screen detects about half the time (smaller spreads look like noise)
        het["detectable_sd_50"] = round(math.sqrt(max(0.0, het["null_var_p95"] - se_own ** 2)), 2)
        sel_null_p95 = round(sims_max[int(0.95 * len(sims_max))], 2)
        by = lambda cond: [c["gain"] for c in cands if c["condition"] == cond]
        tr, sc_ = by("traces"), by("scores")
        matched = [next(c["gain"] for c in cands if c["name"] == f"tr{i}") -
                   next(c["gain"] for c in cands if c["name"] == f"sc{i}")
                   for i in range(1, 10) if {f"tr{i}", f"sc{i}"} <= {c["name"] for c in cands}]
        conds = {cond: {"n": len(by(cond)), "mean_gain": round(st.mean(by(cond)), 2) if by(cond) else None}
                 for cond in ("traces", "scores", "expert", "pilot", "control")}
        # prediction quality (pre-registered); controls other than canary carry no signal to predict
        xs, ys, cx, cy = [], [], [], []
        for c in cands:
            p = pred.get(c["name"], {})
            if c["name"] == "placebo" or not p:
                continue
            pairs = [(p[t], c["per_task"][t]) for t in c["per_task"] if t in p]
            xs += [a for a, _ in pairs]
            ys += [b for _, b in pairs]
            if pairs:
                cx.append(st.mean(a for a, _ in pairs))
                cy.append(c["gain"])
        rho_cell, rho_cand = spearman(xs, ys), spearman(cx, cy)
        conf = [c for c in cands if "confirm_gain" in c]
        shrink = (round(st.mean(c["confirm_gain"] for c in conf) / st.mean(c["gain"] for c in conf), 2)
                  if conf and st.mean(c["gain"] for c in conf) > 0 else None)
        best = max(conf, key=lambda c: c["confirm_gain"]) if conf else None
        canary = next((c for c in cands if c["name"] == "canary"), None)
        placebo = next((c for c in cands if c["name"] == "placebo"), None)
        verdict = {
            "power_ok": se_own <= 2.5,
            "canary_flag": bool(canary and canary["gain"] > max(3.0, 2 * se_own)),
            "placebo_ok": bool(placebo is None or abs(placebo["gain"]) <= 2.5 * math.hypot(se_own, se_base)),
            "confirmed_plus5": bool(best and best["confirm_gain"] >= 5 and best["confirm_ci95"][0] > 0),
            "heterogeneity": het["beyond_noise"],
            "evaluator_viable": bool(rho_cand is not None and rho_cand >= 0.4) or bool(rho_cell is not None and rho_cell >= 0.4),
        }
        verdict["no_dial"] = final and bool(conf) and not verdict["confirmed_plus5"] and not verdict["heterogeneity"]
        verdict["evaluator_bottleneck"] = bool(verdict["heterogeneity"] and shrink is not None and shrink < 0.5)
        verdict["proposer_bottleneck"] = bool(verdict["power_ok"] and not verdict["heterogeneity"]
                                              and max(gains or [0]) <= sel_null_p95)
        return {"n_tasks": n, "base_tags": btags, "base_mean": round(st.mean(base.values()), 2) if base else None,
                "run_sd": round(math.sqrt(v_run), 2), "se_one_run": round(se_own, 2),
                "se_baseline": round(se_base, 2), "selection_null_p95": sel_null_p95,
                "heterogeneity": het, "conditions": conds,
                "traces_minus_scores_matched": {"n": len(matched), "mean": round(st.mean(matched), 2) if matched else None,
                                                "diffs": [round(x, 2) for x in matched]},
                "prediction": {"spearman_cells": None if rho_cell is None else round(rho_cell, 3),
                               "spearman_candidates": None if rho_cand is None else round(rho_cand, 3),
                               "n_cells": len(xs), "sha256": self.S.get("predictions_sha256")},
                "confirm_shrinkage": shrink, "verdict": verdict,
                "candidates": sorted(cands, key=lambda c: -c["gain"])}

    def analyze(self) -> None:
        an = self.analysis()
        jdump(self.work / "analysis.json", an)
        v = an["verdict"]
        L = [f"# Viability screen ({len(an['candidates'])} candidates, {an['n_tasks']} tasks)", "",
             f"Baseline mean {an['base_mean']} over {len(an['base_tags'])} runs; run SD {an['run_sd']}; "
             f"SE of a candidate's screen gain {an['se_one_run']} (want <= 2.5); best-of-k selection null p95 "
             f"+{an['selection_null_p95']}.", "",
             "| candidate | condition | screen gain | 95% CI | confirm gain | 95% CI |", "|---|---|---|---|---|---|"]
        for c in an["candidates"]:
            L.append(f"| {c['name']} | {c['condition']} | {c['gain']:+.1f} | {c['ci95']} | "
                     f"{c.get('confirm_gain', '')} | {c.get('confirm_ci95', '')} |")
        h = an["heterogeneity"]
        L += ["", f"Heterogeneity: variance of proposal gains {h['var_gains']} vs noise {h['noise_var']} "
                  f"(null p95 {h['null_var_p95']}); estimated true SD of effects {h['true_sd_est']}.",
              f"Condition means: {json.dumps({k: c['mean_gain'] for k, c in an['conditions'].items()})}; "
              f"traces minus scores (matched subsets) {an['traces_minus_scores_matched']['mean']}.",
              f"Pre-registered prediction rank correlation: candidates {an['prediction']['spearman_candidates']}, "
              f"cells {an['prediction']['spearman_cells']}.",
              f"Screen-to-confirm shrinkage (confirm/screen gain of the top picks): {an['confirm_shrinkage']}.", "",
              "## Verdict", ""]
        lines = {
            "power_ok": "measurement precise enough to see +5 (SE <= 2.5)",
            "placebo_ok": "placebo (unchanged harness) within noise",
            "canary_flag": "CANARY WON: the judge rewards claimed compliance; fix judging before optimising",
            "confirmed_plus5": "a candidate confirmed at >= +5 on fresh runs",
            "heterogeneity": "candidates differ by more than noise (there is a dial)",
            "no_dial": f"NO DIAL DETECTED: nothing confirmed at +5 and no spread beyond noise. The screen sees "
                       f"effect spreads with SD >= ~{an['heterogeneity']['detectable_sd_50']} about half the time; "
                       "smaller real effects need more --screen-runs or tasks",
            "evaluator_bottleneck": "dial exists but screen winners shrink on re-test -> invest in evaluation "
                                    "(more runs/judges, an evaluator model)",
            "proposer_bottleneck": "measurement is precise but proposals do not move scores -> invest in the "
                                   "proposer (stronger improver, trained curator), not the evaluator",
            "evaluator_viable": "the improver's own predictions rank effects (Spearman >= 0.4) -> evaluator "
                                "world model is worth building",
        }
        for k_, txt in lines.items():
            L.append(f"- [{'x' if v.get(k_) else ' '}] {txt}")
        (self.work / "report.md").write_text("\n".join(L) + "\n")
        print("\n".join(L), flush=True)
        self.mark("analyze")

    def plan(self) -> None:
        a = self.a
        new_base = len([t for t in self.base_tags() if t.startswith("scr_base_")])
        n_prop = a.n_traces + a.n_scores + a.n_expert + 6
        runs = {"baseline": new_base * len(self.tasks), "learn": a.learn_tasks * a.k,
                "eval": n_prop * len(self.tasks) * a.screen_runs, "confirm": a.confirm_top * a.confirm_runs * len(self.tasks)}
        judged = len(self.base_tags()) * len(self.tasks) + runs["eval"] + runs["confirm"]
        sessions = a.n_traces + a.n_scores + a.n_expert + 1
        print(json.dumps({"agent_runs": runs, "agent_runs_total": sum(runs.values()),
                          "improver_sessions": sessions,
                          "extra_judge_passes": judged * a.judge_reps,
                          "note": "each run is also judged once when it finishes; a judge pass is ~9 judge calls",
                          "usd_estimate": round(sum(runs.values()) * a.usd_per_run + judged * a.judge_reps
                                                * a.usd_per_judgement, 0) if a.usd_per_run else None}, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["plan", "all"] + STAGES)
    ap.add_argument("--work", default=str(C.RESULTS / "screen"))
    ap.add_argument("--tasks-file", default=str(LAB / "jb_subset12.json"))
    ap.add_argument("--base-tags", default="", help="existing plain-agent tags on these tasks to reuse")
    ap.add_argument("--base-runs", type=int, default=3, help="total baseline runs incl. reused tags")
    ap.add_argument("--learn-tasks", type=int, default=6)
    ap.add_argument("--k", type=int, default=2, help="learning rollouts per task")
    ap.add_argument("--subset-size", type=int, default=4, help="learning tasks shown to each curator")
    ap.add_argument("--n-traces", type=int, default=6)
    ap.add_argument("--n-scores", type=int, default=4)
    ap.add_argument("--n-expert", type=int, default=2)
    ap.add_argument("--judge-reps", type=int, default=2, help="extra judgements per run (3 in total)")
    ap.add_argument("--judge", default="", help="judge name in rejudge.jsonl to average (default: all)")
    ap.add_argument("--screen-runs", type=int, default=2, help="runs per candidate in the screen")
    ap.add_argument("--confirm-top", type=int, default=3)
    ap.add_argument("--confirm-runs", type=int, default=2)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--improver-workers", type=int, default=2)
    ap.add_argument("--judge-workers", type=int, default=4)
    ap.add_argument("--session-timeout", type=int, default=2400)
    ap.add_argument("--no-predict", action="store_true", help="evaluate without frozen predictions")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--usd-per-run", type=float, default=0.0)
    ap.add_argument("--usd-per-judgement", type=float, default=0.0)
    a = ap.parse_args()
    s = Screen(a)
    if a.stage == "plan":
        return s.plan()
    for stage in (STAGES if a.stage == "all" else [a.stage]):
        if a.stage == "all" and stage in s.S["stages_done"] and stage not in ("rejudge", "analyze"):
            print(f"[{stage}] done", flush=True)
            continue
        getattr(s, stage)()


if __name__ == "__main__":
    main()
