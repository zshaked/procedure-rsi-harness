"""Embed logged runs with a small local CPU model, then test whether embeddings predict edit effects.

Reads the shared run log (lab/runlog.py). Embeds, with sentence-transformers/all-MiniLM-L6-v2 on
CPU (no paid calls):
  edit      the harness diff of each edited version
  summary   each run's behaviour summary
  failures  the text of the criteria/tests each run failed
  traj      the trajectory (up to --traj-chunks evenly spaced 256-token chunks, mean-pooled)
Embeddings are cached in $LAB_RUNS_DIR/embeddings/ (outside the repo).

Then, on every (task, edited version) pair where both the parent and the edited harness ran:
  A10   do clusters of the parent run's failures predict whether the edit helped? (k-means on the
        failure embeddings; leave-one-out nearest-centroid vs the majority rule; permutation p)
  pred  Spearman of real score change vs two embedding predictors: cos(edit, parent failures)
        and cos(edit, parent trajectory); exact permutation p-value for small n

    python lab/embed_analysis.py --benchmark jobbench --out $LAB_RUNS_DIR/analysis/a10_pilot.json
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import random
import re
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

import runlog

RUNS = Path(os.environ.get("LAB_RUNS_DIR", Path.home() / "zshaked" / "lab_runs"))
CACHE = RUNS / "embeddings"
MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def s_(x) -> str:
    """Pandas gives NaN for missing strings."""
    return x if isinstance(x, str) else ""


def traj_text(path: str | None, limit: int = 3_000_000) -> str:
    """Text of a trajectory: AppWorld jsonl (reply/code/output) or an OpenCode model_traj dir."""
    if not s_(path):
        return ""
    p = Path(path)
    files = sorted(p.glob("*.jsonl")) if p.is_dir() else [p] if p.is_file() else []
    out, n = [], 0
    for f in files:
        for l in f.read_text(errors="replace").splitlines():
            try:
                e = json.loads(l)
            except json.JSONDecodeError:
                continue
            part = e.get("part") if isinstance(e.get("part"), dict) else e
            for k in ("reply", "code", "output", "text"):
                v = part.get(k)
                if isinstance(v, str) and v.strip():
                    out.append(v)
                    n += len(v)
            st = (part.get("state") or {}) if isinstance(part.get("state"), dict) else {}
            for k in ("input", "output"):
                v = st.get(k)
                if v:
                    s = v if isinstance(v, str) else json.dumps(v)[:4000]
                    out.append(s)
                    n += len(s)
            if n > limit:
                return "\n".join(out)
    return "\n".join(out)


class Embedder:
    def __init__(self, chunks: int):
        from sentence_transformers import SentenceTransformer
        self.m = SentenceTransformer(MODEL, device="cpu")
        self.chunks = chunks
        CACHE.mkdir(parents=True, exist_ok=True)
        self.cache_p = CACHE / "cache.npz"
        self.cache = dict(np.load(self.cache_p)) if self.cache_p.is_file() else {}

    def key(self, kind: str, text: str) -> str:
        import hashlib
        return f"{kind}:{hashlib.sha256(text.encode()).hexdigest()[:20]}"

    def one(self, kind: str, text: str) -> np.ndarray:
        k = self.key(kind, text)
        if k not in self.cache:
            if kind == "traj":
                words = text.split()
                step = 180  # ~256 tokens
                starts = list(range(0, max(1, len(words)), step))
                if len(starts) > self.chunks:
                    starts = [starts[int(i * len(starts) / self.chunks)] for i in range(self.chunks)]
                pieces = [" ".join(words[s:s + step]) for s in starts] or [""]
                v = self.m.encode(pieces, normalize_embeddings=True).mean(0)
            else:
                v = self.m.encode([text or "(empty)"], normalize_embeddings=True)[0]
            self.cache[k] = v / (np.linalg.norm(v) or 1.0)
        return self.cache[k]

    def save(self):
        np.savez(self.cache_p, **self.cache)


def exact_perm_p(x: list[float], y: list[float], n_max: int = 40320, seed: int = 0) -> float:
    """Two-sided p for Spearman rho: exact over permutations when n <= 8, else Monte Carlo."""
    r0 = abs(spearmanr(x, y).statistic)
    n = len(y)
    rng = random.Random(seed)
    perms = (itertools.permutations(y) if math.factorial(n) <= n_max else
             (rng.sample(y, n) for _ in range(20000)))
    hits = tot = 0
    for p in perms:
        r = spearmanr(x, list(p)).statistic
        hits += (abs(r) >= r0 - 1e-12) if not math.isnan(r) else 0
        tot += 1
    return hits / tot


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--benchmark", default="jobbench")
    ap.add_argument("--traj-chunks", type=int, default=48)
    ap.add_argument("--k", default="2,3", help="cluster counts to try")
    ap.add_argument("--out", default=str(RUNS / "analysis" / "a10_pred.json"))
    a = ap.parse_args()
    df = runlog.read(a.benchmark)
    emb = Embedder(a.traj_chunks)
    # 1) embed everything logged (cached)
    for _, r in df.iterrows():
        emb.one("summary", s_(r.behavior_summary))
        fails = "\n".join(t["name"] for t in (r.tests if r.tests is not None else []) if not t["passed"])
        emb.one("failures", fails)
        emb.one("traj", traj_text(r.trajectory_path))
        if s_(r.edit_diff):
            emb.one("edit", r.edit_diff)
    emb.save()
    print(f"embedded {len(df)} runs ({len(emb.cache)} cached vectors) -> {CACHE}", flush=True)

    # 2) pairs: same task, parent version vs edited version
    edited = df[df.parent_version.notna()]
    rows = []
    for (task, hv), g in edited.groupby(["task", "harness_version"]):
        par = df[(df.task == task) & (df.harness_version == g.parent_version.iloc[0])]
        if par.empty:
            continue
        pr = par.iloc[0]
        fails = "\n".join(t["name"] for t in pr.tests if not t["passed"])
        e = emb.one("edit", g.edit_diff.iloc[0])
        rows.append({"task": task, "edit": hv, "delta": 100 * (g.score.mean() - par.score.mean()),
                     "f_vec": emb.one("failures", fails), "t_vec": emb.one("traj", traj_text(pr.trajectory_path)),
                     "cos_edit_fail": float(e @ emb.one("failures", fails)),
                     "cos_edit_traj": float(e @ emb.one("traj", traj_text(pr.trajectory_path)))})
    n = len(rows)
    res = {"benchmark": a.benchmark, "n_pairs": n, "n_edits": len({r["edit"] for r in rows}),
           "model": MODEL, "note": "pipeline check: n is tiny; nothing here is evidence either way"}
    if n < 4:
        res["error"] = "fewer than 4 paired tasks"
    else:
        d = [r["delta"] for r in rows]
        helped = [int(x > 0) for x in d]
        res["deltas"] = {r["task"]: round(r["delta"], 1) for r in rows}
        res["helped_rate"] = round(sum(helped) / n, 2)
        # predictors
        res["predictors"] = {}
        for name in ("cos_edit_fail", "cos_edit_traj"):
            x = [r[name] for r in rows]
            rho = spearmanr(x, d).statistic
            res["predictors"][name] = {"spearman": round(float(rho), 3),
                                       "perm_p": round(exact_perm_p(x, d), 3), "values": [round(v, 3) for v in x]}
        # A10: failure clusters -> helped?
        from sklearn.cluster import KMeans
        X = np.stack([r["f_vec"] for r in rows])
        majority = max(sum(helped), n - sum(helped)) / n
        res["a10"] = {"majority_rule_acc": round(majority, 2), "by_k": {}}
        for k in [int(x) for x in a.k.split(",") if int(x) < n]:
            correct = 0
            for i in range(n):  # leave-one-out: cluster the others, label clusters by help rate
                idx = [j for j in range(n) if j != i]
                km = KMeans(k, n_init=10, random_state=0).fit(X[idx])
                lab = {c: [helped[j] for j, cl in zip(idx, km.labels_) if cl == c] for c in range(k)}
                c_i = int(km.predict(X[i:i + 1])[0])
                vote = lab[c_i]
                pred = int(sum(vote) * 2 > len(vote)) if vote else int(sum(helped) * 2 > n)
                correct += pred == helped[i]
            km = KMeans(k, n_init=10, random_state=0).fit(X)
            clusters = {int(c): {"n": int((km.labels_ == c).sum()),
                                 "helped": int(sum(h for h, cl in zip(helped, km.labels_) if cl == c)),
                                 "mean_delta": round(float(np.mean([x for x, cl in zip(d, km.labels_) if cl == c])), 1)}
                        for c in range(k)}
            # permutation null for the LOO accuracy
            rng = random.Random(0)
            null = []
            for _ in range(300):
                hp = rng.sample(helped, n)
                cc = 0
                for i in range(n):
                    idx = [j for j in range(n) if j != i]
                    km2 = KMeans(k, n_init=3, random_state=0).fit(X[idx])
                    lab2 = {c: [hp[j] for j, cl in zip(idx, km2.labels_) if cl == c] for c in range(k)}
                    v2 = lab2[int(km2.predict(X[i:i + 1])[0])]
                    cc += (int(sum(v2) * 2 > len(v2)) if v2 else int(sum(hp) * 2 > n)) == hp[i]
                null.append(cc / n)
            acc = correct / n
            res["a10"]["by_k"][k] = {"loo_acc": round(acc, 2), "perm_p": round(sum(x >= acc for x in null) / len(null), 3),
                                     "clusters": clusters}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
