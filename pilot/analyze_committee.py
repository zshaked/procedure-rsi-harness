"""Committee analysis on the saved pilot runs. Reads the cache written by committee_cache.py. No model calls.

  A. Committee size curve: vote accuracy, unanimous share, accuracy when unanimous, errors flagged by disagreement.
  B. Promotion gate: pick one run by (i) agreement with the others on unlabeled mail, (ii) accuracy on the
     100 labeled validation cases, (iii) at random. Scored on the 2,000 fresh emails.
  C. Operator questions in the saved logs: how many found an error, how many were duplicates across runs.

Usage: python3 analyze_committee.py [cache_dir]      (writes results/committee_analysis.json)
"""
from __future__ import annotations

import collections
import itertools
import json
import pickle
import random
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
CACHE = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/committee_cache")


def load(policy: str) -> dict:
    with open(CACHE / f"{policy}.pkl", "rb") as f:
        d = pickle.load(f)
    d["runs"] = {k: v for k, v in d["runs"].items() if v["arm"] != "smoke"}
    return d


def ids(d: dict, names: list[str], which: str) -> np.ndarray:
    """Runs x emails matrix of answer ids (same id = same graded answer)."""
    n = len(d["runs"][names[0]]["sets"][which]["key"])
    A = np.zeros((len(names), n), dtype=np.int32)
    for i in range(n):
        seen = {}
        for r, m in enumerate(names):
            A[r, i] = seen.setdefault(d["runs"][m]["sets"][which]["key"][i], len(seen))
    return A


def okm(d: dict, names: list[str], which: str, field: str = "ok") -> np.ndarray:
    return np.array([d["runs"][m]["sets"][which][field] for m in names], dtype=bool)


def committee(A: np.ndarray, OK: np.ndarray, S: tuple) -> dict:
    S = list(S)
    a, ok = A[S], OK[S]
    K = len(S)
    agree = (a[:, None, :] == a[None, :, :]).sum(1)            # for each member, how many members gave its answer
    top = agree.max(0)
    tied = agree == top
    vote = (tied * ok).sum(0) / tied.sum(0)                     # random tie-break between top-voted answers
    unan = top == K
    err = ~ok
    caught = [(err[m] & ~unan).sum() / max(1, err[m].sum()) for m in range(K)]
    return {"single": ok.mean(1).mean(), "best": ok.mean(1).max(), "worst": ok.mean(1).min(), "vote": vote.mean(),
            "unan_share": unan.mean(), "unan_acc": (ok[0] & unan).sum() / max(1, unan.sum()),
            "caught": float(np.mean(caught))}


def pick_by_agreement(Au: np.ndarray, S: tuple, fresh_acc: np.ndarray) -> float:
    S = list(S)
    a = Au[S]
    pair = (a[:, None, :] == a[None, :, :]).mean(2)
    score = (pair.sum(1) - 1) / (len(S) - 1)
    best = np.isclose(score, score.max())
    return float(fresh_acc[S][best].mean())


def pick_by_validation(val_acc: np.ndarray, S: tuple, fresh_acc: np.ndarray) -> float:
    S = list(S)
    v = val_acc[S]
    best = np.isclose(v, v.max())
    return float(fresh_acc[S][best].mean())


def subsets(n: int, K: int, cap: int, rng: random.Random) -> list[tuple]:
    import math
    total = math.comb(n, K)
    if total <= cap:
        return list(itertools.combinations(range(n), K))
    out = set()
    while len(out) < cap:
        out.add(tuple(sorted(rng.sample(range(n), K))))
    return sorted(out)


def curve(d: dict, names: list[str], sizes: list[int], rng: random.Random) -> dict:
    A, OK = ids(d, names, "fresh"), okm(d, names, "fresh")
    Au, Ap = ids(d, names, "unl"), ids(d, names, "pool")
    fresh_acc = OK.mean(1)
    val_op, val_gold = okm(d, names, "val", "ok_op").mean(1), okm(d, names, "val").mean(1)
    out = {}
    for K in sizes:
        if K > len(names):
            continue
        rows = []
        for S in subsets(len(names), K, 300, rng):
            c = committee(A, OK, S)
            if K >= 2:
                c["pick_agree_unl"] = pick_by_agreement(Au, S, fresh_acc)
                c["pick_agree_pool"] = pick_by_agreement(Ap, S, fresh_acc)
                c["pick_val_op"] = pick_by_validation(val_op, S, fresh_acc)
                c["pick_val_gold"] = pick_by_validation(val_gold, S, fresh_acc)
                c["vote_beats_mean"] = float(c["vote"] > c["single"])
                c["agree_is_best"] = float(np.isclose(c["pick_agree_unl"], c["best"]))
                c["val_is_best"] = float(np.isclose(c["pick_val_op"], c["best"]))
            rows.append(c)
        out[K] = {k: float(np.mean([r[k] for r in rows])) for k in rows[0]}
        out[K]["n_subsets"] = len(rows)
        out[K]["unan_acc_min"] = float(min(r["unan_acc"] for r in rows))
        out[K]["vote_min"] = float(min(r["vote"] for r in rows))
    return out


def shared_and_pool(d: dict, names: list[str]) -> dict:
    """What every run gets wrong together (by hidden rule), and how many unlabeled pool emails the runs split on."""
    A, OK = ids(d, names, "fresh"), okm(d, names, "fresh")
    unan = (A == A[0]).all(0)
    rules = d["sets"]["fresh"]["rule"]
    wrong = collections.Counter(rules[i] for i in np.where(unan & ~OK[0])[0])
    Ap = ids(d, names, "pool")
    split = ~(Ap == Ap[0]).all(0)
    return {"unanimous_but_wrong": int((unan & ~OK[0]).sum()), "unanimous_but_wrong_by_rule": dict(wrong.most_common(6)),
            "pool_size": int(Ap.shape[1]), "pool_emails_runs_split_on": int(split.sum())}


def question_stats() -> dict:
    out = {}
    logs = HERE / "results" / "oracle_logs_v4"
    by = collections.defaultdict(list)
    for f in sorted(logs.glob("*.jsonl")):
        pol, rest = f.stem.split("_", 1)
        arm = rest.rsplit("_r", 1)[0]
        if arm == "smoke":
            continue
        rows = [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
        by[(pol, arm)].append(rows)
    for (pol, arm), runs in sorted(by.items()):
        allq = [q for r in runs for q in r]
        cases = [q["case_id"] for q in allq]
        out[f"{pol}_{arm}"] = {"runs": len(runs), "questions": len(allq),
                               "found_error": sum(1 for q in allq if q.get("truth") is False) / max(1, len(allq)),
                               "distinct_cases": len(set(cases)), "duplicate_share": 1 - len(set(cases)) / max(1, len(cases))}
    return out


def main() -> None:
    rng = random.Random(0)
    out = {"curves": {}, "questions": question_stats()}
    for pol in ("Q1", "Q2", "Q3", "Q4"):
        d = load(pol)
        groups = collections.defaultdict(list)
        for name, r in d["runs"].items():
            groups[(r["exp"], r["arm"])].append(name)
        sets = {f"{e}_{a}": sorted(ns, key=lambda s: d["runs"][s]["rep"]) for (e, a), ns in groups.items()}
        sets["v4_all_arms"] = sorted(n for n, r in d["runs"].items() if r["exp"] == "v4")
        sets["v3_oracle_arms"] = sorted(n for n, r in d["runs"].items() if r["exp"] == "v3" and r["arm"] != "history")
        for label, names in sorted(sets.items()):
            if len(names) < 2:
                continue
            sizes = [1, 2, 3, 4, 5, 6] if len(names) <= 6 else [1, 2, 3, 4, 6, 9, 12, 18]
            out["curves"][f"{pol}|{label}"] = {"n_runs": len(names), "by_K": curve(d, names, sizes, rng), **shared_and_pool(d, names)}
    (HERE / "results" / "committee_analysis.json").write_text(json.dumps(out, indent=1))

    def show(label: str, pols: list[str], Ks: list[int]) -> None:
        print(f"\n== {label}, mean over {'/'.join(pols)} ==")
        print(f"{'K':>2} {'single':>7} {'vote':>6} {'voteMin':>8} {'best':>6} {'unan%':>6} {'unanAcc':>8} {'unanMin':>8} {'caught%':>8} "
              f"{'pickAgr':>8} {'pickPool':>9} {'pickValOp':>10} {'pickValGold':>12} {'agrBest%':>9} {'valBest%':>9}")
        for K in Ks:
            cells = [out["curves"][f"{p}|{label}"]["by_K"].get(K) for p in pols if f"{p}|{label}" in out["curves"]]
            cells = [c for c in cells if c]
            if not cells:
                continue
            m = lambda k: float(np.mean([c[k] for c in cells])) if all(k in c for c in cells) else float("nan")
            mn = lambda k: float(min(c[k] for c in cells))
            print(f"{K:>2} {m('single'):7.3f} {m('vote'):6.3f} {mn('vote_min'):8.3f} {m('best'):6.3f} {100*m('unan_share'):6.1f} {m('unan_acc'):8.4f} "
                  f"{mn('unan_acc_min'):8.4f} {100*m('caught'):8.1f} {m('pick_agree_unl'):8.3f} {m('pick_agree_pool'):9.3f} "
                  f"{m('pick_val_op'):10.3f} {m('pick_val_gold'):12.3f} {100*m('agree_is_best'):9.1f} {100*m('val_is_best'):9.1f}")

    P = ["Q2", "Q3", "Q4"]
    show("v4_default", P, [1, 2, 3, 4, 5, 6])
    show("v4_disciplined", P, [1, 2, 3, 4, 5, 6])
    show("v4_all_arms", P, [1, 2, 3, 4, 6, 9, 12, 18])
    show("v3_oracle_arms", P, [1, 2, 3, 4, 6, 9])
    show("v3_history", P, [1, 2, 3])
    show("v4_random", P, [1, 2, 3])
    show("v4_default", ["Q1"], [1, 2, 3])
    show("v4_disciplined", ["Q1"], [1, 2, 3])
    print("\n== per policy, v4_default ==")
    for p in P:
        for K in (3, 6):
            c = out["curves"][f"{p}|v4_default"]["by_K"][K]
            print(p, K, {k: round(v, 4) for k, v in c.items()})
    print("\n== mistakes every run shares, and pool emails the runs split on ==")
    for key in sorted(out["curves"]):
        c = out["curves"][key]
        if key.split("|")[1] in ("v4_default", "v4_disciplined", "v3_history", "v4_all_arms"):
            print(f"{key:22s} runs {c['n_runs']:2d}  shared mistakes {c['unanimous_but_wrong']:4d}/2000 {c['unanimous_but_wrong_by_rule']}  "
                  f"pool split {c['pool_emails_runs_split_on']}/{c['pool_size']}")
    print("\n== operator questions in the saved logs ==")
    for k, v in out["questions"].items():
        print(f"{k:22s} runs {v['runs']}  questions {v['questions']:3d}  found an error {100*v['found_error']:5.1f}%  "
              f"distinct cases {v['distinct_cases']:3d}  duplicates {100*v['duplicate_share']:5.1f}%")


if __name__ == "__main__":
    main()
