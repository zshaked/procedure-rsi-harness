"""Build v6 sandboxes (see PREREG_v6.md).

Arms:
  H25  25 histories, no operator, 175 unlabeled requests                      (floor)
  C    25 histories, 15 operator questions, 175 unlabeled requests            (the v4 "default" protocol)
  A    1,600 archived replies, no operator, 2,000 unlabeled requests
  B    as A, plus reviewer.py: where a model trained on the archive disagrees with the current procedure

Usage: python3 v6_build.py <policy> <arm> <rep>      -> $PILOT_RUNS/v6/<policy>_<arm>_r<rep>/   (see paths.py)
"""
from __future__ import annotations

import importlib.util
import json
import pickle
import random
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bench2 import README2, export, load2, mentions, perturb, render_reply, strip  # noqa: E402
from env2 import execute2, make_intents, make_world, policies2, render_email  # noqa: E402
from paths import run_root  # noqa: E402

ROOT = run_root("v6")
BACKEND = ROOT / "_backend"
N_ARCHIVE = 1600
FIELDS = ("account_id", "instrument_id", "as_of", "as_of_assumed", "settled", "pending", "pending_date")


def gen(policy: str, w, n: int, seed: int, rng_seed: int):
    P = {p.name: p for p in policies2()}[policy]
    rng = random.Random(rng_seed)
    out = []
    for it in make_intents(w, n, seed=seed):
        g = execute2(it, w, P)
        out.append((it, {**render_email(it, w, rng), "mentions": mentions(it)}, strip(g)))
    return out


def archive(policy: str, w) -> list[dict]:
    """The sandbox's 25 histories plus 1,575 archived replies, oldest first. Archived replies are a random
    1,575 of the 4,000 'lab' emails used in the offline analysis, with the same operator mistakes."""
    p = int(policy[1:])
    lab = gen(policy, w, 4000, 11000 + p, 111)
    rng = random.Random(4242 + p)
    replies = [perturb(strip(g), it, w, rng)[0] if rng.random() < 0.2 / 3 else g for it, _, g in lab]
    pick = sorted(random.Random(6000 + p).sample(range(4000), N_ARCHIVE - 25))
    rtxt = random.Random(8080 + p)
    rows = [{"case_id": f"A-{k:04d}", "request": lab[i][1], "reply_text": render_reply(replies[i], w, rtxt),
             "reply_outcome": replies[i]["outcome"], "reply_fields": {f: replies[i].get(f) for f in FIELDS}} for k, i in enumerate(pick)]
    base = [r for r in load2(policy) if r["role"] == "learning"][:25]
    rows += [{"case_id": r["case_id"], "request": r["request"], "reply_text": r["reply_text"],
              "reply_outcome": r["hidden"]["operator_reply"]["outcome"],
              "reply_fields": {f: r["hidden"]["operator_reply"].get(f) for f in FIELDS}} for r in base]
    rows.sort(key=lambda r: r["request"]["sent"])
    return rows


def reviewer_model(policy: str, w, hist: list[dict], unl: list[dict], sandbox: Path) -> None:
    """Train the archive model on the sandbox's histories and store its decisions on the unlabeled requests."""
    BACKEND.mkdir(parents=True, exist_ok=True)
    if (BACKEND / f"{policy}.pkl").exists():
        return
    from reviewer_experiment import real_feats
    from worldmodel_tests import PEND_IDX, Archive
    sys.path.insert(0, str(sandbox))
    spec = importlib.util.spec_from_file_location("tools_build", sandbox / "tools.py"); tools = importlib.util.module_from_spec(spec); spec.loader.exec_module(tools)
    X = np.array([real_feats(r["request"], tools)[0] for r in hist])
    replies = [{"outcome": r["reply_outcome"], "pending": r["reply_fields"].get("pending")} for r in hist]
    XU = np.array([real_feats(r["request"], tools)[0] for r in unl])
    proba, pp = Archive(X, replies, 0).predict(XU)
    with open(BACKEND / f"{policy}.pkl", "wb") as f:
        pickle.dump({"case_ids": [r["case_id"] for r in unl], "proba": proba.tolist(), "ppend": pp.tolist(),
                     "has_pending": (XU[:, PEND_IDX] > 0).tolist(), "n_train": len(hist)}, f)


def main() -> None:
    policy, arm, rep = sys.argv[1], sys.argv[2], int(sys.argv[3])
    out = ROOT / f"{policy}_{arm}_r{rep}"
    export(policy, out, 25, 15 if arm == "C" else 0)
    if arm == "C":      # same oracle as v4, logged separately
        (out / "oracle.py").write_text(
            "import json, sys\n" f"sys.path.insert(0, {str(HERE)!r})\n" "from oracle_backend2 import ask\n"
            f"print(json.dumps(ask({policy!r}, {out.name!r}, 25, sys.argv[1], json.loads(sys.argv[2]), 15, log_dir='oracle_logs_v6')))\n")
    if arm in ("A", "B"):
        w = make_world(0)
        p = int(policy[1:])
        hist = archive(policy, w)
        (out / "histories.jsonl").write_text("\n".join(json.dumps(r) for r in hist))
        unl = [{"case_id": f"U-{k:04d}", "request": req} for k, (_, req, _) in enumerate(gen(policy, w, 2000, 9000 + p, 99))]
        (out / "unlabeled.jsonl").write_text("\n".join(json.dumps(r) for r in unl))
        extra = f"- `unlabeled.jsonl` — {len(unl)} further requests from the same period, with no reply. Use them as you see fit.\n"
        if arm == "B":
            reviewer_model(policy, w, hist, unl, out)
            extra += ("- `reviewer.py` — `python3 reviewer.py` runs your current procedure.py on the unlabeled requests and lists where its "
                      "decision differs from that of a model trained on the archived replies in histories.jsonl (your decision, the model's, "
                      "and the model's confidence). The model copies what operators did, including some of their mistakes, and is often wrong "
                      "when its confidence is low. There is no limit on how often you run it.\n")
            (out / "reviewer.py").write_text(
                "import sys\n" f"sys.path.insert(0, {str(HERE)!r})\n" "from reviewer_backend import review\n"
                f"review({policy!r}, {str(out)!r}, sys.argv[1:])\n")
        (out / "README.md").write_text(README2.format(n=len(hist), oracle=extra))
    print("built", out, sorted(x.name for x in out.iterdir()))


if __name__ == "__main__":
    main()
