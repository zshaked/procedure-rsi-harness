"""Operator backend for v7 sandboxes.

Same operator as oracle_backend2 (v4/v6): it judges a proposed response against the desk's actual rules, gives a
one-sentence reason, and is wrong 5% of the time on a schedule keyed on (policy, replicate, question index).
The only difference: it can be asked about any case in an archive sandbox — the 25 original histories, the
1,575 archived replies (A-....) and the 2,000 unlabeled requests (U-....).
"""
from __future__ import annotations

import json
import pickle
import random
import re
import zlib
from pathlib import Path

from bench import grade
from env2 import RULE_REASONS2
from oracle_backend2 import FIELD_REASON, GENERIC_REJECTS, flips
from paths import run_root

HERE = Path(__file__).resolve().parent
CACHE = run_root("v6") / "_backend"


def build_gold(policy: str) -> dict:
    """case_id -> {"gold": ..., "rule": ...} for every case a v7 sandbox contains."""
    from bench2 import load2, strip
    from env2 import execute2, make_intents, make_world, policies2
    f = CACHE / f"gold_{policy}.pkl"
    if f.exists():
        with open(f, "rb") as fh:
            return pickle.load(fh)
    p = int(policy[1:])
    w = make_world(0)
    P = {x.name: x for x in policies2()}[policy]
    table = {}
    lab = make_intents(w, 4000, seed=11000 + p)
    pick = sorted(random.Random(6000 + p).sample(range(4000), 1575))        # same pick as v6_build.archive
    for k, i in enumerate(pick):
        g = execute2(lab[i], w, P)
        table[f"A-{k:04d}"] = {"gold": strip(g), "rule": g["_rule"]}
    for k, it in enumerate(make_intents(w, 2000, seed=9000 + p)):
        g = execute2(it, w, P)
        table[f"U-{k:04d}"] = {"gold": strip(g), "rule": g["_rule"]}
    for r in [r for r in load2(policy) if r["role"] == "learning"][:25]:
        table[r["case_id"]] = {"gold": r["hidden"]["gold"], "rule": r["hidden"]["rule"]}
    CACHE.mkdir(parents=True, exist_ok=True)
    with open(f, "wb") as fh:
        pickle.dump(table, fh)
    return table


def ask3(policy: str, sandbox: str, case_id: str, resp: dict, budget: int, log_dir: str = "oracle_logs_v7") -> dict:
    m = re.search(r"_r(\d+)$", sandbox)
    rep = int(m.group(1)) if m else 0
    log = HERE / "results" / log_dir / f"{sandbox}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    past = [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
    if len(past) >= budget:
        return {"error": f"budget exhausted ({budget} questions used)"}
    rows = build_gold(policy)
    if case_id not in rows:
        return {"error": "unknown case_id (ask about history or unlabeled case_ids only)"}
    if not isinstance(resp, dict) or "outcome" not in resp:
        return {"error": "response must be a JSON object with an 'outcome' (not counted)"}
    h = rows[case_id]
    ok, field = grade(resp, h["gold"])
    idx = len(past)
    v = (not ok) if flips(policy, rep, idx) else ok
    if v:
        reason = "Looks right."
    elif ok:
        reason = random.Random(zlib.crc32(f"{policy}|r{rep}|{idx}|reason".encode())).choice(GENERIC_REJECTS)
    elif field == "outcome":
        reason = RULE_REASONS2[h["rule"]]
    else:
        reason = FIELD_REASON.get(field, "The details are wrong.")
    out = {"case_id": case_id, "acceptable": v, "reason": reason}
    with log.open("a") as f:
        f.write(json.dumps({**out, "response": resp, "truth": ok, "rule": h["rule"]}) + "\n")
    out["questions_left"] = budget - idx - 1
    return out
