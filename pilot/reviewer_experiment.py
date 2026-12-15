"""Can a trained model do the reviewer's job? No LLM calls.

The reviewer's job here: given an email and the procedure's answer, say how likely the answer is wrong,
so the suspicious cases go to a person (or to the proposer) first.

Three reviewers are scored on the same 2,000 fresh emails, for each of the saved v4 "default" runs:

  agreement      needs no training: how many other independent runs gave a different answer (1, 2 or 5 others)
  archive model  trained on n archived operator replies (with the benchmark's operator error rate); flags
                 answers whose decision it finds unlikely. Needs no operator time.
  error model    trained on n answers of this same procedure that an operator has marked right or wrong.

Features, by mode:
  real     (use this one) built from the email and the tools only: every attribute the system of record
           exposes for the request, plus parsed date and quantity. No hidden fields.
  perfect  bench2.feats on the hidden intent: the benchmark's own "perfect parse" features. Upper bound.

Metric: AUROC for "this answer is wrong", and the share of the run's mistakes found in the top 5% / 10% flagged.

Usage: python3 reviewer_experiment.py <policy> [cache_dir] [real|perfect]   -> results/reviewer_<policy>[_real].json
       (run committee_cache.py for the policy first; set OMP_NUM_THREADS=1 when running policies in parallel)
"""
from __future__ import annotations

import itertools
import json
import pickle
import random
import sys
import warnings
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.metrics import roc_auc_score

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
warnings.filterwarnings("ignore")

from bench import OUTCOMES, grade  # noqa: E402
from bench2 import feats, perturb, response, strip  # noqa: E402
from env2 import make_intents, make_world  # noqa: E402

SIZES = [25, 50, 100, 200, 400, 800, 1600, 4000]
DRAWS = {25: 4, 50: 4, 100: 4, 200: 4, 400: 3, 800: 3, 1600: 2, 4000: 1}
RHO_OP = 0.2


MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_date(text: str, sent: str):
    """As-of date written in the email, or None. Covers the formats that occur in the emails."""
    import datetime as dt
    import re
    t = text.lower()
    s0 = dt.date.fromisoformat(sent)
    try:
        if re.search(r"end of last month|month-end|last day of last month", t):
            return (dt.date(s0.year, s0.month, 1) - dt.timedelta(days=1)).isoformat()
        if "yesterday" in t:
            return (s0 - dt.timedelta(days=1)).isoformat()
        m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
        if m:
            return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t)
        if m:
            return dt.date(int(m[3]), int(m[1]), int(m[2])).isoformat()
        m = re.search(r"\b(\d{1,2})[- ]([a-z]{3})[a-z]*[- ](\d{4})\b", t)
        if m and m[2] in MONTHS:
            return dt.date(int(m[3]), MONTHS[m[2]], int(m[1])).isoformat()
        m = re.search(r"\b([a-z]{3})[a-z]* (\d{1,2}), (\d{4})\b", t)
        if m and m[1] in MONTHS:
            return dt.date(int(m[3]), MONTHS[m[1]], int(m[2])).isoformat()
    except ValueError:
        return None
    return None


def parse_qty(text: str):
    import re
    m = re.search(r"(?:records show|we have|figure is|we show)\s+([\d][\d,\.]*)\s*(mm|k)?", text.lower())
    if not m:
        return None
    try:
        v = float(m[1].replace(",", "").rstrip("."))
    except ValueError:
        return None
    return int(round(v * {"k": 1_000, "mm": 1_000_000, None: 1}[m[2]]))


def real_feats(req: dict, tools) -> tuple[list[float], dict]:
    """Everything the system of record says about this request. Uses only the email and the tools:
    no hidden fields, and no feature that encodes a desk rule."""
    body = req["body"]
    if body.startswith("---------- Forwarded message"):
        body = body.split("\n\n", 1)[1] if "\n\n" in body else body
    sent, sender = req["sent"], req["from"]
    dom = sender.split("@")[-1]
    c = tools.get_contact(sender)
    ents = tools.get_entitlements(c["contact_id"]) if c else []
    live = [e for e in ents if e["expires"] >= sent]
    at, it_ = (req.get("mentions") or {}).get("account_text"), (req.get("mentions") or {}).get("instrument_text")
    cands = tools.search_accounts(at) if at else []
    implicit = (not at) and len(live) == 1
    aid = cands[0]["id"] if len(cands) == 1 else (live[0]["account_id"] if implicit else None)
    ic = tools.search_instruments(it_) if it_ else []
    iid = ic[0]["id"] if len(ic) == 1 else None
    as_of = parse_date(body, sent)
    eff = as_of or sent
    cal = tools.get_calendar(eff)
    prof = tools.get_client_profile(aid) if aid else None
    ent_a = [e for e in ents if aid and e["account_id"] == aid]
    lvl = max([e["level"] for e in ent_a if e["expires"] >= sent], default=0)
    inst = tools.get_instrument(iid) if iid else None
    split = (tools.get_corporate_actions(iid) or [None])[0] if iid else None
    raw = adj = 0
    subs = set()
    pend_m = pend_u = npend = 0
    summ = None
    if aid and iid:
        for tx in tools.get_ledger(aid, iid):
            if tx["date"] <= eff:
                raw += tx["qty"]
                adj += tx["qty"] * (split["ratio"] if split and tx["date"] < split["date"] <= eff else 1)
                subs.add(tx["sub_account"])
        for x in tools.get_instructions(aid, iid):
            if x["settle_date"] > eff and x["status"] != "cancelled":
                npend += 1
                if x["status"] == "matched":
                    pend_m += x["qty"]
                else:
                    pend_u += x["qty"]
        ps = tools.get_position_summary(aid, iid, eff)
        summ = ps["quantity"] if ps else None
    sq = parse_qty(body)
    import datetime as dt
    gap = (dt.date.fromisoformat(sent) - dt.date.fromisoformat(eff)).days
    f = [float(c is not None), len(ents), len(live), float(bool(at)), len(cands), float(aid is not None), float(implicit),
         lvl, float(bool(ent_a)), float(bool(ent_a) and lvl == 0),
         float(bool(prof and dom in prof["domains"])), float(any(dom in (tools.get_client_profile(e["account_id"]) or {"domains": []})["domains"] for e in live)),
         float(bool(prof and prof["legal_hold"])), float(bool(prof and prof["no_email_confirm"])),
         float(bool(it_)), len(ic), float(iid is not None), float(bool(inst and it_ and (inst.get("old_ticker") or "").lower() == it_.lower())),
         float(split is not None), float(bool(split and split["date"] <= eff)),
         float(as_of is not None), float(eff > sent), float(cal["business_day"]), gap,
         raw / 1000, adj / 1000, float(adj > 0), len(subs), (summ / 1000 if summ is not None else -1),
         pend_m / 1000, pend_u / 1000, npend,
         float(sq is not None), (sq / 1000 if sq is not None else -1), (sq / adj if (sq is not None and adj) else -1),
         (abs(sq - adj) / adj if (sq is not None and adj) else -1), (abs(sq - adj - pend_m) / (adj + pend_m) if (sq is not None and adj + pend_m) else -1),
         (sq / raw if (sq is not None and raw) else -1)]
    return f, {"pending": pend_m or None, "as_of": as_of, "stated": sq, "account_id": aid, "instrument_id": iid}


def recall_at(score: np.ndarray, err: np.ndarray, q: float) -> float:
    """Expected share of errors among the top q fraction by score, ties broken at random."""
    n, budget, tot = len(score), q * len(score), max(1, int(err.sum()))
    got = 0.0
    for s in np.unique(score)[::-1]:
        m = score == s
        k = int(m.sum())
        if budget <= 0:
            break
        take = min(1.0, budget / k)
        got += take * err[m].sum()
        budget -= k
    return float(got / tot)


def auc(score: np.ndarray, err: np.ndarray) -> float:
    return float(roc_auc_score(err, score)) if 0 < err.sum() < len(err) else float("nan")


def fit(kind: str, X: np.ndarray, y: np.ndarray, seed: int, balanced: bool = False):
    if len(set(y.tolist())) < 2:
        return None
    if kind == "rf":
        m = RandomForestClassifier(n_estimators=200, min_samples_leaf=1, random_state=seed, n_jobs=1,
                                   class_weight="balanced_subsample" if balanced else None)
    else:
        m = HistGradientBoostingClassifier(max_iter=100, learning_rate=0.1, min_samples_leaf=max(2, min(20, len(y) // 40)),
                                           random_state=seed, early_stopping=False, class_weight="balanced" if balanced else None)
    return m.fit(X, y)


def resp_feats(slim: list) -> np.ndarray:
    rows = []
    for r in slim:
        o = r["outcome"] if isinstance(r, dict) and r.get("outcome") in OUTCOMES else None
        s = (r or {}).get("settled") if isinstance(r, dict) else None
        rows.append([float(o == k) for k in OUTCOMES] + [float(o is None),
                    float(bool((r or {}).get("as_of_assumed"))), float(bool((r or {}).get("pending"))),
                    float((r or {}).get("account_id") is None), float((r or {}).get("instrument_id") is None),
                    float((r or {}).get("as_of") is None), (s / 1000 if isinstance(s, (int, float)) else -1)])
    return np.array(rows, dtype=float)


def main() -> None:
    policy = sys.argv[1]
    cache = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/committee_cache")
    mode = sys.argv[3] if len(sys.argv) > 3 else "perfect"      # perfect = bench2.feats on the hidden intent; real = email + tools only
    p = int(policy[1:])
    with open(cache / f"{policy}.pkl", "rb") as f:
        d = pickle.load(f)
    w = make_world(0)
    lab_int, fr_int = make_intents(w, 4000, seed=11000 + p), make_intents(w, 2000, seed=7000 + p)
    if mode == "perfect":
        FL, FF = [feats(it, w) for it in lab_int], [feats(it, w) for it in fr_int]
    else:
        import importlib.util
        import tempfile
        from bench2 import export
        ref = Path(tempfile.mkdtemp(prefix="reviewer_ref_")) / policy
        export(policy, ref, 25, 0)
        sys.path.insert(0, str(ref))
        spec = importlib.util.spec_from_file_location("tools_ref", ref / "tools.py")
        tools = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tools)
        FL = [real_feats(r, tools) for r in d["sets"]["lab"]["req"]]
        FF = [real_feats(r, tools) for r in d["sets"]["fresh"]["req"]]
        chk = lambda F, ints: {"as_of": float(np.mean([f["as_of"] == it.as_of for (_, f), it in zip(F, ints)])),
                               "stated_qty": float(np.mean([f["stated"] == it.stated_qty for (_, f), it in zip(F, ints)]))}
        print(policy, "parse agreement with the hidden intent:", chk(FF, fr_int), flush=True)
    XL, XF = np.array([x for x, _ in FL]), np.array([x for x, _ in FF])
    facts_F = [f for _, f in FF]
    gold_L, gold_F = d["sets"]["lab"]["gold"], d["sets"]["fresh"]["gold"]

    # historical operator replies for the 4,000 "history" emails, with the benchmark's own operator error model
    rng = random.Random(4242 + p)
    op_L = [perturb(strip(g), it, w, rng)[0] if rng.random() < RHO_OP / 3 else g for g, it in zip(gold_L, lab_int)]
    y_out = np.array([OUTCOMES.index(r["outcome"]) for r in op_L])
    pend_mask = np.array([r["outcome"] == "CONFIRMED" and bool(f["pending"]) for r, (_, f) in zip(op_L, FL)])
    y_pend = np.array([bool(r.get("pending")) for r in op_L])

    runs = sorted(n for n, r in d["runs"].items() if r["exp"] == "v4" and r["arm"] == "default")
    key_F = {m: d["runs"][m]["sets"]["fresh"]["key"] for m in runs}
    err_F = {m: ~np.array(d["runs"][m]["sets"]["fresh"]["ok"], dtype=bool) for m in runs}
    err_L = {m: ~np.array(d["runs"][m]["sets"]["lab"]["ok"], dtype=bool) for m in runs}
    out_F = {m: [s["outcome"] if s and s.get("outcome") in OUTCOMES else None for s in d["runs"][m]["sets"]["fresh"]["slim"]] for m in runs}
    pendresp_F = {m: np.array([bool(s and s.get("pending")) for s in d["runs"][m]["sets"]["fresh"]["slim"]]) for m in runs}
    RL = {m: resp_feats(d["runs"][m]["sets"]["lab"]["slim"]) for m in runs}
    RF_ = {m: resp_feats(d["runs"][m]["sets"]["fresh"]["slim"]) for m in runs}
    N = len(gold_F)
    gold_out_F = [g["outcome"] for g in gold_F]
    res = {"policy": policy, "mode": mode, "runs": runs,
           "decision_accuracy_runs": float(np.mean([np.mean([o == g for o, g in zip(out_F[m], gold_out_F)]) for m in runs])), "error_rate": {m: float(err_F[m].mean()) for m in runs},
           "committee": {}, "imitator": {}, "error_model": {}, "combo": {}}

    # ---- committee as reviewer
    diff = {(a, b): np.array([x != y for x, y in zip(key_F[a], key_F[b])]) for a in runs for b in runs if a != b}
    for K in (2, 3, 6):
        if K > len(runs):
            continue
        rows = []
        for m in runs:
            others = [o for o in runs if o != m]
            for part in itertools.combinations(others, K - 1):
                score = sum(diff[(m, o)].astype(float) for o in part)
                flagged = score > 0
                rows.append({"auc": auc(score, err_F[m]), "r05": recall_at(score, err_F[m], 0.05), "r10": recall_at(score, err_F[m], 0.10),
                             "flag": float(flagged.mean()), "caught": float((err_F[m] & flagged).sum() / max(1, err_F[m].sum())),
                             "acc_unflagged": float(1 - (err_F[m] & ~flagged).sum() / max(1, (~flagged).sum()))})
        res["committee"][K] = {k: float(np.nanmean([r[k] for r in rows])) for k in rows[0]}

    # ---- trained reviewers
    for n in SIZES:
        for kind in ("rf", "gb"):
            im_rows, em_rows, pol_acc, combo, dec_acc = [], [], [], [], []
            for draw in range(DRAWS[n]):
                r2 = random.Random(1000 * n + draw)
                idx = np.array(sorted(r2.sample(range(4000), n))) if n < 4000 else np.arange(4000)
                # imitator: decision model + "report pending?" model, trained on historical replies
                mo = fit(kind, XL[idx], y_out[idx], draw)
                pm = idx[pend_mask[idx]]
                mp = fit(kind, XL[pm], y_pend[pm], draw) if len(pm) >= 4 else None
                dflt_pend = bool(y_pend[pm].mean() >= 0.5) if len(pm) else True
                if mo is None:
                    continue
                proba = np.zeros((N, len(OUTCOMES)))
                proba[:, mo.classes_] = mo.predict_proba(XF)
                ppend = mp.predict_proba(XF)[:, list(mp.classes_).index(True)] if mp is not None and True in mp.classes_ else np.full(N, float(dflt_pend))
                pred = proba.argmax(1)
                # the imitator as a stand-alone policy (same construction as bench2.tree_run)
                dec_acc.append(np.mean([OUTCOMES[pred[i]] == gold_out_F[i] for i in range(N)]))
                pol_acc.append(np.mean([grade(response(OUTCOMES[pred[i]], facts_F[i], bool(ppend[i] >= 0.5)), gold_F[i])[0] for i in range(N)])
                               if mode == "perfect" else float("nan"))
                for m in runs:
                    po = np.array([proba[i, OUTCOMES.index(o)] if o else 0.0 for i, o in enumerate(out_F[m])])
                    conf = np.array([o == "CONFIRMED" for o in out_F[m]])
                    has_pend = np.array([bool(f["pending"]) for f in facts_F])
                    pp = np.where(pendresp_F[m], ppend, 1 - ppend)
                    score = 1 - np.where(conf & has_pend, po * pp, po)
                    disagree = np.array([o != OUTCOMES[pred[i]] for i, o in enumerate(out_F[m])]) | \
                        (conf & has_pend & (pendresp_F[m] != (ppend >= 0.5)))
                    im_rows.append({"auc": auc(score, err_F[m]), "r05": recall_at(score, err_F[m], 0.05), "r10": recall_at(score, err_F[m], 0.10),
                                    "flag": float(disagree.mean()), "caught": float((err_F[m] & disagree).sum() / max(1, err_F[m].sum())),
                                    "acc_unflagged": float(1 - (err_F[m] & ~disagree).sum() / max(1, (~disagree).sum()))})
                    # imitator plus one or two other runs
                    others = [o for o in runs if o != m]
                    for extra in (1, 2):
                        if extra > len(others):
                            continue
                        for part in itertools.combinations(others, extra):
                            fl = disagree | (sum(diff[(m, o)].astype(int) for o in part) > 0)
                            combo.append({"extra": extra, "flag": float(fl.mean()), "caught": float((err_F[m] & fl).sum() / max(1, err_F[m].sum())),
                                          "acc_unflagged": float(1 - (err_F[m] & ~fl).sum() / max(1, (~fl).sum()))})
                    # error model: trained on n verified answers of this same run
                    me = fit(kind, np.hstack([XL[idx], RL[m][idx]]), err_L[m][idx], draw, balanced=True)
                    if me is None:
                        sc = np.zeros(N)
                    else:
                        sc = me.predict_proba(np.hstack([XF, RF_[m]]))[:, list(me.classes_).index(True)]
                    em_rows.append({"auc": auc(sc, err_F[m]) if me is not None else 0.5, "r05": recall_at(sc, err_F[m], 0.05),
                                    "r10": recall_at(sc, err_F[m], 0.10), "positives": int(err_L[m][idx].sum())})
            if im_rows:
                res["imitator"][f"{n}|{kind}"] = {**{k: float(np.nanmean([r[k] for r in im_rows])) for k in im_rows[0]},
                                                  "policy_accuracy": float(np.mean(pol_acc)), "decision_accuracy": float(np.mean(dec_acc))}
                res["error_model"][f"{n}|{kind}"] = {k: float(np.nanmean([r[k] for r in em_rows])) for k in em_rows[0]}
                for extra in (1, 2):
                    c = [r for r in combo if r["extra"] == extra]
                    if c:
                        res["combo"][f"{n}|{kind}|{extra}"] = {k: float(np.mean([r[k] for r in c])) for k in ("flag", "caught", "acc_unflagged")}
            print(policy, n, kind, "done", flush=True)
            (HERE / "results" / f"reviewer_{policy}{'' if mode == 'perfect' else '_' + mode}.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
