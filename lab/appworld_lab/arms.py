"""Arms of the parallel program on AppWorld (plain GLM-5.3 agent), one launcher, each with --dry-run.

All arms score against graded runs (AppWorld's own tests, or the arm's stated stand-in) and log
every graded run to the shared run log. Counts of graded runs and dollars are in each result.

  a1   Verifier-gated harness search: judge (the grader), critic (diagnoses failures), proposer
       (typed playbook edits with ids), keep gate (paired gain on validation tasks must clear a
       noise floor measured from seed variance, at most one task may regress).
  a12  A1 ablations, one search each: full, no gate, no critic, flat memory, narrow, wide scope.
  a5   Sample efficiency: A1 with diverse task selection in embedding space, several proposals
       per step screened by the A2 world model (or A3 retrieval), successive halving on growing
       validation subsets. Target: 80% of the full-budget gain with 20% of the graded runs.
  a6   Noisy learned judge: A1 guided by a cheap learned judge (gold tests hidden from critic,
       proposer and gate), and an injected-noise curve (gold + N(0, sigma)). --env tau2 runs it
       on tau2-bench (lab/appworld_lab/tau2env.py).
  a8   Synthetic tasks: tasks with executable checks generated from train-task apps
       (synth.py); A1 searches on real + synthetic tasks at the same number of real graded runs.
  a11  Meta-level RSI: meta-edits to A1's improver (prompt variant, gate threshold, edit scope,
       information shown), each scored by the held-out-fold gain of the harness its inner search
       finds. --inner-scorer wm scores inner loops with the A2 world model instead of real runs.
  a2   Latent world model on logged edits (worldmodel.py).   a3  retrieval predictor.
  a9   Reward variants on the same logged edits (rewards.py).

    python lab/appworld_lab/arms.py a1 --dry-run
    python lab/appworld_lab/arms.py a1 --train 50 --steps 6 --final-seeds 3 --tag a1_pilot
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aw  # noqa: E402

# ----------------------------------------------------------------------------- environments


def logged_train_runs(env, report: dict | None = None) -> list[dict]:
    """Logged runs of this environment's own benchmark, train-split tasks only."""
    import worldmodel
    return worldmodel.load_runs(aw.agent.RUNS / env.name / "runs.jsonl", allowed_tasks=env.tasks("train"),
                                benchmark=getattr(env, "benchmark", env.name), report=report)


class AppWorldEnv:
    name = "appworld"
    benchmark = "appworld"

    def __init__(self, a):
        self.a = a

    def tasks(self, split: str) -> list[str]:
        return aw.task_ids(split)

    def dev_tasks(self, n: int, seed: int = 0) -> list[str]:
        return aw.task_ids("dev", n, seed)

    def instruction(self, task: str) -> str:
        if task.startswith("synth:"):
            return self.synth[task]["instruction"]
        if not hasattr(self, "_instr"):
            self._instr = {}
        if task not in self._instr:
            from appworld.task import Task
            self._instr[task] = Task.load(task_id=task).instruction
        return self._instr[task]

    def run(self, jobs: list[dict]) -> list[dict]:
        """jobs: {task, seed, harness, tag, arm, parent, diff}. Synthetic tasks map to their base world."""
        kws, back = [], {}
        for j in jobs:
            kw = dict(task_id=j["task"], tag=j["tag"], harness=j["harness"], arm=j["arm"], seed=j["seed"],
                      max_steps=self.a.max_steps, parent=j.get("parent"), edit_diff=j.get("diff"))
            if j["task"].startswith("synth:"):
                s = self.synth[j["task"]]
                kw.update(task_id=s["base_task"], instruction_override=s["instruction"], check_code=s["check"])
                back[(s["base_task"], s["instruction"])] = j["task"]
            kws.append(kw)
        recs = aw.run_many(kws, self.a.workers, self.a.budget_usd)
        out = []
        for r in recs:
            if r.get("synthetic"):
                r = dict(r, task=back.get((r["task"], r.get("instruction")), r["task"]))
            out.append(r)
        return out

    synth: dict = {}


# ------------------------------------------------------------------------------ scorers (judge)
class Scorer:
    """What the search optimises. 'gold' = AppWorld's tests; 'noisy' = gold + N(0, sigma);
    'learned' = a ridge model on trajectory/instruction embeddings, trained on logged runs
    (gold hidden from the search); 'wm' = A2 world-model prediction (no runs; A11)."""

    def __init__(self, kind: str = "gold", sigma: float = 0.0, seed: int = 0, train_runs: list | None = None):
        self.kind, self.sigma, self.rng = kind, sigma, random.Random(seed)
        self.model = None
        if kind == "learned":
            import numpy as np
            from sklearn.linear_model import Ridge
            rows = [r for r in (train_runs or []) if r.get("trajectory")]
            self.mean = float(np.mean([r["score"] for r in rows])) if rows else 0.5
            if len(rows) >= 8:
                self.model = Ridge(alpha=3.0).fit(aw.embed([self._text(r) for r in rows]), [r["score"] for r in rows])
            self.n_train = len(rows)

    @staticmethod
    def _text(r: dict) -> str:
        p = Path(r["trajectory"])
        steps = [json.loads(l) for l in p.read_text().splitlines()][-4:] if p.is_file() else []
        tail = "\n".join(f"{s.get('code') or ''}\n{(s.get('output') or '')[:400]}" for s in steps)
        return f"{r.get('instruction', '')}\n{tail}"

    def score(self, r: dict) -> float:
        if self.kind == "gold":
            return r["score"]
        if self.kind == "noisy":
            return min(1.0, max(0.0, r["score"] + self.rng.gauss(0, self.sigma)))
        if self.kind == "learned":
            if self.model is None:
                return self.mean
            return float(min(1.0, max(0.0, self.model.predict(aw.embed([self._text(r)]))[0])))
        raise ValueError(self.kind)

    def view_recs(self, recs: list[dict]) -> list[dict]:
        """Records as the search sees them: scorer scores; gold test results hidden unless gold."""
        if self.kind == "gold":
            return recs
        return [dict(r, score=self.score(r), tests=[]) for r in recs]


# ------------------------------------------------------------------------------- the playbook
def render(pb: dict) -> str:
    out = []
    if pb["rules"]:
        out.append("# Rules\n" + "\n".join(f"- [{b['id']}] {b['text']}" for b in pb["rules"]))
    for s in pb["sections"]:
        out.append(f"# {s['title']}\n{s['body']}")
    return "\n\n".join(out)


SCOPES = {
    "narrow": ("at most 1 edit; only ADD or MODIFY or RETIRE of a single rule (one sentence, under 40 words)", 1,
               {"ADD", "MODIFY", "RETIRE"}),
    "wide": ("at most 3 edits; ADD / MODIFY / RETIRE rules, or ADD_SECTION / REPLACE_SECTION for a multi-step "
             "procedure (title + body, under 200 words)", 3, {"ADD", "MODIFY", "RETIRE", "ADD_SECTION", "REPLACE_SECTION"}),
}


def apply_edits(pb: dict, edits: list[dict], step: int, scope: str) -> tuple[dict, list[dict]]:
    pb = copy.deepcopy(pb)
    _, max_n, allowed = SCOPES[scope]
    done = []
    for e in edits[:max_n]:
        op = str(e.get("op", "")).upper()
        if op not in allowed:
            continue
        if op == "ADD" and e.get("text"):
            rid = f"E{step}.{len(done) + 1}"
            pb["rules"].append({"id": rid, "text": str(e["text"])[:400]})
            done.append({**e, "id": rid})
        elif op == "MODIFY":
            for b in pb["rules"]:
                if b["id"] == e.get("id") and e.get("text"):
                    b["text"] = str(e["text"])[:400]
                    done.append(e)
        elif op == "RETIRE":
            n0 = len(pb["rules"])
            pb["rules"] = [b for b in pb["rules"] if b["id"] != e.get("id")]
            if len(pb["rules"]) < n0:
                done.append(e)
        elif op in ("ADD_SECTION", "REPLACE_SECTION") and e.get("title") and e.get("body"):
            pb["sections"] = [s for s in pb["sections"] if s["title"] != e["title"]]
            pb["sections"].append({"title": str(e["title"])[:80], "body": str(e["body"])[:1500]})
            done.append(e)
    return pb, done


CRITIC = """You are the critic in a harness-improvement loop. An AI agent operates apps through Python
code (AppWorld) for a person. Here are its recent attempts:

{evidence}

For each failed or partly failed attempt, say in one line WHY it failed, grounded in its steps
(not a restatement of the task). Then list the 3-5 most important general failure patterns.
Reply with a ```json block: {{"per_task": ["..."], "patterns": ["..."]}}"""

PROPOSER_PROMPTS = [
    # 0: default
    """You are the proposer in a verifier-gated loop that improves an AI agent's harness (guidance it
always reads). The agent operates apps through Python code (AppWorld).

Current harness:
<<<
{harness}
>>>

{diagnosis}

Edit history (earlier proposals and what happened to them):
{history}

Propose edits that fix GENERAL failure patterns and transfer to other tasks. Never mention a
specific task, person or value. Allowed: {scope}. Rules are referenced by their [id].
Reply with a ```json block: {{"edits": [{{"op": "ADD", "text": "..."}}, {{"op": "MODIFY", "id": "E1.1",
"text": "..."}}, {{"op": "RETIRE", "id": "E2.1"}}, {{"op": "ADD_SECTION", "title": "...", "body": "..."}}],
"rationale": "...", "predicted_effect": "..."}}""",
    # 1: contrastive, terse
    """Improve this AI agent's always-on guidance. It completes app tasks through Python code (AppWorld).
Guidance now:
<<<
{harness}
>>>
{diagnosis}
History:
{history}
Contrast what successful and failed attempts did differently and encode the difference as general
guidance. Allowed: {scope}. JSON only, in a ```json block: {{"edits": [...], "rationale": "..."}} with
ops ADD(text) / MODIFY(id,text) / RETIRE(id) / ADD_SECTION(title,body) / REPLACE_SECTION(title,body).""",
]

DRY_CRITIC = '```json\n{"per_task": ["did not page results"], "patterns": ["stops after the first page"]}\n```'
DRY_PROPOSE = '```json\n{"edits": [{"op": "ADD", "text": "Page through results until an empty page."}], "rationale": "dry"}\n```'


# ------------------------------------------------------------------------------ the A1 search
class Search:
    def __init__(self, env, a, tag: str, *, gate=True, critic=True, memory="structured", scope="wide",
                 info="trajectories", scorer: Scorer | None = None, threshold=1.0, prompt_variant=0,
                 select="random", halving=False, screen="none", proposals=1, train_tasks=None,
                 synth_tasks=None, inner_wm=None, max_real=None):
        self.env, self.a, self.tag = env, a, tag
        self.gate, self.critic, self.memory, self.scope, self.info = gate, critic, memory, scope, info
        self.scorer = scorer or Scorer("gold")
        self.threshold, self.prompt_variant = threshold, prompt_variant
        self.select, self.halving, self.screen, self.proposals = select, halving, screen, proposals
        self.inner_wm = inner_wm  # a predictors.Predictor: inner loop scored without real runs
        self.max_real = max_real if max_real is not None else getattr(a, "max_real", 0)
        self.rng, self.srng = random.Random(a.seed), random.Random(a.seed + 1)
        pool = train_tasks or sorted(self.rng.sample(env.tasks("train"), min(a.train, len(env.tasks("train")))))
        nv = max(2, int(len(pool) * a.val_frac))
        self.V, self.L = pool[:nv], pool[nv:]
        self.L_synth = list(synth_tasks or [])
        self.graded = 0
        self.real_graded = 0
        self.cost = 0.0
        self.work = aw.agent.RUNS / env.name / "search" / tag
        self.work.mkdir(parents=True, exist_ok=True)
        gs = getattr(a, "gate_subset", 0)
        self.Vg = self._diverse(self.V, gs) if gs and gs < len(self.V) else list(self.V)

    # -- helpers
    def _run(self, jobs):
        recs = self.env.run(jobs)
        self.graded += len(recs)
        self.real_graded += sum(1 for r in recs if not str(r["task"]).startswith("synth:"))
        self.cost += sum(r.get("cost_usage") or 0 for r in recs)
        return recs

    def _eval(self, h: Path | None, tasks, seeds, label, parent=None, diff=None):
        # Plain-agent runs get a per-search tag by default, so each search measures its own baseline.
        # A shared tag lets run_many resume from another search's rows: cheaper, but the searches are
        # then not independent. Opt in with --shared-baseline.
        shared = getattr(self.a, "shared_baseline", False)
        tag = (f"plain_{self.env.name}" if shared else f"{self.tag}_plain") if h is None else f"{self.tag}_{label}"
        jobs = [dict(task=t, seed=100 + s, harness=str(h) if h else None, tag=tag,
                     arm=self.tag.split("_")[0], parent=parent, diff=diff) for s in range(seeds) for t in tasks]
        return self._run(jobs)

    def _by_task(self, recs):
        per = {}
        for r in recs:
            per.setdefault(r["task"], []).append(self.scorer.score(r))
        return {t: aw.mean(v) for t, v in per.items()}

    def _diverse(self, cands: list[str], n: int) -> list[str]:
        """k-center greedy in embedding space over task instructions."""
        if n >= len(cands):
            return list(cands)
        import numpy as np
        X = aw.embed([self.env.instruction(t) for t in cands])
        chosen = [self.rng.randrange(len(cands))]
        d = 1 - X @ X[chosen[0]]
        while len(chosen) < n:
            i = int(np.argmax(d))
            chosen.append(i)
            d = np.minimum(d, 1 - X @ X[i])
        return [cands[i] for i in chosen]

    def _history(self, hist):
        if not hist:
            return "(none yet)"
        if self.memory == "flat":
            return "\n".join(f"- {e.get('op')} {e.get('text') or e.get('title') or e.get('id')}"
                             for h in hist for e in h.get("edits", []))
        return "\n".join(f"- step {h['step']}: {h['outcome']} (gain {h.get('gain')}, need {h.get('need')}): " +
                         "; ".join(f"{e.get('op')} {e.get('id', '')} {(e.get('text') or e.get('title') or '')[:120]}"
                                   for e in h.get("edits", [])) for h in hist)

    def _propose(self, pb, recs, hist, step) -> list[tuple[dict, list]]:
        seen = self.scorer.view_recs(recs)
        ev = aw.view(seen, self.info if self.scorer.kind == "gold" else
                     ("scores" if self.info == "scores" else self.info))
        diag = ""
        if self.critic:
            c = aw.llm.chat([{"role": "user", "content": CRITIC.format(evidence=ev[:50_000])}],
                            dry_reply=DRY_CRITIC, max_tokens=12000)
            self.cost += c["cost"]
            self._llm_log("critic", c)
            j = aw.json_block(c["text"]) or {}
            diag = "Critic's diagnosis:\n" + "\n".join(f"- {x}" for x in (j.get("patterns") or []) + (j.get("per_task") or []))
        else:
            diag = "Evidence:\n" + ev[:50_000]
        out = []
        for _ in range(self.proposals):
            for _try in range(2):  # one retry if the reply has no parseable edits
                p = aw.llm.chat([{"role": "user", "content": PROPOSER_PROMPTS[self.prompt_variant].format(
                    harness=render(pb) or "(empty)", diagnosis=diag, history=self._history(hist),
                    scope=SCOPES[self.scope][0])}], temperature=1.0, dry_reply=DRY_PROPOSE, max_tokens=12000)
                self.cost += p["cost"]
                self._llm_log("proposer", p)
                edits = (aw.json_block(p["text"]) or {}).get("edits") or []
                if edits:
                    break
            cand, done = apply_edits(pb, edits, step, self.scope)
            if done:
                out.append((cand, done))
        return out

    def _llm_log(self, role, r):
        with (self.work / "llm_log.jsonl").open("a") as fh:
            fh.write(json.dumps({"step": getattr(self, "step", None), "role": role, "text": r["text"],
                                 "completion_tokens": r.get("completion_tokens"), "cost": r["cost"]}) + "\n")

    def _screen(self, cands):
        if self.screen == "none" or len(cands) <= 1:
            return cands
        keep = max(1, len(cands) // 2)
        instr = [self.env.instruction(t) for t in self.V]
        scores = []
        for pb, _ in cands:
            txt = aw.diff(render(self.cur), render(pb))
            if self.screen == "wm":
                import worldmodel
                scores.append(aw.mean(worldmodel.WorldModel().predict(txt, instr)))
            else:  # a3: one retrieval-LLM call per candidate on a sample of tasks
                scores.append(self._a3_score(txt, instr[:3]))
        order = sorted(range(len(cands)), key=lambda i: -scores[i])
        return [cands[i] for i in order[:keep]]

    def _a3_score(self, edit_text, instrs):
        import worldmodel
        pairs = worldmodel.build_pairs(logged_train_runs(self.env))
        if len(pairs) < 5:
            return 0.0
        import numpy as np
        E = aw.embed([p["edit_text"] for p in pairs] + [edit_text])
        near = np.argsort(-(E[:-1] @ E[-1]))[:6]
        ex = "\n".join(f"- change: {pairs[j]['edit_text'][:400]!r} -> real change {pairs[j]['delta']:+.2f}" for j in near)
        r = aw.llm.chat([{"role": "user", "content": worldmodel.A3_PROMPT.format(
            examples=ex, edit=edit_text[:3000], task="; ".join(i[:150] for i in instrs))}], temperature=0.0,
            max_tokens=1500, dry_reply='```json\n{"delta": 0.01}\n```')
        self.cost += r["cost"]
        try:
            return float((aw.json_block(r["text"]) or {}).get("delta", 0.0))
        except (TypeError, ValueError):
            return 0.0

    def _halve(self, cands):
        """Successive halving on growing diverse subsets of V; returns the survivor's records."""
        if not self.halving or len(cands) <= 1:
            return cands[0] if cands else None, None
        n = max(1, self.a.halving_start)
        alive = list(range(len(cands)))
        hdirs = {i: aw.write_harness(self.work / f"halving_{self.step}_{i}", render(cands[i][0])) for i in alive}
        while len(alive) > 1:
            sub = self._diverse(self.Vg, min(n, len(self.Vg)))
            sc = {}
            for i in alive:
                recs = self._eval(hdirs[i], sub, 1, f"s{self.step}_h{i}", parent=self.cur_v,
                                  diff=aw.diff(render(self.cur), render(cands[i][0])))
                bt = self._by_task(recs)
                sc[i] = aw.mean(bt[t] - self.cur_V.get(t, 0) for t in bt)
            alive = sorted(alive, key=lambda i: -sc[i])[: max(1, len(alive) // 2)]
            if n >= len(self.Vg):
                break
            n = min(len(self.Vg), n * 2)
        return cands[alive[0]], None

    # -- the loop
    def run(self) -> dict:
        state_p = self.work / "state.json"
        S = json.loads(state_p.read_text()) if state_p.is_file() else None
        if S is None:
            base = self._eval(None, self.Vg, self.a.gate_seeds, "baseV")
            per = {}
            for r in base:
                per.setdefault(r["task"], []).append(self.scorer.score(r))
            var = aw.mean([((max(v) - min(v)) ** 2) / 2 if len(v) > 1 else None for v in per.values()])
            var = var if var == var else 0.04  # no repeat seeds: assume sd 0.2
            se = math.sqrt(2 * var / max(1, self.a.gate_seeds) / max(1, len(per)))
            S = {"pb": {"rules": [], "sections": []}, "cur_V": {t: aw.mean(v) for t, v in per.items()},
                 "floor": round(1.64 * se, 4), "step": 0, "hist": [], "cur_v": "plain"}
            state_p.write_text(json.dumps(S, indent=1))
        self.cur, self.cur_V, self.cur_v = S["pb"], S["cur_V"], S["cur_v"]
        self.real_graded = max(self.real_graded, S.get("real_graded", 0))
        last_L = {}
        for step in range(S["step"] + 1, self.a.steps + 1):
            self.step = step
            if self.max_real and self.real_graded >= self.max_real:
                print(f"[{self.tag}] real-run budget {self.max_real} reached", flush=True)
                break
            if self.a.budget_usd and self.cost >= self.a.budget_usd:
                print(f"[{self.tag}] budget reached", flush=True)
                break
            cur_dir = aw.write_harness(self.work / f"cur_{step:02d}", render(self.cur))
            pool = list(self.L)
            if self.select == "diverse":
                batch = self._diverse(pool, min(self.a.batch, len(pool)))
            else:
                pool = sorted(pool, key=lambda t: (last_L.get(t, -1) >= 0.99, last_L.get(t, -1) >= 0, self.rng.random()))
                batch = sorted(pool[: self.a.batch])
            if self.L_synth:  # A8: synthetic tasks ride on top of the same real batch (equal real runs)
                batch += sorted(self.srng.sample(self.L_synth, min(self.a.batch, len(self.L_synth))))
            recs = self._eval(cur_dir if render(self.cur) else None, batch, self.a.k, f"s{step}_learn")
            last_L.update(self._by_task(recs))
            cands = self._propose(self.cur, recs, S["hist"], step)
            rec = {"step": step, "batch": batch}
            if not cands:
                rec.update(outcome="no valid edit", edits=[])
            else:
                if self.inner_wm is not None:  # predictor ranks the proposals; best one goes forward
                    preds = [self.inner_wm.predict(aw.diff(render(self.cur), render(c)), self.V) for c, _ in cands]
                    bi = max(range(len(cands)), key=lambda i: aw.mean(preds[i]))
                    cands, pred = [cands[bi]], preds[bi]
                else:
                    cands = self._screen(cands)
                (cand, done), _ = self._halve(cands)
                text_c = render(cand)
                d = aw.diff(render(self.cur), text_c)
                h = aw.write_harness(self.work / f"cand_{step:02d}", text_c)
                rec["edits"] = done
                if self.inner_wm is not None:  # predicted deltas are shrunk: accept if predicted gain > 0
                    gain = aw.mean(pred)
                    regress = 0
                elif not self.gate:
                    gain, regress = None, 0
                else:
                    res = self._eval(h, self.Vg, self.a.gate_seeds, f"s{step}_gate", parent=self.cur_v, diff=d)
                    bt = self._by_task(res)
                    diffs = [bt[t] - self.cur_V[t] for t in bt if t in self.cur_V]
                    gain = aw.mean(diffs) if diffs else None
                    regress = sum(1 for x in diffs if x < -0.25)
                need = S["floor"] * self.threshold
                ok = (not self.gate) or (gain is not None and gain > 0 and regress <= 1 and
                                         (self.inner_wm is not None or gain >= need))
                rec.update(gain=None if gain is None else round(gain, 4), need=round(need, 4), regressions=regress,
                           outcome="accepted" if ok else "rejected")
                if ok:
                    self.cur = cand
                    self.cur_v = aw.agent.harness_version(str(h))
                    if self.gate and self.inner_wm is None:
                        self.cur_V = {**self.cur_V, **bt}
            S["hist"].append(rec)
            S.update(pb=self.cur, cur_V=self.cur_V, cur_v=self.cur_v, step=step, real_graded=self.real_graded)
            state_p.write_text(json.dumps(S, indent=1))
            print(f"[{self.tag}] step {step}: {rec['outcome']} gain={rec.get('gain')} need={rec.get('need')} "
                  f"graded={self.graded} ${self.cost:.3f}", flush=True)
        final = aw.write_harness(self.work / "final", render(self.cur))
        out = {"tag": self.tag, "steps": S["step"], "accepted": sum(h["outcome"] == "accepted" for h in S["hist"]),
               "floor": S["floor"], "final_harness_chars": len(render(self.cur)), "graded_runs_search": self.graded,
               "real_graded_runs_search": self.real_graded}
        if self.a.final_dev:
            dev = self.env.dev_tasks(self.a.final_dev, self.a.seed)
            pr = self._eval(None, dev, self.a.final_seeds, "final_plain")
            fr = self._eval(final if render(self.cur) else None, dev, self.a.final_seeds, "final_harness",
                            parent="plain", diff=aw.diff("", render(self.cur)))
            pb, fb = aw.by_task(pr), aw.by_task(fr)  # final evaluation always uses gold tests
            d = [fb[t] - pb[t] for t in fb if t in pb]
            out.update(dev_tasks=len(dev), final_seeds=self.a.final_seeds, plain_dev=round(aw.mean(pb.values()), 4),
                       harness_dev=round(aw.mean(fb.values()), 4), gain_dev=round(aw.mean(d), 4) if d else None,
                       gain_ci95=boot(d),
                       final_pairs={f"{r['task']}|{r['seed']}": {"success": bool(r.get("success")), "score": r["score"]}
                                    for r in fr},
                       plain_pairs={f"{r['task']}|{r['seed']}": {"success": bool(r.get("success")), "score": r["score"]}
                                    for r in pr})
        out.update(graded_runs_total=self.graded, cost_usage=round(self.cost, 4))
        (self.work / "result.json").write_text(json.dumps(out, indent=1))
        return out


def boot(d, n=4000, seed=0):
    if len(d) < 2:
        return None
    rng = random.Random(seed)
    ms = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(n))
    return [round(ms[int(0.025 * n)], 4), round(ms[int(0.975 * n)], 4)]


# ---------------------------------------------------------------------------------- arm runners
def arm_a1(a, env):
    return Search(env, a, a.tag or "a1").run()


ABLATIONS = {"full": {}, "nogate": {"gate": False}, "nocritic": {"critic": False},
             "flatmem": {"memory": "flat"}, "narrow": {"scope": "narrow"}, "wide": {"scope": "wide"}}


def arm_a12(a, env):
    res = {}
    for name in a.ablations.split(","):
        res[name] = Search(env, a, f"{a.tag or 'a12'}_{name}", **ABLATIONS[name]).run()
    return res


def arm_a5(a, env):
    """Sample-efficient search vs the full-budget A1 result (pass --full-result from an A1 run)."""
    a5 = copy.copy(a)
    a5.batch, a5.gate_seeds, a5.gate_subset = a.a5_batch, a.a5_gate_seeds, a.a5_gate
    r = Search(env, a5, a.tag or "a5", select="diverse", halving=True, screen=a.screen,
               proposals=a.proposals).run()
    if a.full_result and Path(a.full_result).is_file():
        full = json.loads(Path(a.full_result).read_text())
        if full.get("gain_dev") and r.get("gain_dev") is not None:
            r["gain_fraction_of_full"] = round(r["gain_dev"] / full["gain_dev"], 3) if full["gain_dev"] else None
            r["graded_fraction_of_full"] = round(r["graded_runs_search"] / max(1, full["graded_runs_search"]), 3)
            r["target_met"] = bool(r["gain_fraction_of_full"] and r["gain_fraction_of_full"] >= 0.8
                                   and r["graded_fraction_of_full"] <= 0.2)
    return r


def arm_a6(a, env):
    import worldmodel
    res = {}
    # the learned judge trains on logged gold-graded runs of the same benchmark
    # the shared log also holds final evaluations on dev tasks: keep only train-split rows
    import split_guard
    guard = {}
    train_runs = logged_train_runs(env, report=guard)
    split_guard.assert_train_only(train_runs, env.tasks("train"))
    res["learned"] = Search(env, a, f"{a.tag or 'a6'}_learned",
                            scorer=Scorer("learned", train_runs=train_runs, seed=a.seed)).run()
    res["learned"]["judge_train_runs"] = len(train_runs)
    res["learned"]["judge_split_guard"] = guard
    for s in [float(x) for x in a.noise.split(",") if x]:
        res[f"noise_{s}"] = Search(env, a, f"{a.tag or 'a6'}_noise{str(s).replace('.', 'p')}",
                                   scorer=Scorer("noisy", sigma=s, seed=a.seed)).run()
    res["curve"] = [(k, v.get("gain_dev")) for k, v in res.items() if k.startswith("noise_")]
    return res


def arm_a8(a, env):
    import synth
    pool = sorted(random.Random(a.seed).sample(env.tasks("train"), min(a.train, len(env.tasks("train")))))
    gen = synth.generate(pool, a.synthetic, seed=a.seed)
    env.synth = {s["id"]: s for s in gen}
    res = {"synthetic_generated": len(gen), "synthetic_valid": sum(1 for s in gen if s.get("valid"))}
    real_only = Search(env, a, f"{a.tag or 'a8'}_real", train_tasks=pool).run()
    mixed = Search(env, a, f"{a.tag or 'a8'}_mixed", train_tasks=pool,
                   synth_tasks=[s["id"] for s in gen if s.get("valid")]).run()
    res.update(real=real_only, mixed=mixed,
               note="equal real graded runs: both searches use the same real learning batches and gate; the "
                    "mixed search's batches also include synthetic tasks (counted separately)")
    return res


META_SPACE = {"prompt_variant": [0, 1], "threshold": [0.5, 1.0, 2.0], "scope": ["narrow", "wide"],
              "info": ["trajectories", "summaries", "scores"]}


def arm_a11(a, env):
    """Meta-level search over improver settings. Each config's inner search runs on a train fold and
    is scored by real runs on the held-out fold. --inner-scorer real gates inner edits with real
    runs; any predictor kind (a2, a3, cos_fail, cos_traj; 'wm' = the saved A2 model) ranks
    --proposals candidates and accepts the best if its predicted gain is > 0, with no real runs.
    --max-real caps all real graded train runs of the arm (inner loops plus fold scoring).
    The final harness (best config by held-out gain) is evaluated on dev against plain."""
    import worldmodel
    pool = sorted(random.Random(a.seed).sample(env.tasks("train"), min(a.train, len(env.tasks("train")))))
    folds = [pool[i::a.folds] for i in range(a.folds)]
    pred = None
    if a.inner_scorer == "wm":
        wm = worldmodel.WorldModel()
        pred = type("WM", (), {"predict": lambda self_, d, tasks: wm.predict(d, [env.instruction(t) for t in tasks])})()
    elif a.inner_scorer != "real":
        import predictors
        runs = logged_train_runs(env)
        fit_runs = [r for r in runs if not str(r.get("tag", "")).startswith(a.tag or "a11")]
        pred = predictors.Predictor(a.inner_scorer, fit_runs).fit(worldmodel.build_pairs(fit_runs))
        print(f"[a11] inner predictor {a.inner_scorer} fit on {len(pred.pairs)} logged pairs", flush=True)
    history, cfg = [], {"prompt_variant": 0, "threshold": 1.0, "scope": "wide", "info": "trajectories"}
    rng = random.Random(a.seed)
    used = 0  # real graded train runs used by the arm
    best_h = None
    for it in range(a.meta_iters):
        if a.max_real and used >= a.max_real:
            break
        if it > 0:  # meta-edit: change one setting of the best config so far (hill climbing)
            best = max(history, key=lambda h: h["heldout_gain"] if h["heldout_gain"] is not None else -9)["config"]
            cfg = dict(best)
            key = rng.choice(list(META_SPACE))
            cfg[key] = rng.choice([v for v in META_SPACE[key] if v != best[key]])
        gains, harnesses = [], []
        for f in range(a.folds):
            train = [t for i, fo in enumerate(folds) if i != f for t in fo]
            sa = copy.copy(a)
            sa.final_dev = 0
            left = (a.max_real - used - len(folds[f]) * 2) if a.max_real else 0
            if a.max_real and left <= 0:
                break
            s = Search(env, sa, f"{a.tag or 'a11'}_m{it}_f{f}", train_tasks=train, inner_wm=pred, gate=True,
                       proposals=a.proposals if pred is not None else 1, max_real=left, **cfg)
            s.run()
            final = s.work / "final"
            txt = aw.harness_text(final)
            pr = s._eval(None, folds[f], 1, "heldout_plain")
            fr = s._eval(final if txt else None, folds[f], 1, "heldout_harness", parent="plain", diff=aw.diff("", txt))
            used += s.real_graded
            pb, fb = aw.by_task(pr), aw.by_task(fr)
            g = aw.mean(fb[t] - pb[t] for t in fb if t in pb)
            gains.append(g)
            harnesses.append((g, txt))
        if not gains:
            break
        history.append({"iter": it, "config": cfg, "heldout_gain": round(aw.mean(gains), 4),
                        "fold_gains": [round(x, 4) for x in gains], "real_runs_used_so_far": used})
        top = max(harnesses, key=lambda x: x[0])
        if best_h is None or top[0] > best_h[0]:
            best_h = top
        print(f"[a11] meta {it}: {cfg} -> held-out gain {history[-1]['heldout_gain']} (real runs used {used})", flush=True)
    out = {"inner_scorer": a.inner_scorer, "history": history, "real_runs_used": used,
           "best": max(history, key=lambda h: h["heldout_gain"] if h["heldout_gain"] is not None else -9) if history else None}
    if pred is not None and hasattr(pred, "cost"):
        out["predictor_llm_cost"] = round(pred.cost, 4)
    if a.final_dev:
        text = best_h[1] if best_h else ""
        s = Search(env, a, f"{a.tag or 'a11'}_final", train_tasks=pool)
        h = aw.write_harness(s.work / "final", text)
        dev = env.dev_tasks(a.final_dev, a.seed)
        pr = s._eval(None, dev, a.final_seeds, "final_plain")
        fr = s._eval(h if text else None, dev, a.final_seeds, "final_harness", parent="plain", diff=aw.diff("", text))
        pb, fb = aw.by_task(pr), aw.by_task(fr)
        d = [fb[t] - pb[t] for t in fb if t in pb]
        out.update(dev_tasks=len(dev), final_seeds=a.final_seeds, final_harness_chars=len(text),
                   plain_dev=round(aw.mean(pb.values()), 4), harness_dev=round(aw.mean(fb.values()), 4),
                   gain_dev=round(aw.mean(d), 4) if d else None,
                   final_pairs={f"{r['task']}|{r['seed']}": {"success": bool(r.get("success")), "score": r["score"]} for r in fr},
                   plain_pairs={f"{r['task']}|{r['seed']}": {"success": bool(r.get("success")), "score": r["score"]} for r in pr})
    return out


def arm_a2(a, env):
    import worldmodel
    pairs = worldmodel.synthetic_pairs() if a.dry_run else worldmodel.build_pairs(logged_train_runs(env))
    return worldmodel.a2(pairs, out=worldmodel.WM_DIR)


def arm_a3(a, env):
    import worldmodel
    pairs = worldmodel.synthetic_pairs() if a.dry_run else worldmodel.build_pairs(logged_train_runs(env))
    return worldmodel.a3(pairs, k=a.k_neighbours, max_preds=a.max_preds)


def arm_a9(a, env):
    import rewards
    return rewards.compare(max_runs=a.max_runs, seed=a.seed, runs=logged_train_runs(env))


ARMS = {"a1": arm_a1, "a12": arm_a12, "a5": arm_a5, "a6": arm_a6, "a8": arm_a8, "a11": arm_a11,
        "a2": arm_a2, "a3": arm_a3, "a9": arm_a9}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("arm", choices=list(ARMS))
    ap.add_argument("--env", default="appworld", choices=["appworld", "tau2"])
    ap.add_argument("--tag", default="")
    ap.add_argument("--train", type=int, default=50, help="train tasks for the search (split into learn/val)")
    ap.add_argument("--val-frac", type=float, default=0.4)
    ap.add_argument("--steps", type=int, default=6)
    ap.add_argument("--batch", type=int, default=6, help="learning tasks per step")
    ap.add_argument("--k", type=int, default=1, help="seeds per learning task")
    ap.add_argument("--gate-seeds", type=int, default=2)
    ap.add_argument("--final-dev", type=int, default=20, help="dev tasks for the final gold evaluation (0: skip)")
    ap.add_argument("--final-seeds", type=int, default=3)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--budget-usd", type=float, default=0.0, help="stop starting work past this spend (usage)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--shared-baseline", action="store_true",
                    help="reuse plain-agent runs across searches (cheaper; searches are no longer independent)")
    ap.add_argument("--ablations", default="full,nogate,nocritic,flatmem,narrow",
                    help="full uses wide scope, so 'wide' repeats it")
    ap.add_argument("--gate-subset", type=int, default=0, help="gate on a diverse subset of validation tasks (0: all)")
    ap.add_argument("--halving-start", type=int, default=2, help="tasks in the first successive-halving round")
    ap.add_argument("--a5-batch", type=int, default=3)
    ap.add_argument("--a5-gate", type=int, default=6, help="A5 gate tasks (diverse subset of validation)")
    ap.add_argument("--a5-gate-seeds", type=int, default=1)
    ap.add_argument("--screen", default="wm", choices=["none", "wm", "a3"])
    ap.add_argument("--proposals", type=int, default=4)
    ap.add_argument("--full-result", default="", help="A1 result.json to compare A5 against")
    ap.add_argument("--noise", default="0,0.1,0.2,0.4", help="A6 injected-noise sigmas")
    ap.add_argument("--synthetic", type=int, default=20, help="A8 synthetic tasks to generate")
    ap.add_argument("--folds", type=int, default=2)
    ap.add_argument("--meta-iters", type=int, default=4)
    ap.add_argument("--inner-scorer", default="real", choices=["real", "wm", "a2", "a3", "cos_fail", "cos_traj"])
    ap.add_argument("--max-real", type=int, default=0, help="cap on real graded train runs for the arm (0: none)")
    ap.add_argument("--k-neighbours", type=int, default=6)
    ap.add_argument("--max-preds", type=int, default=200)
    ap.add_argument("--max-runs", type=int, default=300)
    a = ap.parse_args()
    if a.dry_run:
        os.environ["LAB_DRY_RUN"] = "1"
        aw.agent.RUNS = aw.agent.RUNS / "dryrun"
        a.tag = (a.tag or a.arm) + "_dry"
        import worldmodel
        worldmodel.WM_DIR = aw.agent.RUNS / "appworld" / "worldmodel"
    if a.arm != "a2":  # a2 trains on logged runs only (zero spend)
        sys.path.insert(0, str(HERE.parent))
        import power
        power.require(model=aw.llm.MODEL, temperature=power.temperature_label(aw.agent.AGENT_TEMP),
                      what=f"arms {a.arm}")
    if a.env == "tau2":
        import tau2env
        env = tau2env.Tau2Env(a)
    else:
        env = AppWorldEnv(a)
    t0 = time.time()
    res = ARMS[a.arm](a, env)
    res = {"arm": a.arm, "env": a.env, "dry_run": a.dry_run, "secs": round(time.time() - t0, 1), "result": res}
    out = aw.agent.RUNS / a.env / "arms" / f"{a.tag or a.arm}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(res, indent=1, default=str)[:3000])
    print(f"-> {out}")


if __name__ == "__main__":
    main()
