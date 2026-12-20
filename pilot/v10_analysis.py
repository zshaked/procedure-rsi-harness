"""v10: gate size, accept rules, and a routing threshold with a guarantee. Pre-registered in PREREG_v10.md.
No model calls. Run from pilot/ after `rebuild.py` (needs data2/) and `route_tail.py --cases`.

  python3 v10_analysis.py          writes results/v10_gate.json and results/v10_routing.json
"""
from __future__ import annotations

import json
import math
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from scipy.stats import beta

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bench import grade  # noqa: E402
from bench2 import load2, perturb  # noqa: E402
from env2 import make_world  # noqa: E402
import v6_build  # noqa: E402
import v9_build as V9  # noqa: E402

RES = HERE / "results"
POLICIES = ["Q0", "Q1", "Q2", "Q3", "Q4"]
NS = [50, 100, 200, 400]
RULES = ["R0", "R1", "R2", "R3", "R4"]
N_DRAWS = 2000
POOL_N = 4000
BINS = [(-1e9, -10), (-10, -5), (-5, -2), (-2, 2), (2, 5), (5, 10), (10, 1e9)]
BIN_NAMES = ["<=-10", "-10..-5", "-5..-2", "-2..+2", "+2..+5", "+5..+10", ">=+10"]
SIZES = [2, 3, 5, 7.5, 10, 15]


# --------------------------------------------------------------------------- data

def pool(policy: str):
    """4,000 labeled emails: (request, operator reply). Seeds as pre-registered."""
    p = int(policy[1:])
    w = make_world(0)
    rows = v6_build.gen(policy, w, POOL_N, 21000 + p, 211)
    rng = random.Random(5252 + p)
    out = []
    for it, req, gold in rows:
        reply = perturb(gold, it, w, rng)[0] if rng.random() < 0.2 / 3 else gold
        out.append((req, reply))
    return out


def answers(src: str, name: str, reqs, tools):
    return V9.run(V9.load_src(src, name), reqs, tools)


def variant_vectors(policy: str):
    """Per variant: agreement with operator replies on the pool, and true accuracy on fresh mail."""
    tools = V9.tools_for(policy)
    pl = pool(policy)
    fr = V9.fresh(policy)
    variants = {"ref": V9.render(V9.POL[policy])}
    for f in list(V9.param_faults(V9.POL[policy])) + list(V9.STRUCT):
        variants[f] = V9.faulty_source(policy, [f])
    agree, truth = {}, {}
    for name, src in variants.items():
        a = answers(src, f"{policy}_{name}", [q for q, _ in pl], tools)
        agree[name] = [bool(grade(o, r)[0]) for o, (_, r) in zip(a, pl)]
        b = answers(src, f"{policy}_{name}_f", [q for q, _ in fr], tools)
        truth[name] = float(np.mean([grade(o, g)[0] for o, (_, g) in zip(b, fr)]))
    return policy, agree, truth


def proc_vectors(policy: str, path: Path, gate_rows, sv_rows):
    tools = V9.tools_for(policy)
    src = path.read_text()
    pl = pool(policy)
    fr = V9.fresh(policy)
    tag = path.parent.name
    pool_a = [bool(grade(o, r)[0]) for o, (_, r) in zip(answers(src, tag + "p", [q for q, _ in pl], tools), pl)]
    fresh_a = float(np.mean([grade(o, g)[0] for o, (_, g) in zip(answers(src, tag + "f", [q for q, _ in fr], tools), fr)]))
    sv_a = [bool(grade(o, r["hidden"]["operator_reply"])[0])
            for o, r in zip(answers(src, tag + "s", [r["request"] for r in sv_rows], tools), sv_rows)]
    return {"pool": pool_a, "fresh": fresh_a, "sv": sv_a, "gate": sv_a[50:]}


# --------------------------------------------------------------------------- rules

_TAIL: dict[int, np.ndarray] = {}


def tail(m: int) -> np.ndarray:
    """tail(m)[k] = P[Binomial(m, 0.5) >= k], k = 0..m+1."""
    if m not in _TAIL:
        pmf = np.array([math.comb(m, k) for k in range(m + 1)], dtype=float) / 2.0 ** m
        t = np.concatenate([np.cumsum(pmf[::-1])[::-1], [0.0]])
        _TAIL[m] = t
    return _TAIL[m]


_T2 = None


def sign_p(n01: np.ndarray, n10: np.ndarray) -> np.ndarray:
    """P[Binomial(n01 + n10, 0.5) >= n01], elementwise (table lookup, m <= 400)."""
    global _T2
    if _T2 is None:
        _T2 = np.zeros((POOL_N // 10 + 1, POOL_N // 10 + 2))
        for m in range(_T2.shape[0]):
            _T2[m, :m + 2] = tail(m)
    return _T2[(n01 + n10).astype(int), n01.astype(int)]


def decide(old: np.ndarray, new: np.ndarray):
    """old, new: bool arrays [draws, n] in drawn order. Returns accept arrays per rule and R4 cases read."""
    a_old, a_new = old.sum(1), new.sum(1)
    d01 = (new & ~old)
    d10 = (old & ~new)
    n01, n10 = d01.sum(1), d10.sum(1)
    acc = {
        "R0": a_new >= a_old,
        "R1": a_new > a_old,
        "R2": sign_p(n01, n10) <= 0.10,
        "R3": ~(sign_p(n10, n01) <= 0.10),
    }
    c01, c10 = np.cumsum(d01, 1), np.cumsum(d10, 1)
    up = 0.405 * c01 - 0.693 * c10
    down = 0.405 * c10 - 0.693 * c01
    n = old.shape[1]
    hit_up = np.where((up >= 2.944).any(1), (up >= 2.944).argmax(1), n)
    hit_dn = np.where((down >= 2.944).any(1), (down >= 2.944).argmax(1), n)
    acc["R4"] = hit_up < hit_dn
    read = np.minimum(np.minimum(hit_up, hit_dn) + 1, n)
    return acc, read


# --------------------------------------------------------------------------- analysis 1 and 2

def draws_for_all():
    rng = np.random.default_rng(0)
    return {p: {n: np.stack([rng.choice(POOL_N, n, replace=False) for _ in range(N_DRAWS)]) for n in NS}
            for p in POLICIES}


def binof(e):
    for name, (lo, hi) in zip(BIN_NAMES, BINS):
        if lo <= e < hi or (name == ">=+10" and e >= 10):
            return name
    return BIN_NAMES[-1]


def analysis1(vec, truth, draws):
    edits = []
    for p in POLICIES:
        names = list(vec[p])
        A = {v: np.array(vec[p][v]) for v in names}
        for n in NS:
            G = {v: A[v][draws[p][n]] for v in names}
            for o in names:
                for w in names:
                    if o == w:
                        continue
                    eff = 100 * (truth[p][w] - truth[p][o])
                    acc, read = decide(G[o], G[w])
                    typ = "repair" if w == "ref" else ("break" if o == "ref" else "swap")
                    edits.append({"policy": p, "old": o, "new": w, "n": n, "type": typ, "effect": round(eff, 3),
                                  **{f"acc_{r}": float(acc[r].mean()) for r in RULES},
                                  "R4_read": float(read.mean())})
    return edits


def summarize1(edits):
    rep = {"acceptance_by_bin": {}, "wrong_by_band": {}, "smallest_judgeable": {}, "R4_read_ge5": {}}
    for n in NS:
        E = [e for e in edits if e["n"] == n]
        for r in RULES:
            key = f"n{n}_{r}"
            rep["acceptance_by_bin"][key] = {
                b: {"rate": round(float(np.mean([e[f"acc_{r}"] for e in E if binof(e["effect"]) == b])), 4)
                    if any(binof(e["effect"]) == b for e in E) else None,
                    "edits": sum(binof(e["effect"]) == b for e in E)} for b in BIN_NAMES}

            def wrong(es, direction):
                if not es:
                    return None
                return float(np.mean([1 - e[f"acc_{r}"] if direction == "helpful" else e[f"acc_{r}"] for e in es]))
            band = {}
            for lo, hi, nm in [(2, 5, "2-5"), (5, 10, "5-10"), (10, 1e9, ">=10")]:
                for d in ["helpful", "harmful"]:
                    for t in ["pure", "swap"]:
                        es = [e for e in E if lo <= abs(e["effect"]) < hi
                              and (e["effect"] > 0) == (d == "helpful")
                              and ((e["type"] != "swap") if t == "pure" else (e["type"] == "swap"))]
                        w = wrong(es, d)
                        band[f"{nm}|{d}|{t}"] = {"wrong": None if w is None else round(w, 4), "edits": len(es)}
            rep["wrong_by_band"][key] = band
            sj = None
            for s in SIZES:
                h = wrong([e for e in E if e["effect"] >= s], "helpful")
                m = wrong([e for e in E if e["effect"] <= -s], "harmful")
                worst = max(x for x in (h, m) if x is not None) if (h is not None or m is not None) else None
                if worst is not None and worst <= 0.10:
                    sj = s
                    break
            rep["smallest_judgeable"][key] = sj if sj is not None else ">15"
        es = [e for e in E if abs(e["effect"]) >= 5]
        rep["R4_read_ge5"][f"n{n}"] = round(float(np.mean([e["R4_read"] for e in es])), 2)
    return rep


def analysis2(draws):
    out = []
    for p in ["Q1", "Q2", "Q3"]:
        sv = [r for r in load2(p) if r["role"] == "search_validation"]
        assert len(sv) == 100
        for rep in (1, 2):
            st = json.loads((RES / "arms_v8" / f"{p}_L_r{rep}.state.json").read_text())
            gates = [g for g in st["log"] if "gate_old" in g]
            kept = RES / "arms_v6" / f"{p}_H25_r{rep}" / "procedure.py"
            for g in gates:
                k = g["round"]
                new = RES / "arms_v8" / f"{p}_L{k}_r{rep}" / "procedure.py"
                V_old = proc_vectors(p, kept, None, sv)
                V_new = proc_vectors(p, new, None, sv)
                po, pn = np.array(V_old["pool"]), np.array(V_new["pool"])
                row = {"policy": p, "rep": rep, "round": k, "old": str(kept.relative_to(HERE)),
                       "new": str(new.relative_to(HERE)),
                       "true_effect": round(100 * (V_new["fresh"] - V_old["fresh"]), 2),
                       "v8_gate_saved": [g["gate_old"], g["gate_new"], g["kept"]],
                       "v8_gate_recomputed": [sum(V_old["gate"]), sum(V_new["gate"])],
                       "agreement": {
                           "gate50": [sum(V_old["gate"]) / 50, sum(V_new["gate"]) / 50],
                           "sv100": [sum(V_old["sv"]) / 100, sum(V_new["sv"]) / 100],
                           "pool4000": [float(po.mean()), float(pn.mean())],
                           "fresh_truth": [V_old["fresh"], V_new["fresh"]]},
                       "pool_accept": {}, "actual50": {}}
                for n in NS:
                    acc, read = decide(po[draws[p][n]], pn[draws[p][n]])
                    row["pool_accept"][f"n{n}"] = {r: round(float(acc[r].mean()), 4) for r in RULES}
                    row["pool_accept"][f"n{n}"]["R4_read"] = round(float(read.mean()), 1)
                    if n == 50:
                        diffs = (pn[draws[p][n]].sum(1) - po[draws[p][n]].sum(1))
                        actual = sum(V_new["gate"]) - sum(V_old["gate"])
                        row["gate50_diff_actual"] = int(actual)
                        row["gate50_diff_pool_pct_le"] = round(float((diffs <= actual).mean()), 4)
                        row["gate50_diff_pool_pct_ge"] = round(float((diffs >= actual).mean()), 4)
                acc, read = decide(np.array([V_old["gate"]]), np.array([V_new["gate"]]))
                row["actual50"] = {r: bool(acc[r][0]) for r in RULES}
                row["actual50"]["R4_read"] = int(read[0])
                out.append(row)
                if g["kept"]:
                    kept = new
    return out


# --------------------------------------------------------------------------- analysis 3

THRESH = [("answer_nothing", None), ("dis_or_conf<0.99", 0.99), ("dis_or_conf<0.95", 0.95),
          ("dis_or_conf<0.9", 0.9), ("dis_or_conf<0.8", 0.8), ("dis_or_conf<0.7", 0.7),
          ("dis_or_conf<0.6", 0.6), ("dis_or_conf<0.5", 0.5), ("dis_only", 0.0), ("route_nothing", "none")]


def answered_mask(dis, conf, t):
    if t is None:
        return np.zeros(len(dis), bool)
    if t == "none":
        return np.ones(len(dis), bool)
    return ~(dis | (conf < t))


def cp_upper(k, m, conf=0.90):
    if m == 0:
        return 0.0
    if k >= m:
        return 1.0
    return float(beta.ppf(conf, k + 1, m - k))


def analysis3():
    rows = [json.loads(l) for l in (RES / "route_tail_cases.jsonl").read_text().splitlines()]
    runs = {}
    for r in rows:
        runs.setdefault(r["run"], []).append(r)
    rng = np.random.default_rng(0)
    res = []
    for run in sorted(runs):
        R = sorted(runs[run], key=lambda x: x["k"])
        ok = np.array([x["ok"] for x in R]); dis = np.array([x["disagree"] for x in R])
        conf = np.array([x["conf"] for x in R], float)
        masks = [answered_mask(dis, conf, t) for _, t in THRESH]
        for cal in (100, 300, 1000):
            for _ in range(200):
                perm = rng.permutation(len(R))
                ci, ti = perm[:cal], perm[cal:]
                for eps in (0.005, 0.01, 0.02):
                    chosen = 0
                    for j, m in enumerate(masks):
                        mc = m[ci]
                        k = int((mc & ~ok[ci]).sum()); n_ans = int(mc.sum())
                        if j == 0 or cp_upper(k, n_ans) <= eps:
                            chosen = j
                        else:
                            break
                    mt = masks[chosen][ti]
                    cov = float(mt.mean())
                    risk = float((mt & ~ok[ti]).sum() / mt.sum()) if mt.sum() else 0.0
                    res.append({"run": run, "arm": R[0]["arm"], "cal": cal, "eps": eps, "chosen": THRESH[chosen][0],
                                "coverage": cov, "risk": risk, "exceeds": risk > eps})
        fixed = {}
        for name, m in [("dis_only", masks[8]), ("dis_or_conf<0.7", masks[5])]:
            fixed[name] = {"coverage": float(m.mean()), "risk": float((m & ~ok).sum() / m.sum())}
        res.append({"run": run, "arm": R[0]["arm"], "fixed": fixed})
    return res


def summarize3(res):
    reps = [r for r in res if "cal" in r]
    out = {"pooled": {}, "by_arm": {}, "fixed": {}}
    for cal in (100, 300, 1000):
        for eps in (0.005, 0.01, 0.02):
            s = [r for r in reps if r["cal"] == cal and r["eps"] == eps]
            out["pooled"][f"cal{cal}_eps{eps}"] = {
                "coverage": round(float(np.mean([r["coverage"] for r in s])), 4),
                "risk": round(float(np.mean([r["risk"] for r in s])), 5),
                "exceed_share": round(float(np.mean([r["exceeds"] for r in s])), 4)}
            for arm in sorted({r["arm"] for r in s}):
                a = [r for r in s if r["arm"] == arm]
                out["by_arm"].setdefault(arm, {})[f"cal{cal}_eps{eps}"] = {
                    "coverage": round(float(np.mean([r["coverage"] for r in a])), 4),
                    "risk": round(float(np.mean([r["risk"] for r in a])), 5),
                    "exceed_share": round(float(np.mean([r["exceeds"] for r in a])), 4)}
    fx = [r for r in res if "fixed" in r]
    for name in ("dis_only", "dis_or_conf<0.7"):
        out["fixed"][name] = {"coverage": round(float(np.mean([r["fixed"][name]["coverage"] for r in fx])), 4),
                              "risk": round(float(np.mean([r["fixed"][name]["risk"] for r in fx])), 5)}
    return out


def main():
    with ProcessPoolExecutor(2) as ex:
        got = list(ex.map(variant_vectors, POLICIES))
    vec = {p: a for p, a, _ in got}
    truth = {p: t for p, _, t in got}
    print("reference true accuracy:", {p: truth[p]["ref"] for p in POLICIES}, flush=True)
    draws = draws_for_all()
    edits = analysis1(vec, truth, draws)
    s1 = summarize1(edits)
    print("analysis 1 done", flush=True)
    a2 = analysis2(draws)
    print("analysis 2 done", flush=True)
    (RES / "v10_gate.json").write_text(json.dumps({"variant_truth": truth, "summary": s1, "v8": a2,
                                                   "edits": edits}, indent=1))
    a3 = analysis3()
    (RES / "v10_routing.json").write_text(json.dumps({"summary": summarize3(a3), "repeats": a3}))
    print("analysis 3 done", flush=True)


if __name__ == "__main__":
    main()
