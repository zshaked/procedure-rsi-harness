"""Re-run every saved pilot procedure on several email sets and cache the answers.

Usage: python3 committee_cache.py <policy> [<cache_dir>]     (one policy per process)

Sets per policy:
  fresh  the 2,000 graded emails (identical to bench2.evaluate)
  pool   the 175 unlabeled learning emails each run had in its sandbox
  val    the 100 search_validation emails (never shown to any run); gold and operator labels
  unl    2,000 further emails, new seed, used only as unlabeled mail
  lab    4,000 further emails with gold, new seed, used as "operator-verified cases" for a trained reviewer
"""
from __future__ import annotations

import importlib.util
import json
import pickle
import random
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bench import OUTCOMES, grade  # noqa: E402
from bench2 import export, load2, mentions, strip  # noqa: E402
from env2 import execute2, make_intents, make_world, policies2, render_email  # noqa: E402

NEED = {"CONFIRMED": ["account_id", "instrument_id", "as_of", "as_of_assumed", "settled", "pending", "pending_date"],
        "NOT_HELD": ["account_id", "instrument_id", "as_of", "as_of_assumed"], "ESCALATE": ["account_id", "instrument_id"]}
SLIM = ["outcome", "account_id", "instrument_id", "as_of", "as_of_assumed", "settled", "pending", "pending_date"]


def load_mod(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def canon(r) -> tuple:
    """The part of a response that grading looks at, as a hashable key."""
    if not isinstance(r, dict) or r.get("outcome") not in OUTCOMES:
        return ("MALFORMED",)
    key = [r["outcome"]]
    for f in NEED.get(r["outcome"], []):
        v = r.get(f)
        if f == "as_of_assumed":
            v = bool(v)
        if f in ("pending", "pending_date"):
            v = v or None
        key.append(v)
    return tuple(key)


def gen(policy: str, w, n: int, seed: int, rng_seed: int) -> list:
    P = {p.name: p for p in policies2()}[policy]
    rng = random.Random(rng_seed)
    out = []
    for it in make_intents(w, n, seed=seed):
        g = execute2(it, w, P)
        out.append(({**render_email(it, w, rng), "mentions": mentions(it)}, strip(g), g["_rule"], it.stated_qty))
    return out


def main() -> None:
    policy = sys.argv[1]
    cache_dir = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/committee_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = int(policy[1:])
    w = make_world(0)
    ref = Path(tempfile.mkdtemp(prefix="committee_ref_")) / policy
    export(policy, ref, 25, 0)
    sys.path.insert(0, str(ref))
    tools = load_mod(ref / "tools.py", "tools_ref")

    rows = load2(policy)
    learn = [r for r in rows if r["role"] == "learning"]
    val = [r for r in rows if r["role"] == "search_validation"]
    sets = {
        "fresh": gen(policy, w, 2000, 7000 + p, 77),
        "unl": gen(policy, w, 2000, 9000 + p, 99),
        "lab": gen(policy, w, 4000, 11000 + p, 111),
    }
    data = {"policy": policy, "sets": {}, "runs": {}}
    for k, s in sets.items():
        data["sets"][k] = {"req": [x[0] for x in s], "gold": [x[1] for x in s], "rule": [x[2] for x in s], "stated": [x[3] for x in s]}
    data["sets"]["pool"] = {"req": [r["request"] for r in learn[25:]], "gold": [r["hidden"]["gold"] for r in learn[25:]],
                            "rule": [r["hidden"]["rule"] for r in learn[25:]], "ids": [r["case_id"] for r in learn[25:]]}
    data["sets"]["val"] = {"req": [r["request"] for r in val], "gold": [r["hidden"]["gold"] for r in val],
                           "op": [r["hidden"]["operator_reply"] for r in val], "rule": [r["hidden"]["rule"] for r in val]}

    recorded = {r["run"]: r for f in ("v3_runs.json", "v4_runs.json") for r in json.loads((HERE / "results" / f).read_text())}
    t0 = time.time()
    for exp, d in (("v3", "arms_v3"), ("v4", "arms_v4")):
        for sb in sorted((HERE / "results" / d).iterdir()):
            name = sb.name
            if not name.startswith(policy + "_") or name not in recorded or not (sb / "procedure.py").exists():
                continue
            proc = load_mod(sb / "procedure.py", "proc_" + name)
            rec = {"exp": exp, "arm": recorded[name]["arm"], "rep": recorded[name]["rep"], "recorded_fresh": recorded[name]["fresh"], "sets": {}}
            which = ["fresh", "pool", "val", "unl"] + (["lab"] if exp == "v4" and rec["arm"] == "default" else [])
            for k in which:
                S = data["sets"][k]
                resp = []
                for req in S["req"]:
                    try:
                        resp.append(proc.respond(req, tools))
                    except Exception:
                        resp.append(None)
                e = {"key": [canon(r) for r in resp], "ok": [grade(r, g)[0] for r, g in zip(resp, S["gold"])]}
                if k == "val":
                    e["ok_op"] = [grade(r, g)[0] for r, g in zip(resp, S["op"])]
                if k in ("fresh", "lab"):
                    e["slim"] = [({f: r.get(f) for f in SLIM} if isinstance(r, dict) else None) for r in resp]
                rec["sets"][k] = e
            data["runs"][name] = rec
            print(f"{name:28s} fresh {sum(rec['sets']['fresh']['ok'])/2000:.4f} (recorded {rec['recorded_fresh']})  {time.time()-t0:5.0f}s", flush=True)
    with open(cache_dir / f"{policy}.pkl", "wb") as f:
        pickle.dump(data, f)
    print("saved", cache_dir / f"{policy}.pkl")


if __name__ == "__main__":
    main()
