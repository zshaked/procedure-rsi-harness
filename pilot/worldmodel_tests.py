"""World-model style tests on the saved runs. No LLM calls.

"World model" here = the archive model: a random forest trained on archived operator replies that predicts
what the desk would decide for an email. It is a learned stand-in for the operator. Tests:

  T1  Gate with the model: score each saved procedure by how often it agrees with the model on unlabeled mail
      (no labels). Does that rank procedures like their true accuracy? Does it pick a good one?
  T2  When the model and a procedure disagree, who is right? (How far can a proposer trust the model's flags?)
  T3  Stress: more operator mistakes in the archive, a rule change part-way through the archive, a deciding
      fact the model cannot see, failed extraction.
  T4  Operator questions chosen where the model is least sure, against random questions.
  T5  Where the benchmark is easy and where it is hard (accuracy by hidden rule).

Usage: python3 worldmodel_tests.py <policy> [cache_dir]   -> results/worldmodel_<policy>.json
"""
from __future__ import annotations

import collections
import importlib.util
import itertools
import json
import pickle
import random
import sys
import tempfile
import warnings
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr
from sklearn.ensemble import RandomForestClassifier

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
warnings.filterwarnings("ignore")

from bench import OUTCOMES  # noqa: E402
from bench2 import export, perturb, strip  # noqa: E402
from env2 import execute2, make_intents, make_world, policies2  # noqa: E402
from reviewer_experiment import auc, real_feats, recall_at  # noqa: E402

PEND_IDX = 29            # matched pending quantity in real_feats
HIDE_IDX = [10, 11, 12, 13]   # sender-domain match (x2), legal hold, no-email-confirm
CONF = OUTCOMES.index("CONFIRMED")


def rf(X, y, seed):
    if len(set(y.tolist())) < 2:
        return None
    return RandomForestClassifier(n_estimators=200, random_state=seed, n_jobs=1).fit(X, y)


class Archive:
    """Decision model + 'report pending?' model, trained on archived replies."""

    def __init__(self, X, replies, seed=0):
        y = np.array([OUTCOMES.index(r["outcome"]) for r in replies])
        self.mo = rf(X, y, seed)
        m = np.array([r["outcome"] == "CONFIRMED" for r in replies]) & (X[:, PEND_IDX] > 0)
        yp = np.array([bool(r.get("pending")) for r in replies])
        self.mp = rf(X[m], yp[m], seed) if m.sum() >= 4 else None
        self.dflt = bool(yp[m].mean() >= 0.5) if m.sum() else True

    def predict(self, X):
        proba = np.zeros((len(X), len(OUTCOMES)))
        proba[:, self.mo.classes_] = self.mo.predict_proba(X)
        if self.mp is not None and True in self.mp.classes_:
            pp = self.mp.predict_proba(X)[:, list(self.mp.classes_).index(True)]
        else:
            pp = np.full(len(X), float(self.dflt))
        return proba, pp


def run_decisions(keys):
    out = np.array([OUTCOMES.index(k[0]) if k[0] in OUTCOMES else -1 for k in keys])
    pend = np.array([bool(k[6]) if k[0] == "CONFIRMED" and len(k) > 6 else False for k in keys])
    return out, pend


def agree_with_model(out, pend, proba, pp, X):
    pred = proba.argmax(1)
    both = (out == CONF) & (pred == CONF) & (X[:, PEND_IDX] > 0)
    return (out == pred) & (~both | (pend == (pp >= 0.5)))


def score_wrong(out, pend, proba, pp, X):
    po = np.array([proba[i, o] if o >= 0 else 0.0 for i, o in enumerate(out)])
    c = (out == CONF) & (X[:, PEND_IDX] > 0)
    return 1 - np.where(c, po * np.where(pend, pp, 1 - pp), po)


def main() -> None:
    policy = sys.argv[1]
    cache = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/committee_cache")
    p = int(policy[1:])
    with open(cache / f"{policy}.pkl", "rb") as f:
        d = pickle.load(f)
    d["runs"] = {k: v for k, v in d["runs"].items() if v["arm"] != "smoke"}
    w = make_world(0)
    ref = Path(tempfile.mkdtemp(prefix="wm_ref_")) / policy
    export(policy, ref, 25, 0)
    sys.path.insert(0, str(ref))
    spec = importlib.util.spec_from_file_location("tools_ref", ref / "tools.py")
    tools = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tools)

    lab_int = make_intents(w, 4000, seed=11000 + p)
    XL = np.array([real_feats(r, tools)[0] for r in d["sets"]["lab"]["req"]])
    XF = np.array([real_feats(r, tools)[0] for r in d["sets"]["fresh"]["req"]])
    XU = np.array([real_feats(r, tools)[0] for r in d["sets"]["unl"]["req"]])
    gold_L, gold_F = d["sets"]["lab"]["gold"], d["sets"]["fresh"]["gold"]
    gold_out_F = np.array([OUTCOMES.index(g["outcome"]) for g in gold_F])

    def op_replies(gold, rate, seed):
        rng = random.Random(seed)
        return [perturb(strip(g), it, w, rng)[0] if rng.random() < rate else g for g, it in zip(gold, lab_int)]

    op_L = op_replies(gold_L, 0.2 / 3, 4242 + p)
    v4 = sorted(n for n, r in d["runs"].items() if r["exp"] == "v4")
    dflt = [n for n in v4 if d["runs"][n]["arm"] == "default"]
    okF = {m: np.array(d["runs"][m]["sets"]["fresh"]["ok"], dtype=bool) for m in v4}
    decF = {m: run_decisions(d["runs"][m]["sets"]["fresh"]["key"]) for m in v4}
    decU = {m: run_decisions(d["runs"][m]["sets"]["unl"]["key"]) for m in v4}
    keyU = {m: d["runs"][m]["sets"]["unl"]["key"] for m in v4}
    acc = np.array([okF[m].mean() for m in v4])
    dec_acc = np.array([(decF[m][0] == gold_out_F).mean() for m in v4])
    val = np.array([np.mean(d["runs"][m]["sets"]["val"]["ok_op"]) for m in v4])
    res = {"policy": policy, "n_runs": len(v4)}

    def idx_of(n, draw):
        return np.array(sorted(random.Random(1000 * n + draw).sample(range(4000), n))) if n < 4000 else np.arange(4000)

    # ---------------- T1: gate with the model
    U = np.array([[x == y for x, y in zip(keyU[a], keyU[b])] for a in v4 for b in v4]).mean(1).reshape(len(v4), len(v4))
    fam = {"default_3": ([i for i, m in enumerate(v4) if m in dflt], 3), "default_6": ([i for i, m in enumerate(v4) if m in dflt], 6),
           "all_arms_3": (list(range(len(v4))), 3), "all_arms_6": (list(range(len(v4))), 6)}
    for arm in ("default", "disciplined"):
        fam[f"{arm}_only_3"] = ([i for i, m in enumerate(v4) if d["runs"][m]["arm"] == arm], 3)
    rng = random.Random(0)
    t1 = {}
    for n in (200, 400, 1600):
        rows = []
        for draw in range(2 if n < 1600 else 1):
            idx = idx_of(n, draw)
            A = Archive(XL[idx], [op_L[i] for i in idx], draw)
            pu, ppu = A.predict(XU)
            est = np.array([agree_with_model(*decU[m], pu, ppu, XU).mean() for m in v4])
            row = {"spearman_with_true_accuracy": float(spearmanr(est, acc).statistic),
                   "mean_abs_error_vs_decision_accuracy": float(np.abs(est - dec_acc).mean()),
                   "mean_estimate": float(est.mean()), "mean_true_decision_accuracy": float(dec_acc.mean())}
            for name, (members, K) in fam.items():
                if len(members) < K:
                    continue
                import math
                subs = list(itertools.combinations(members, K)) if math.comb(len(members), K) <= 300 else \
                    [tuple(sorted(rng.sample(members, K))) for _ in range(300)]
                g = collections.defaultdict(list)
                for S in subs:
                    S = list(S)
                    pick = lambda score: float(acc[S][np.isclose(score, score.max())].mean())
                    g["model"].append(pick(est[S]))
                    g["validation"].append(pick(val[S]))
                    g["agreement"].append(pick((U[np.ix_(S, S)].sum(1) - 1) / (K - 1)))
                    g["random"].append(float(acc[S].mean()))
                    g["best"].append(float(acc[S].max()))
                row[name] = {k: float(np.mean(v)) for k, v in g.items()}
            rows.append(row)
        t1[n] = {k: (float(np.mean([r[k] for r in rows])) if not isinstance(rows[0][k], dict)
                     else {kk: float(np.mean([r[k][kk] for r in rows])) for kk in rows[0][k]}) for k in rows[0]}
    res["T1_gate"] = t1

    # ---------------- T2: when model and procedure disagree, who is right
    t2 = {}
    for n in (400, 1600):
        idx = idx_of(n, 0)
        A = Archive(XL[idx], [op_L[i] for i in idx], 0)
        pf, ppf = A.predict(XF)
        conf = pf.max(1)
        model_right = pf.argmax(1) == gold_out_F
        b = collections.defaultdict(lambda: [0, 0, 0])
        for m in dflt:
            dis = ~agree_with_model(*decF[m], pf, ppf, XF)
            for lo, hi, name in ((0.9, 1.01, "conf>=0.9"), (0.7, 0.9, "0.7-0.9"), (0.0, 0.7, "<0.7")):
                sel = dis & (conf >= lo) & (conf < hi)
                b[name][0] += int(sel.sum())
                b[name][1] += int((sel & ~okF[m]).sum())
                b[name][2] += int((sel & okF[m] & ~model_right).sum())
        tot = sum(v[0] for v in b.values())
        t2[n] = {k: {"share_of_flags": v[0] / max(1, tot), "procedure_wrong": v[1] / max(1, v[0]),
                     "model_wrong_procedure_right": v[2] / max(1, v[0])} for k, v in b.items()}
        t2[n]["all"] = {"procedure_wrong": sum(v[1] for v in b.values()) / max(1, tot),
                        "model_wrong_procedure_right": sum(v[2] for v in b.values()) / max(1, tot),
                        "flags_per_100_emails": 100 * tot / (len(dflt) * len(gold_F))}
    res["T2_flag_precision"] = t2

    # ---------------- T3: stress tests
    others = {x.name: x for x in policies2()}
    alt = {"Q1": "Q2", "Q2": "Q3", "Q3": "Q4", "Q4": "Q2"}[policy]
    gold_alt = [strip(execute2(it, w, others[alt])) for it in lab_int]
    alt_share = float(np.mean([a["outcome"] != g["outcome"] for a, g in zip(gold_alt, gold_L)]))
    broke_L = np.array([real_feats({**r, "mentions": {**(r.get("mentions") or {}), "account_text": "???"}}, tools)[0] for r in d["sets"]["lab"]["req"]])
    broke_F = np.array([real_feats({**r, "mentions": {**(r.get("mentions") or {}), "account_text": "???"}}, tools)[0] for r in d["sets"]["fresh"]["req"]])

    def reviewer_metrics(A, Xf):
        pf, ppf = A.predict(Xf)
        r = collections.defaultdict(list)
        for m in dflt:
            sc = score_wrong(*decF[m], pf, ppf, Xf)
            r["auc"].append(auc(sc, ~okF[m]))
            r["r05"].append(recall_at(sc, ~okF[m], 0.05))
        return {"auc": float(np.nanmean(r["auc"])), "r05": float(np.mean(r["r05"])),
                "decision_accuracy": float((pf.argmax(1) == gold_out_F).mean())}

    t3 = {"share_of_mail_where_old_rules_decide_differently": alt_share}
    for n in (400, 1600):
        for name in ("baseline", "operator_error_15", "operator_error_30", "drift_50", "drift_80", "hidden_fact", "extraction_fail_20"):
            rows = []
            for draw in range(2 if n < 1600 else 1):
                idx = idx_of(n, draw)
                Xtr, Xte, replies = XL[idx].copy(), XF.copy(), [op_L[i] for i in idx]
                if name.startswith("operator_error"):
                    rep = op_replies(gold_L, int(name[-2:]) / 100, 777 + p + draw)
                    replies = [rep[i] for i in idx]
                if name.startswith("drift"):
                    share = int(name[-2:]) / 100
                    rep_alt = op_replies(gold_alt, 0.2 / 3, 555 + p + draw)
                    order = np.argsort(idx)                  # oldest part of the archive follows the old rules
                    stale = set(idx[order[: int(share * n)]].tolist())
                    replies = [rep_alt[i] if i in stale else op_L[i] for i in idx]
                if name == "hidden_fact":
                    Xtr[:, HIDE_IDX] = 0
                    Xte[:, HIDE_IDX] = 0
                if name == "extraction_fail_20":
                    r2 = random.Random(99 + draw)
                    ftr = np.array([r2.random() < 0.2 for _ in idx])
                    fte = np.array([r2.random() < 0.2 for _ in range(len(Xte))])
                    Xtr[ftr] = broke_L[idx][ftr]
                    Xte[fte] = broke_F[fte]
                rows.append(reviewer_metrics(Archive(Xtr, replies, draw), Xte))
            t3[f"{n}|{name}"] = {k: float(np.mean([r[k] for r in rows])) for k in rows[0]}
    res["T3_stress"] = t3

    # ---------------- T4: operator questions where the model is least sure
    t4 = {}
    rep5 = op_replies(gold_L, 0.05, 31337 + p)            # what an operator answers when asked now (5% wrong, as the pilot's oracle)
    for n0 in (100, 200):
        curves = collections.defaultdict(list)
        for seed in range(3):
            r3 = random.Random(50 + seed + n0)
            start = sorted(r3.sample(range(4000), n0))
            pool0 = [i for i in range(4000) if i not in set(start)]
            for strat in ("random", "least_sure"):
                have, lab = list(start), {i: op_L[i] for i in start}
                pool = list(pool0)
                r4 = random.Random(seed)
                pts = {}
                for k in range(0, 101, 10):
                    A = Archive(XL[have], [lab[i] for i in have], seed)
                    if k in (0, 20, 50, 100):
                        pts[k] = float((A.predict(XF)[0].argmax(1) == gold_out_F).mean())
                    if k == 100:
                        break
                    if strat == "random":
                        ask = r4.sample(pool, 10)
                    else:
                        cand = r4.sample(pool, 1500)
                        conf = A.predict(XL[cand])[0].max(1)
                        ask = [cand[j] for j in np.argsort(conf)[:10]]
                    for i in ask:
                        lab[i] = rep5[i]
                        have.append(i)
                    pool = [i for i in pool if i not in set(ask)]
                curves[strat].append(pts)
        t4[n0] = {s: {k: float(np.mean([c[k] for c in v])) for k in (0, 20, 50, 100)} for s, v in curves.items()}
    res["T4_questions"] = t4

    # ---------------- T5: difficulty by hidden rule (default runs)
    rules = d["sets"]["fresh"]["rule"]
    by = collections.defaultdict(lambda: [0, 0.0])
    for i, r in enumerate(rules):
        by[r][0] += 1
        by[r][1] += float(np.mean([okF[m][i] for m in dflt]))
    res["T5_by_rule"] = {r: {"share_of_mail": c / len(rules), "accuracy": s / c} for r, (c, s) in sorted(by.items(), key=lambda kv: -kv[1][0])}
    res["T5_overall"] = float(np.mean([okF[m].mean() for m in dflt]))

    (HERE / "results" / f"worldmodel_{policy}.json").write_text(json.dumps(res, indent=1))
    print(policy, "done")


if __name__ == "__main__":
    main()
