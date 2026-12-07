"""Where each approach fails: misses on 2,000 fresh emails, grouped by rule family, for every run of v3-v8.

Policies Q2 and Q3 are the ones every experiment used, so the comparison table is restricted to them.
  python3 failure_map.py   -> results/failure_map.json
"""
import collections, json, pickle
from pathlib import Path
HERE = Path(__file__).resolve().parent
FAM = {"Who may ask (authorization)": ["no_entitlement", "not_entitled", "expired_entitlement", "level", "domain", "opt_out"],
       "Missing or unclear details": ["account_missing", "account_unresolved", "instrument_missing", "instrument_unresolved", "asof_missing", "asof_future", "asof_non_bday"],
       "Escalation triggers": ["legal_hold", "qty_mismatch", "large_position"],
       "The figure itself (confirm / pending / not held)": ["confirm", "confirm_with_pending", "not_held"]}
R2F = {r: f for f, rs in FAM.items() for r in rs}
NAMES = {("v3", "history"): "Opus, 25 cases", ("v3", "policy_first"): "Opus, 25 cases + 15 Qs (policy-first)",
         ("v3", "spec_once"): "Opus, 25 cases + 15 Qs (spec once)", ("v3", "verifier_first"): "Opus, 25 cases + 15 Qs (verifier first)",
         ("v4", "random"): "Sonnet, 25 cases + 15 random Qs", ("v4", "default"): "Sonnet, 25 cases + 15 Qs",
         ("v4", "default_robust"): "Sonnet, 25 cases + 15 Qs (robust)", ("v4", "disciplined"): "Sonnet, 25 cases + 15 planned Qs",
         ("v6", "H25"): "Haiku, 25 cases", ("v6", "C"): "Haiku, 25 cases + 15 Qs", ("v6", "A"): "Haiku, 1,600 archive",
         ("v6", "B"): "Haiku, 1,600 archive + reviewer", ("v7", "AQ"): "Haiku, 1,600 archive + 15 Qs", ("v7", "AQT"): "Haiku, 1,600 archive + 15 Qs + list",
         ("v8", "H125"): "Haiku, 125 cases (one shot)", ("v8", "L"): "Haiku, 25 cases + loop on 100 labeled"}
mail = {}
for p in ("Q2", "Q3"):
    d = pickle.load(open(f"/tmp/committee_cache/{p}.pkl", "rb"))
    mail[p] = collections.Counter(d["sets"]["fresh"]["rule"])
share = {f: sum(mail[p][r] for p in mail for r in rs) / 4000 for f, rs in FAM.items()}
runs = []
for exp, fn in (("v3", "v3_runs.json"), ("v4", "v4_runs.json"), ("v6", "v6_runs.json"), ("v7", "v7_runs.json"), ("v8", "v8_runs.json")):
    f = HERE / "results" / fn
    if not f.exists():
        continue
    for r in json.loads(f.read_text()):
        if r.get("arm") in ("smoke",) or r.get("policy") not in ("Q2", "Q3") or r.get("valid") is False:
            continue
        m = r.get("misses_by_rule") or {}
        runs.append({"exp": exp, "arm": r["arm"], "policy": r["policy"], "fresh": r["fresh"], "misses": m})
out = {"mail_share_by_family": share, "approaches": []}
g = collections.defaultdict(list)
for r in runs:
    g[(r["exp"], r["arm"])].append(r)
for key, rs in g.items():
    if key not in NAMES:
        continue
    fam = collections.Counter()
    for r in rs:
        for rule, n in r["misses"].items():
            fam[R2F.get(rule, "other")] += n
    k = len(rs)
    row = {"approach": NAMES[key], "runs": k, "fresh": sum(r["fresh"] for r in rs) / k,
           **{f: fam[f] / k / 2000 * 1000 for f in FAM}}   # errors per 1,000 emails
    out["approaches"].append(row)
order = list(NAMES.values())
out["approaches"].sort(key=lambda r: order.index(r["approach"]))
(HERE / "results" / "failure_map.json").write_text(json.dumps(out, indent=1))
print("share of mail:", {f[:22]: round(v, 3) for f, v in share.items()})
print(f"{'approach':46s} runs  acc   " + "  ".join(f[:12] for f in FAM))
for r in out["approaches"]:
    print(f"{r['approach']:46s} {r['runs']:3d} {r['fresh']:.3f}  " + "  ".join(f"{r[f]:12.1f}" for f in FAM))
