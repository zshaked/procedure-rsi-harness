"""Backend of the v6 `reviewer.py` tool. Lives outside the sandbox; runs only read their own sandbox.

Compares the run's current procedure.py with the archive model's decisions on the sandbox's unlabeled
requests and prints where they disagree. The model's predictions are computed once per policy by
v6_build.py and stored outside the sandbox.
"""
from __future__ import annotations

import collections
import importlib.util
import json
import pickle
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from paths import run_root  # noqa: E402

MODELS = run_root("v6") / "_backend"
OUT = ["CONFIRMED", "NOT_HELD", "ESCALATE", "REQUEST_INFO", "REQUEST_AUTHORIZATION"]


def review(policy: str, sandbox: str, argv: list[str]) -> None:
    sb = Path(sandbox)
    top, pattern, min_conf = 40, None, 0.0
    i = 0
    while i < len(argv):
        if argv[i] == "--top" and i + 1 < len(argv):
            top = int(argv[i + 1]); i += 2
        elif argv[i] == "--pattern" and i + 1 < len(argv):
            pattern = argv[i + 1].replace(" ", ""); i += 2
        elif argv[i] == "--min-conf" and i + 1 < len(argv):
            min_conf = float(argv[i + 1]); i += 2
        else:
            i += 1
    with open(MODELS / f"{policy}.pkl", "rb") as f:
        M = pickle.load(f)
    if not (sb / "procedure.py").exists():
        print("reviewer: write procedure.py first")
        return
    sys.path.insert(0, str(sb))
    try:
        spec = importlib.util.spec_from_file_location("tools", sb / "tools.py"); tools = importlib.util.module_from_spec(spec); spec.loader.exec_module(tools)
        spec = importlib.util.spec_from_file_location("procedure_under_review", sb / "procedure.py"); proc = importlib.util.module_from_spec(spec); spec.loader.exec_module(proc)
    except Exception as e:  # noqa: BLE001
        print("reviewer: could not load procedure.py:", repr(e)[:200])
        return
    rows = [json.loads(l) for l in (sb / "unlabeled.jsonl").read_text().splitlines()]
    assert [r["case_id"] for r in rows] == M["case_ids"]
    dis, errors = [], 0
    for k, r in enumerate(rows):
        try:
            out = proc.respond(r["request"], tools)
            o = out.get("outcome") if isinstance(out, dict) else None
        except Exception:  # noqa: BLE001
            out, o = None, None
            errors += 1
        mine = o if o in OUT else "ERROR"
        proba = M["proba"][k]
        mi = max(range(len(OUT)), key=lambda j: proba[j])
        model, conf = OUT[mi], float(proba[mi])
        if mine == "CONFIRMED" and model == "CONFIRMED" and M["has_pending"][k]:
            mp, yp = M["ppend"][k] >= 0.5, bool(out.get("pending"))
            if mp != yp:
                pc = float(M["ppend"][k] if mp else 1 - M["ppend"][k])
                dis.append((min(conf, pc), r["case_id"], "CONFIRMED(pending reported)" if yp else "CONFIRMED(pending not reported)",
                            "CONFIRMED(pending reported)" if mp else "CONFIRMED(pending not reported)"))
        elif mine != model:
            dis.append((conf, r["case_id"], mine, model))
    dis.sort(reverse=True)
    pats = collections.Counter((a, b) for _, _, a, b in dis)
    hi = collections.Counter((a, b) for c, _, a, b in dis if c >= 0.9)
    log = HERE / "results" / "reviewer_logs_v6" / f"{sb.name}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as f:
        f.write(json.dumps({"t": time.time(), "n_disagree": len(dis), "n_conf90": sum(hi.values()), "errors": errors,
                            "patterns": {f"{a}->{b}": n for (a, b), n in pats.items()}, "args": argv}) + "\n")
    n = len(rows)
    print(f"Reviewer: a model trained on the {M['n_train']} archived replies compared its decision with your procedure's on {n} unlabeled requests.")
    print(f"Disagreements: {len(dis)} of {n} ({100*len(dis)/n:.1f}%); in {sum(hi.values())} of them the model's confidence is 0.9 or more.")
    print("The model copies what operators did, including some of their mistakes. When its confidence is low it is often the one that is wrong.")
    if errors:
        print(f"Your procedure raised an exception on {errors} requests.")
    print("\nBy pattern (yours -> model): count, of which confidence >= 0.9")
    for (a, b), c in pats.most_common():
        print(f"  {a} -> {b}: {c}, {hi[(a, b)]}")
    sel = [d for d in dis if d[0] >= min_conf and (pattern is None or f"{d[2]}->{d[3]}".replace(" ", "") == pattern)]
    print(f"\nMost confident disagreements ({min(top, len(sel))} of {len(sel)} shown): case_id | yours | model | model confidence")
    for c, cid, a, b in sel[:top]:
        print(f"  {cid} | {a} | {b} | {c:.2f}")
    print('\nOptions: --top N   --pattern "CONFIRMED->ESCALATE"   --min-conf 0.8')


def uncertain(policy: str, sandbox: str, argv: list[str]) -> None:
    """v7: list the unlabeled requests on which the archive model is least sure of the decision."""
    sb = Path(sandbox)
    top = 40
    if "--top" in argv and argv.index("--top") + 1 < len(argv):
        top = int(argv[argv.index("--top") + 1])
    with open(MODELS / f"{policy}.pkl", "rb") as f:
        M = pickle.load(f)
    rows = []
    for k, cid in enumerate(M["case_ids"]):
        pr = M["proba"][k]
        order = sorted(range(len(OUT)), key=lambda j: -pr[j])
        a, b = order[0], order[1]
        conf, label, alt = float(pr[a]), OUT[a], f"{OUT[b]} ({pr[b]:.2f})"
        if OUT[a] == "CONFIRMED" and M["has_pending"][k]:
            pp = float(M["ppend"][k])
            pc = max(pp, 1 - pp)
            if pc < conf:
                conf = pc
                label = "CONFIRMED, pending " + ("reported" if pp >= 0.5 else "not reported")
                alt = "CONFIRMED, pending " + ("not reported" if pp >= 0.5 else "reported") + f" ({1 - pc:.2f})"
        rows.append((conf, cid, label, alt))
    rows.sort()
    pairs = collections.Counter((lab, alt.split(" (")[0]) for _, _, lab, alt in rows[:150])
    log = HERE / "results" / "uncertain_logs_v7" / f"{sb.name}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as f:
        f.write(json.dumps({"t": time.time(), "args": argv}) + "\n")
    print(f"A model trained on the {M['n_train']} archived replies read the {len(rows)} unlabeled requests. These are the ones where it is")
    print("least sure what the desk would decide: situations with few or conflicting examples in the archive.")
    print("\nAmong the 150 least sure, by (most likely decision / runner-up): count")
    for (a, b), c in pairs.most_common(12):
        print(f"  {a} / {b}: {c}")
    print(f"\nLeast sure first ({min(top, len(rows))} shown): case_id | most likely decision | its probability | runner-up")
    for conf, cid, lab, alt in rows[:top]:
        print(f"  {cid} | {lab} | {conf:.2f} | {alt}")
    print("\nOptions: --top N")
