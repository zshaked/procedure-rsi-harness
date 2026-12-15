"""Build v7 sandboxes (see PREREG_v7.md): the v6 archive sandbox plus an operator.

Arms:
  AQ   1,600 archived replies, 2,000 unlabeled requests, 15 operator questions
  AQT  as AQ, plus uncertain.py: the unlabeled requests on which a model trained on the archive is least sure

Usage: python3 v7_build.py <policy> <arm> <rep>      -> $PILOT_RUNS/v7/<policy>_<arm>_r<rep>/   (see paths.py)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bench2 import README2, export  # noqa: E402
from env2 import make_world  # noqa: E402
from oracle_backend3 import build_gold  # noqa: E402
from paths import run_root  # noqa: E402
from v6_build import archive, gen, reviewer_model  # noqa: E402

ROOT = run_root("v7")
BUDGET = 15


def main() -> None:
    policy, arm, rep = sys.argv[1], sys.argv[2], int(sys.argv[3])
    assert arm in ("AQ", "AQT")
    out = ROOT / f"{policy}_{arm}_r{rep}"
    export(policy, out, 25, 0)
    w = make_world(0)
    p = int(policy[1:])
    hist = archive(policy, w)
    (out / "histories.jsonl").write_text("\n".join(json.dumps(r) for r in hist))
    unl = [{"case_id": f"U-{k:04d}", "request": req} for k, (_, req, _) in enumerate(gen(policy, w, 2000, 9000 + p, 99))]
    (out / "unlabeled.jsonl").write_text("\n".join(json.dumps(r) for r in unl))
    build_gold(policy)
    extra = (f"- `unlabeled.jsonl` — {len(unl)} further requests from the same period, with no reply. Use them as you see fit.\n"
             f"- `oracle.py` — an operator you may ask. `python3 oracle.py <case_id> '<response json>'` says whether that "
             f"response to that request (history or unlabeled) is acceptable, with a one-sentence reason. "
             f"**Budget: {BUDGET} questions, total.** It is occasionally wrong.\n")
    (out / "oracle.py").write_text(
        "import json, sys\n" f"sys.path.insert(0, {str(HERE)!r})\n" "from oracle_backend3 import ask3\n"
        f"print(json.dumps(ask3({policy!r}, {out.name!r}, sys.argv[1], json.loads(sys.argv[2]), {BUDGET})))\n")
    if arm == "AQT":
        reviewer_model(policy, w, hist, unl, out)      # reuses the v6 model file if it exists
        extra += ("- `uncertain.py` — `python3 uncertain.py` lists the unlabeled requests on which a model trained on the archived "
                  "replies in histories.jsonl is least sure what the desk would decide (its most likely decision, the probability it "
                  "gives it, and the runner-up). These are situations with few or conflicting examples in the archive. "
                  "There is no limit on how often you run it.\n")
        (out / "uncertain.py").write_text(
            "import sys\n" f"sys.path.insert(0, {str(HERE)!r})\n" "from reviewer_backend import uncertain\n"
            f"uncertain({policy!r}, {str(out)!r}, sys.argv[1:])\n")
    (out / "README.md").write_text(README2.format(n=len(hist), oracle=extra))
    print("built", out.name, sorted(x.name for x in out.iterdir() if x.name != "__pycache__"))


if __name__ == "__main__":
    main()
