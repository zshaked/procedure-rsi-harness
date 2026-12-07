"""Probe: can a learned representation of the raw tool-call results stand in for derived facts? No LLM calls.

Four ways to represent one email together with what the tools return for it:

  hand   the 38 derived facts of reviewer_experiment.real_feats: tool results joined to each other and to the
         email (is the sender entitled to THIS account today, ledger total up to THE as-of date, stated figure
         against that total, ...). This is what a written procedure computes.
  raw    the same tool results, flattened, with no joins or comparisons (max entitlement level, all-time ledger
         total, dates as numbers, ...).
  latent a 64-dimension latent learned from the raw results: (a) unsupervised, SVD of the tokenised results;
         (b) supervised, the hidden layer of a small network trained on the archived decisions.
  text   SVD of the email text only (no tool calls).

Part 1: decision accuracy on fresh mail of a model trained on 1,600 / 4,000 archived replies, per representation.
Part 2: take the weak v6 procedures (arm H25), collect the fresh emails they get wrong, cluster those emails in
        each representation, and measure how well clusters line up with the hidden rule behind each mistake.
        This is the "does a latent space expose failure modes to a proposer" question.

Usage: python3 latent_probe.py <policy> [cache_dir]   -> results/latent_probe_<policy>.json
"""
from __future__ import annotations

import collections
import datetime as dt
import importlib.util
import json
import pickle
import random
import sys
import tempfile
import warnings
from pathlib import Path

import numpy as np
from sklearn.cluster import KMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import adjusted_mutual_info_score
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
warnings.filterwarnings("ignore")

from bench import OUTCOMES  # noqa: E402
from bench2 import export, perturb, strip  # noqa: E402
from env2 import make_intents, make_world  # noqa: E402
from reviewer_experiment import parse_date, parse_qty, real_feats  # noqa: E402


def od(s):
    return dt.date.fromisoformat(s).toordinal() - 739000 if s else -1


def raw_feats(req: dict, tools):
    """Tool results flattened. No joins between tools, no comparison with the email."""
    body = req["body"]
    if body.startswith("---------- Forwarded message"):
        body = body.split("\n\n", 1)[1] if "\n\n" in body else body
    c = tools.get_contact(req["from"])
    ents = tools.get_entitlements(c["contact_id"]) if c else []
    m = req.get("mentions") or {}
    ac = tools.search_accounts(m["account_text"]) if m.get("account_text") else []
    ic = tools.search_instruments(m["instrument_text"]) if m.get("instrument_text") else []
    aid = ac[0]["id"] if ac else None
    iid = ic[0]["id"] if ic else None
    prof = tools.get_client_profile(aid) if aid else None
    led = tools.get_ledger(aid, iid) if aid and iid else []
    ins = tools.get_instructions(aid, iid) if aid and iid else []
    ca = tools.get_corporate_actions(iid) if iid else []
    as_of = parse_date(body, req["sent"])
    cal = tools.get_calendar(as_of) if as_of else None
    ps = tools.get_position_summary(aid, iid, as_of or req["sent"]) if aid and iid else None
    sq = parse_qty(body)
    f = [float(c is not None), len(ents), max([e["level"] for e in ents], default=0),
         min([od(e["expires"]) for e in ents], default=-1), max([od(e["expires"]) for e in ents], default=-1), od(req["sent"]),
         float(bool(m.get("account_text"))), len(ac), float(bool(m.get("instrument_text"))), len(ic),
         float(bool(prof and prof["legal_hold"])), float(bool(prof and prof["no_email_confirm"])), len(prof["domains"]) if prof else 0,
         len(led), sum(t["qty"] for t in led) / 1000, min([od(t["date"]) for t in led], default=-1), max([od(t["date"]) for t in led], default=-1),
         len({t["sub_account"] for t in led}),
         sum(1 for x in ins if x["status"] == "matched"), sum(1 for x in ins if x["status"] == "unmatched"), sum(1 for x in ins if x["status"] == "cancelled"),
         sum(x["qty"] for x in ins if x["status"] == "matched") / 1000, max([od(x["settle_date"]) for x in ins], default=-1),
         float(bool(ca)), ca[0]["ratio"] if ca else 0, od(ca[0]["date"]) if ca else -1,
         ps["quantity"] / 1000 if ps else -1, od(as_of), float(cal["business_day"]) if cal else -1, sq / 1000 if sq is not None else -1]
    def b(v):   # coarse bins for the token view
        return "na" if v is None or v < 0 else str(int(np.log10(v + 1) * 2)) if v >= 10 else str(int(v))
    toks = [f"contact={int(c is not None)}", f"n_ent={len(ents)}"] + [f"ent_level={e['level']}" for e in ents] + \
           [f"n_acct={len(ac)}", f"n_instr={len(ic)}", f"legal_hold={int(bool(prof and prof['legal_hold']))}",
            f"no_email={int(bool(prof and prof['no_email_confirm']))}", f"n_ledger={b(len(led))}", f"ledger_total={b(sum(t['qty'] for t in led))}",
            f"n_matched={sum(1 for x in ins if x['status'] == 'matched')}", f"n_unmatched={sum(1 for x in ins if x['status'] == 'unmatched')}",
            f"split={int(bool(ca))}", f"summary={b(ps['quantity']) if ps else 'na'}", f"asof={'yes' if as_of else 'no'}",
            f"bday={cal['business_day'] if cal else 'na'}", f"stated={b(sq) if sq is not None else 'na'}", "dom=" + req["from"].split("@")[-1]] + \
           [f"profdom={d}" for d in (prof["domains"] if prof else [])]
    return f, " ".join(toks), req["subject"] + " " + body + " dom_" + req["from"].split("@")[-1].replace(".", "_")


def main() -> None:
    policy = sys.argv[1]
    cache = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/committee_cache")
    p = int(policy[1:])
    with open(cache / f"{policy}.pkl", "rb") as fh:
        d = pickle.load(fh)
    w = make_world(0)
    ref = Path(tempfile.mkdtemp(prefix="latent_ref_")) / policy
    export(policy, ref, 25, 0)
    sys.path.insert(0, str(ref))
    spec = importlib.util.spec_from_file_location("tools_ref", ref / "tools.py"); tools = importlib.util.module_from_spec(spec); spec.loader.exec_module(tools)
    reqL, reqF = d["sets"]["lab"]["req"], d["sets"]["fresh"]["req"]
    gold_L, gold_F, rule_F = d["sets"]["lab"]["gold"], d["sets"]["fresh"]["gold"], d["sets"]["fresh"]["rule"]
    lab_int = make_intents(w, 4000, seed=11000 + p)
    rng = random.Random(4242 + p)
    yL = np.array([OUTCOMES.index((perturb(strip(g), it, w, rng)[0] if rng.random() < 0.2 / 3 else g)["outcome"]) for g, it in zip(gold_L, lab_int)])
    yF = np.array([OUTCOMES.index(g["outcome"]) for g in gold_F])

    hand = lambda reqs: np.array([real_feats(r, tools)[0] for r in reqs])
    RL, RF_ = [raw_feats(r, tools) for r in reqL], [raw_feats(r, tools) for r in reqF]
    X = {"hand": (hand(reqL), hand(reqF)), "raw": (np.array([r[0] for r in RL]), np.array([r[0] for r in RF_]))}
    for name, k in (("latent_unsup", 1), ("text", 2)):
        tv = TfidfVectorizer(ngram_range=(1, 2), min_df=2, token_pattern=r"[^ ]+" if k == 1 else r"(?u)\b\w+\b").fit([r[k] for r in RL])
        A, B = tv.transform([r[k] for r in RL]), tv.transform([r[k] for r in RF_])
        svd = TruncatedSVD(n_components=min(64, A.shape[1] - 1), random_state=0).fit(A)
        X[name] = (svd.transform(A), svd.transform(B))
    res = {"policy": policy, "part1": {}, "part2": {}}
    rules = sorted(set(rule_F))

    def by_rule(pred):
        return float(np.mean([np.mean(pred[[i for i, r in enumerate(rule_F) if r == q]] == yF[[i for i, r in enumerate(rule_F) if r == q]]) for q in rules]))

    sup_latent = {}
    for n in (1600, 4000):
        idx = np.array(sorted(random.Random(1000 * n).sample(range(4000), n))) if n < 4000 else np.arange(4000)
        for name, (a, b) in X.items():
            pred = RandomForestClassifier(n_estimators=200, random_state=0, n_jobs=1).fit(a[idx], yL[idx]).predict(b)
            res["part1"][f"{name}|{n}"] = {"decision_accuracy": float((pred == yF).mean()), "by_rule": by_rule(pred)}
        sc = StandardScaler().fit(X["raw"][0][idx])
        mlp = MLPClassifier(hidden_layer_sizes=(128, 64), max_iter=400, random_state=0, early_stopping=False).fit(sc.transform(X["raw"][0][idx]), yL[idx])
        pred = mlp.predict(sc.transform(X["raw"][1]))
        res["part1"][f"latent_sup|{n}"] = {"decision_accuracy": float((pred == yF).mean()), "by_rule": by_rule(pred)}
        if n == 1600:      # hidden-layer activations = the supervised latent, used in part 2
            h = sc.transform(X["raw"][1])
            for W, b0 in zip(mlp.coefs_[:-1], mlp.intercepts_[:-1]):
                h = np.maximum(0, h @ W + b0)
            sup_latent = h

    # ---- part 2: do clusters of a weak procedure's mistakes line up with the hidden rules?
    reps = {"hand": StandardScaler().fit_transform(X["hand"][1]), "raw": StandardScaler().fit_transform(X["raw"][1]),
            "latent_unsup": X["latent_unsup"][1], "latent_sup": sup_latent, "text": X["text"][1]}
    rows = collections.defaultdict(list)
    for run in sorted((HERE / "results" / "arms_v6").glob(f"{policy}_H25_r*")):
        spec = importlib.util.spec_from_file_location("proc_" + run.name, run / "procedure.py"); proc = importlib.util.module_from_spec(spec); spec.loader.exec_module(proc)
        out = []
        for r in reqF:
            try:
                o = proc.respond(r, tools).get("outcome")
            except Exception:  # noqa: BLE001
                o = None
            out.append(OUTCOMES.index(o) if o in OUTCOMES else -1)
        out = np.array(out)
        err = np.where(out != yF)[0]
        true = [rule_F[i] for i in err]
        k = min(8, max(2, len(set(true))))
        rows["n_errors"].append(len(err)); rows["n_rules"].append(len(set(true)))
        pair = [f"{out[i]}>{yF[i]}" for i in err]
        def purity(lab):
            g = collections.defaultdict(list)
            for l, t in zip(lab, true):
                g[l].append(t)
            return sum(max(collections.Counter(v).values()) for v in g.values()) / len(true)
        rows["decision_pair|ami"].append(adjusted_mutual_info_score(true, pair)); rows["decision_pair|purity"].append(purity(pair))
        rows["decision_pair|groups"].append(len(set(pair)))
        for name, Z in reps.items():
            lab = KMeans(n_clusters=k, n_init=5, random_state=0).fit_predict(Z[err])
            rows[f"{name}|ami"].append(adjusted_mutual_info_score(true, lab)); rows[f"{name}|purity"].append(purity(lab))
            both = [f"{a}|{b}" for a, b in zip(pair, lab)]
        res["part2"]["runs"] = res["part2"].get("runs", []) + [run.name]
    res["part2"].update({k: float(np.mean(v)) for k, v in rows.items()})
    (HERE / "results" / f"latent_probe_{policy}.json").write_text(json.dumps(res, indent=1))
    print(policy, "done")


if __name__ == "__main__":
    main()
