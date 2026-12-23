"""Predictors of an edit's score change on a task, and the world-model gate that ranks them.

Every predictor maps (edit text, task) -> predicted delta (child score - parent score), on the
score scale, so the same inner-loop rule works for all of them.
  cos_fail  cosine(edit, the parent's failure text on that task), linearly calibrated to delta
  cos_traj  cosine(edit, the parent's trajectory tail on that task), linearly calibrated
  a2        A2 regressor on [edit, task, edit*task] embeddings (worldmodel.py)
  a3        A3: an LLM sees the k most similar past (edit, task, real delta) and predicts
Parent texts come from the plain agent's logged runs on that task (pairs here all have the plain
parent, as in the variants pilot).

Gate: group k-fold by edit (no edit is ever in its own training data), pooled held-out
Spearman, 95% CI by cluster bootstrap over edits, permutation p (edit labels shuffled).
Pass = CI lower bound above HarnessWorld's 0.22.

    python lab/appworld_lab/predictors.py gate [--tag engine_pilot] [--a3-max 300]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aw  # noqa: E402
import worldmodel  # noqa: E402

KINDS = ["cos_fail", "cos_traj", "a2", "a3"]


def parent_texts(runs: list[dict]) -> dict[str, dict[str, str]]:
    """task -> {'fail': ..., 'traj': ...} from the plain agent's worst logged run on it."""
    out = {}
    for r in sorted((r for r in runs if r.get("harness") == "plain" and not r.get("synthetic")),
                    key=lambda r: r["score"]):
        if r["task"] in out:
            continue
        fail = aw.summary_line(r) + "\n" + "\n".join(t.get("requirement", "") for t in r.get("tests", [])
                                                     if not t.get("passed"))
        out[r["task"]] = {"fail": fail, "traj": aw.trajectory_view(r)[-4000:], "instruction": r.get("instruction", "")}
    return out


class Predictor:
    def __init__(self, kind: str, runs: list[dict] | None = None):
        self.kind = kind
        self.runs = runs if runs is not None else worldmodel.load_runs(allowed_tasks=worldmodel.aw.task_ids("train"))
        self.texts = parent_texts(self.runs)
        self.cal = (0.0, 0.0)
        self.model = None
        self.pairs: list[dict] = []
        self.cost = 0.0

    # -- features
    def _cos(self, edits: list[str], tasks: list[str]) -> np.ndarray:
        key = "fail" if self.kind == "cos_fail" else "traj"
        E = aw.embed(edits)
        T = aw.embed([self.texts.get(t, {}).get(key, "") or " " for t in tasks])
        return (E * T).sum(1)

    def fit(self, pairs: list[dict]) -> "Predictor":
        self.pairs = list(pairs)
        if not pairs:
            return self
        y = np.array([p["delta"] for p in pairs])
        if self.kind.startswith("cos"):
            x = self._cos([p["edit_text"] for p in pairs], [p["task"] for p in pairs])
            b = np.polyfit(x, y, 1) if len(set(np.round(x, 6))) > 1 else (0.0, float(y.mean()))
            self.cal = (float(b[0]), float(b[1]))
        elif self.kind == "a2":
            self.model = worldmodel._model("ridge").fit(worldmodel.features(pairs), y)
        return self

    def predict(self, edit_text: str, tasks: list[str]) -> list[float]:
        if self.kind.startswith("cos"):
            x = self._cos([edit_text] * len(tasks), tasks)
            return [float(self.cal[0] * v + self.cal[1]) for v in x]
        instr = [self.texts.get(t, {}).get("instruction", "") for t in tasks]
        if self.kind == "a2":
            if self.model is None:
                return [0.0] * len(tasks)
            return [float(v) for v in self.model.predict(worldmodel.features(
                [{"edit_text": edit_text, "instruction": i} for i in instr]))]
        if self.kind == "a3":
            return [self._a3(edit_text, i) for i in instr]
        raise ValueError(self.kind)

    def _a3(self, edit_text: str, instruction: str, k: int = 6) -> float:
        if len(self.pairs) < k:
            return 0.0
        if not hasattr(self, "_E"):
            self._E = aw.embed([p["edit_text"] for p in self.pairs])
            self._T = aw.embed([p["instruction"] for p in self.pairs])
        e, t = aw.embed([edit_text])[0], aw.embed([instruction])[0]
        near = np.argsort(-(self._E @ e + self._T @ t))[:k]
        ex = "\n".join(f"- change: {self.pairs[j]['edit_text'][:600]!r}\n  task: {self.pairs[j]['instruction'][:200]!r}\n"
                       f"  real score change: {self.pairs[j]['delta']:+.2f}" for j in near)
        r = aw.llm.chat([{"role": "user", "content": worldmodel.A3_PROMPT.format(
            examples=ex, edit=edit_text[:3000], task=instruction[:600])}], temperature=0.0, max_tokens=1500,
            dry_reply='```json\n{"delta": %.3f}\n```' % float(np.mean([self.pairs[j]["delta"] for j in near])))
        self.cost += r["cost"]
        try:
            return float((aw.json_block(r["text"]) or {}).get("delta", 0.0))
        except (TypeError, ValueError):
            return 0.0


# ------------------------------------------------------------------------------------------ gate
def _spearman(x, y):
    from scipy.stats import spearmanr
    v = spearmanr(x, y).correlation
    return None if v != v else float(v)


def gate(tag: str = "", folds: int = 5, a3_max: int = 300, seed: int = 0, boot: int = 5000) -> dict:
    from sklearn.model_selection import GroupKFold
    runs = worldmodel.load_runs(allowed_tasks=worldmodel.aw.task_ids("train"))
    if tag:
        keep = {r["harness"] for r in runs if str(r.get("tag", "")).startswith(tag)}
        runs = [r for r in runs if r["harness"] in keep or r["harness"] == "plain"]
    pairs = worldmodel.build_pairs(runs)
    groups = np.array([p["edit"] for p in pairs])
    n_edits = len(set(groups))
    res = {"n_pairs": len(pairs), "n_edits": n_edits, "n_tasks": len({p["task"] for p in pairs}),
           "reference_harnessworld": 0.22, "embedding": None, "predictors": {}}
    if n_edits < 3:
        res["error"] = f"only {n_edits} edits with plain-parent pairs"
        return res
    y = np.array([p["delta"] for p in pairs])
    rng = random.Random(seed)
    a3_idx = set(rng.sample(range(len(pairs)), min(a3_max, len(pairs))))
    for kind in KINDS:
        pred = np.full(len(pairs), np.nan)
        cost = 0.0
        for tr, te in GroupKFold(min(folds, n_edits)).split(pairs, groups=groups):
            P = Predictor(kind, runs).fit([pairs[i] for i in tr])
            idx = [i for i in te if kind != "a3" or i in a3_idx]
            for i in idx:
                pred[i] = P.predict(pairs[i]["edit_text"], [pairs[i]["task"]])[0]
            cost += P.cost
        ok = ~np.isnan(pred)
        x, yy, gg = pred[ok], y[ok], groups[ok]
        rho = _spearman(x, yy)
        eds = sorted(set(gg))
        bs = []
        nrng = np.random.default_rng(seed)
        for _ in range(boot):  # cluster bootstrap over edits
            pick = nrng.choice(eds, len(eds))
            ii = np.concatenate([np.where(gg == e)[0] for e in pick])
            v = _spearman(x[ii], yy[ii])
            if v is not None:
                bs.append(v)
        null = []
        tasks_ok = np.array([pairs[i]["task"] for i in np.where(ok)[0]])
        for _ in range(1000):  # permutation within task: breaks the edit -> outcome link only
            ys = yy.copy()
            for t in set(tasks_ok):
                ii = np.where(tasks_ok == t)[0]
                ys[ii] = ys[nrng.permutation(ii)]
            v = _spearman(x, ys)
            if v is not None:
                null.append(v)
        lo, hi = (float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))) if bs else (None, None)
        res["predictors"][kind] = {"n": int(ok.sum()), "spearman": rho, "ci95": [lo, hi],
                                   "perm_p": float(np.mean([abs(v) >= abs(rho or 0) for v in null])) if null else None,
                                   "gate_pass": bool(lo is not None and lo > 0.22), "llm_cost": round(cost, 4)}
    res["embedding"] = aw.embed_kind()
    ranked = sorted(res["predictors"], key=lambda k: -(res["predictors"][k]["spearman"] or -9))
    res["best"] = ranked[0]
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["gate"])
    ap.add_argument("--tag", default="engine_pilot")
    ap.add_argument("--a3-max", type=int, default=300)
    ap.add_argument("--out", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.dry_run:
        import os
        os.environ["LAB_DRY_RUN"] = "1"
    res = gate(a.tag, a3_max=a.a3_max)
    out = Path(a.out) if a.out else aw.agent.RUNS / "gate" / f"gate_{a.tag or 'all'}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
