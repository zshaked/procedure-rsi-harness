"""v10 exploratory (not pre-registered): the pre-registered fixed sequence stops at its first threshold, which
answers too few calibration emails (~15%) to certify any budget. This variant skips a threshold, instead of
stopping, when its answered count is below the zero-error minimum ln(0.10)/ln(1 - eps). The skip depends only on
which emails a threshold answers, not on whether they are right. Writes results/v10_routing_skip.json."""
import json, math
import numpy as np
from pathlib import Path
import v10_analysis as A

rows = [json.loads(l) for l in (A.RES / "route_tail_cases.jsonl").read_text().splitlines()]
runs = {}
for r in rows:
    runs.setdefault(r["run"], []).append(r)
rng = np.random.default_rng(0)
res = []
for run in sorted(runs):
    R = sorted(runs[run], key=lambda x: x["k"])
    ok = np.array([x["ok"] for x in R]); dis = np.array([x["disagree"] for x in R]); conf = np.array([x["conf"] for x in R], float)
    masks = [A.answered_mask(dis, conf, t) for _, t in A.THRESH]
    for cal in (100, 300, 1000):
        for _ in range(200):
            perm = rng.permutation(len(R)); ci, ti = perm[:cal], perm[cal:]
            for eps in (0.005, 0.01, 0.02):
                need = math.log(0.10) / math.log(1 - eps)
                chosen = 0
                for j, m in enumerate(masks[1:], 1):
                    mc = m[ci]; n_ans = int(mc.sum()); k = int((mc & ~ok[ci]).sum())
                    if n_ans < need:
                        continue
                    if A.cp_upper(k, n_ans) <= eps:
                        chosen = j
                    else:
                        break
                mt = masks[chosen][ti]
                risk = float((mt & ~ok[ti]).sum() / mt.sum()) if mt.sum() else 0.0
                res.append({"run": run, "cal": cal, "eps": eps, "chosen": A.THRESH[chosen][0], "coverage": float(mt.mean()), "risk": risk, "exceeds": risk > eps})
out = {}
for cal in (100, 300, 1000):
    for eps in (0.005, 0.01, 0.02):
        s = [r for r in res if r["cal"] == cal and r["eps"] == eps]
        out[f"cal{cal}_eps{eps}"] = {"coverage": round(float(np.mean([r["coverage"] for r in s])), 4),
                                    "risk": round(float(np.mean([r["risk"] for r in s])), 5),
                                    "exceed_share": round(float(np.mean([r["exceeds"] for r in s])), 4)}
(A.RES / "v10_routing_skip.json").write_text(json.dumps({"summary": out}, indent=1))
for k, v in out.items(): print(k, v)
