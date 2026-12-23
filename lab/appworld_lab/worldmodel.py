"""A2 latent world model and A3 retrieval predictor: predict an edit's score change before running it.

Data: every graded run that has a parent harness and an edit diff (variants.py, the A1 search,
ACE/GEPA) is paired with the parent harness's mean score on the same task:
    delta = child score - parent mean score on that task
Features live in embedding space (local MiniLM, else TF-IDF): the edit text, the task
instruction, and their elementwise product.

A2  trains a small CPU regressor (ridge, or a 1-hidden-layer MLP; picked by inner CV) and reports
    Spearman on HELD-OUT EDITS (group k-fold by edit), pooled over folds, plus the per-edit mean.
    The model is saved so A5 (screening) and A11 (world-model-scored inner loops) can use it.
A3  no training: for each held-out (edit, task) pair, an LLM sees the k most similar past
    pairs (by edit and task embedding) with their real score changes and predicts this one.
Reference point: HarnessWorld reports Spearman 0.22 for its learned predictor.
"""
from __future__ import annotations

import json
import pickle
import random
import re
from pathlib import Path

import numpy as np

import aw

WM_DIR = aw.agent.RUNS / "appworld" / "worldmodel"


ALL_SPLITS = object()  # explicit opt-out, only for diagnostics that fit nothing and select nothing


def load_runs(path: Path | None = None, *, allowed_tasks, benchmark: str | None = "appworld",
              report: dict | None = None, include_synthetic: bool = False) -> list[dict]:
    """Scored rows of a run log, restricted to an allowlist of task ids.

    The run log is shared by every arm and also receives final evaluations on dev tasks, so a
    caller must say which tasks it may see: there is no unfiltered default. allowed_tasks is a
    collection of task ids (normally the train split), or ALL_SPLITS. benchmark must match the
    row's own benchmark field, because two benchmarks can use the same task id; None skips that
    check. Synthetic-task rows are dropped unless include_synthetic is set: a synthetic run is
    logged under its base task id with another instruction, so it would otherwise enter that
    task's parent mean. report, if given, receives counts of what was dropped. Filtering happens here, before any parent mean, task
    selection or fit downstream."""
    import split_guard
    p = path or aw.agent.RUNS / "appworld" / "runs.jsonl"
    out, other = [], 0
    for l in p.read_text().splitlines() if p.is_file() else []:
        try:
            r = json.loads(l)
        except json.JSONDecodeError:
            continue
        if r.get("score") is not None and not str(r.get("error") or "").startswith("budget stop"):
            if benchmark is not None and r.get("benchmark") != benchmark:
                other += 1
                continue
            out.append(r)
    if allowed_tasks is ALL_SPLITS:
        n = len(out)
        if not include_synthetic:
            out = [r for r in out if not split_guard.is_synthetic(r)]
        rep = {"rows_in": n, "kept": len(out), "unfiltered": True, "dropped_synthetic": n - len(out)}
    else:
        out, rep = split_guard.train_only(out, allowed_tasks, allow_synthetic=include_synthetic)
    rep["dropped_other_benchmark"] = other
    if report is not None:
        report.update(rep)
    return out


def build_pairs(runs: list[dict]) -> list[dict]:
    parent_mean: dict[tuple, list[float]] = {}
    instr = {}
    for r in runs:
        parent_mean.setdefault((r["harness"], r["task"]), []).append(r["score"])
        instr.setdefault(r["task"], r.get("instruction") or "")
    pairs = []
    for r in runs:
        par, d = r.get("parent_version"), r.get("edit_diff")
        if not par or not d or r.get("synthetic"):
            continue
        ps = parent_mean.get((par, r["task"]))
        if not ps:
            continue
        pairs.append({"edit": r["harness"], "edit_text": d, "task": r["task"], "instruction": instr[r["task"]],
                      "delta": r["score"] - float(np.mean(ps)), "seed": r.get("seed")})
    return pairs


def synthetic_pairs(n_edits: int = 24, n_tasks: int = 12, seed: int = 0) -> list[dict]:
    """Dry-run data with a planted signal: edits that mention a task's app help that task."""
    rng = random.Random(seed)
    apps = ["spotify", "venmo", "gmail", "amazon", "todoist", "splitwise", "phone", "file_system"]
    tasks = [(f"t{i}", rng.choice(apps)) for i in range(n_tasks)]
    pairs = []
    for e in range(n_edits):
        app = rng.choice(apps)
        text = f"+ When using {app}, page through every result and verify the totals before answering. ({e})"
        for t, tapp in tasks:
            pairs.append({"edit": f"e{e}", "edit_text": text, "task": t,
                          "instruction": f"Using {tapp}, find and update the right records.",
                          "delta": (0.3 if tapp == app else 0.0) + rng.gauss(0, 0.15), "seed": 100})
    return pairs


def features(pairs: list[dict]) -> np.ndarray:
    E = aw.embed([p["edit_text"] for p in pairs])
    T = aw.embed([p["instruction"] for p in pairs])
    return np.hstack([E, T, E * T])


def _model(kind: str):
    from sklearn.linear_model import Ridge
    from sklearn.neural_network import MLPRegressor
    return Ridge(alpha=3.0) if kind == "ridge" else MLPRegressor(hidden_layer_sizes=(64,), alpha=1e-2, max_iter=800, random_state=0)


def a2(pairs: list[dict], folds: int = 5, out: Path | None = None) -> dict:
    from sklearn.model_selection import GroupKFold
    X, y = features(pairs), np.array([p["delta"] for p in pairs])
    groups = np.array([p["edit"] for p in pairs])
    n_groups = len(set(groups))
    if n_groups < 3:
        return {"error": f"only {n_groups} distinct edits; need >= 3", "n_pairs": len(pairs)}
    k = min(folds, n_groups)
    preds = np.zeros(len(y))
    chosen = []
    for tr, te in GroupKFold(k).split(X, y, groups):
        # inner choice between ridge and MLP on the training fold only
        best, best_r = "ridge", -9.0
        if len(set(groups[tr])) >= 3:
            for kind in ("ridge", "mlp"):
                inner = np.zeros(len(tr))
                for itr, ite in GroupKFold(min(3, len(set(groups[tr])))).split(X[tr], y[tr], groups[tr]):
                    inner[ite] = _model(kind).fit(X[tr][itr], y[tr][itr]).predict(X[tr][ite])
                r = aw.spearman(list(inner), list(y[tr])) or -9.0
                if r > best_r:
                    best, best_r = kind, r
        chosen.append(best)
        preds[te] = _model(best).fit(X[tr], y[tr]).predict(X[te])
    by_edit = {}
    for g, p_, t_ in zip(groups, preds, y):
        by_edit.setdefault(g, ([], []))
        by_edit[g][0].append(p_)
        by_edit[g][1].append(t_)
    em = [(np.mean(a), np.mean(b)) for a, b in by_edit.values()]
    res = {"n_pairs": len(pairs), "n_edits": n_groups, "folds": k, "embedding": aw.embed_kind(),
           "spearman_heldout_pairs": aw.spearman(list(preds), list(y)),
           "spearman_heldout_edit_means": aw.spearman([a for a, _ in em], [b for _, b in em]),
           "models_chosen": chosen, "reference_harnessworld": 0.22}
    final_kind = max(set(chosen), key=chosen.count)
    model = _model(final_kind).fit(X, y)
    if out:
        out.mkdir(parents=True, exist_ok=True)
        with (out / "model.pkl").open("wb") as fh:
            pickle.dump({"model": model, "kind": final_kind, "embedding": aw.embed_kind()}, fh)
        (out / "a2_result.json").write_text(json.dumps(res, indent=1))
    return res


class WorldModel:
    """Load the saved A2 model; predict score change of (edit text, task instruction) pairs."""

    def __init__(self, path: Path | None = None):
        with ((path or WM_DIR) / "model.pkl").open("rb") as fh:
            self.m = pickle.load(fh)["model"]

    def predict(self, edit_text: str, instructions: list[str]) -> list[float]:
        pairs = [{"edit_text": edit_text, "instruction": i} for i in instructions]
        return [float(x) for x in self.m.predict(features(pairs))]


A3_PROMPT = """You forecast how a change to an AI agent's guidance ("harness") changes its score on a
task. The agent operates apps through Python code (AppWorld); scores are fractions of tests passed.

Past changes most similar to this one, with the REAL score change each caused on a task:
{examples}

New change:
<<<
{edit}
>>>
Task: {task}

Predict the score change for the new change on this task, as a number between -1 and 1.
Reply with a ```json block: {{"delta": <number>, "why": "<one sentence>"}}"""


def a3(pairs: list[dict], k: int = 6, folds: int = 5, max_preds: int = 200, seed: int = 0) -> dict:
    from sklearn.model_selection import GroupKFold
    groups = np.array([p["edit"] for p in pairs])
    n_groups = len(set(groups))
    if n_groups < 3:
        return {"error": f"only {n_groups} distinct edits; need >= 3", "n_pairs": len(pairs)}
    E, T = aw.embed([p["edit_text"] for p in pairs]), aw.embed([p["instruction"] for p in pairs])
    order = list(range(len(pairs)))
    random.Random(seed).shuffle(order)
    budget = set(order[:max_preds])
    preds, truth, cost = [], [], 0.0
    for tr, te in GroupKFold(min(folds, n_groups)).split(E, groups=groups):
        for i in te:
            if i not in budget:
                continue
            sim = E[tr] @ E[i] + T[tr] @ T[i]
            near = [tr[j] for j in np.argsort(-sim)[:k]]
            ex = "\n".join(f"- change: {pairs[j]['edit_text'][:600]!r}\n  task: {pairs[j]['instruction'][:200]!r}\n"
                           f"  real score change: {pairs[j]['delta']:+.2f}" for j in near)
            r = aw.llm.chat([{"role": "user", "content": A3_PROMPT.format(
                examples=ex, edit=pairs[i]["edit_text"][:3000], task=pairs[i]["instruction"][:600])}],
                temperature=0.0, max_tokens=1500,
                dry_reply='```json\n{"delta": %.2f, "why": "dry run"}\n```' % float(np.mean([pairs[j]["delta"] for j in near])))
            cost += r["cost"]
            d = (aw.json_block(r["text"]) or {}).get("delta")
            try:
                preds.append(float(d))
                truth.append(pairs[i]["delta"])
            except (TypeError, ValueError):
                m = re.search(r"-?\d+(?:\.\d+)?", r["text"])
                if m:
                    preds.append(float(m.group()))
                    truth.append(pairs[i]["delta"])
    return {"n_predictions": len(preds), "k_neighbours": k, "embedding": aw.embed_kind(),
            "spearman": aw.spearman(preds, truth), "llm_cost": round(cost, 4), "reference_harnessworld": 0.22}
