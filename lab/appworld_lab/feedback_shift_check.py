"""Does guidance change WHICH tasks give mixed outcomes, or WHICH actions win on the same task?
Archived starting-model runs only (variant pilot and plain reruns). Counts only.

Two parts:
A. Task shift. A task feeds a group-relative update only when its attempts disagree. For groups
   of two that chance is the share of discordant run pairs within the task. Compare each task's
   share of all discordance, guided against plain; null by shuffling the guided/plain labels of
   runs within each task.
B. Winner shift. Within a task, compare the set of app APIs called by solved runs: distance
   between a guided winner and a plain winner against distance between two guided winners.

    LAB_RUNS_DIR=... python3 lab/appworld_lab/feedback_shift_check.py
"""
import collections
import itertools
import json
import os
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import completion_scope_check as c  # noqa: E402

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")


def disc(xs):
    pairs = list(itertools.combinations(xs, 2))
    return sum(a != b for a, b in pairs) / len(pairs)


def tv(runs):
    """Total-variation distance between tasks' shares of discordance, guided vs plain."""
    g = {t: disc([s for k, s in v if k == "g"]) for t, v in runs.items()}
    p = {t: disc([s for k, s in v if k == "p"]) for t, v in runs.items()}
    sg, sp = sum(g.values()), sum(p.values())
    if not sg or not sp:
        return None
    return sum(abs(g[t] / sg - p[t] / sp) for t in runs) / 2


def signature(traj):
    calls = set()
    for line in open(traj):
        if line.strip():
            s = json.loads(line)
            if s.get("code"):
                for name, node in c.api_calls(s["code"]) or []:
                    app = node.func.value.attr
                    if app not in ("api_docs", "supervisor"):
                        calls.add(f"{app}.{name}")
    return frozenset(calls)


def jac(a, b):
    return 1 - len(a & b) / len(a | b) if a | b else 0.0


def main():
    rows = [json.loads(l) for l in open(RUNS) if l.strip()]
    rows = [r for r in rows if r["completed"] and r.get("model") == "z-ai/glm-5.3"]
    runs = collections.defaultdict(list)
    for r in rows:
        kind = "g" if TAG.fullmatch(r.get("tag", "")) else "p" if r.get("harness") == "plain" else None
        if kind and os.path.exists(r["trajectory"]):
            runs[r["task"]].append((kind, bool(r["success"]), r["trajectory"]))
    ok = {t: v for t, v in runs.items() if sum(k == "g" for k, *_ in v) >= 2 and sum(k == "p" for k, *_ in v) >= 2}
    print(f"A. tasks with at least two guided and two plain runs: {len(ok)} "
          f"(guided runs {sum(k == 'g' for v in ok.values() for k, *_ in v)}, plain {sum(k == 'p' for v in ok.values() for k, *_ in v)})")
    lab = {t: [(k, s) for k, s, _ in v] for t, v in ok.items()}
    obs = tv(lab)
    g_act = sum(disc([s for k, s in v if k == "g"]) > 0 for v in lab.values())
    p_act = sum(disc([s for k, s in v if k == "p"]) > 0 for v in lab.values())
    both = sum(disc([s for k, s in v if k == "g"]) > 0 and disc([s for k, s in v if k == "p"]) > 0 for v in lab.values())
    print(f"   tasks with any discordance: guided {g_act}, plain {p_act}, both {both}")
    rng, null = random.Random(0), []
    for _ in range(5000):
        sh = {}
        for t, v in lab.items():
            ks = [k for k, _ in v]
            rng.shuffle(ks)
            sh[t] = list(zip(ks, [s for _, s in v]))
        x = tv(sh)
        if x is not None:
            null.append(x)
    print(f"   distance between discordance shares: observed {obs:.3f}, shuffled-label mean {sum(null) / len(null):.3f}, "
          f"P(shuffled >= observed) {sum(x >= obs - 1e-12 for x in null) / len(null):.3f}")

    gg, gp, pp, tasks_gp = [], [], [], 0
    for t, v in runs.items():
        gw = [signature(tr) for k, s, tr in v if k == "g" and s]
        pw = [signature(tr) for k, s, tr in v if k == "p" and s]
        a = [jac(x, y) for x, y in itertools.combinations(gw, 2)]
        b = [jac(x, y) for x in gw for y in pw]
        d = [jac(x, y) for x, y in itertools.combinations(pw, 2)]
        if a and b:
            tasks_gp += 1
            gg.append(sum(a) / len(a))
            gp.append(sum(b) / len(b))
            if d:
                pp.append(sum(d) / len(d))
    n = len(gg)
    diff = [y - x for x, y in zip(gg, gp)]
    m = sum(diff) / n
    flips = sum(abs(sum(x * rng.choice((-1, 1)) for x in diff) / n) >= abs(m) - 1e-12 for _ in range(20000)) / 20000
    print(f"B. tasks with guided and plain winners and two guided winners: {n}")
    print(f"   mean distance between winners' API sets: guided-guided {sum(gg) / n:.3f}, guided-plain {sum(gp) / n:.3f}, "
          f"plain-plain {sum(pp) / len(pp):.3f} (on {len(pp)} tasks)")
    print(f"   guided-plain minus guided-guided: {m:+.3f}, sign-flip p {flips:.3f}; tasks where it is larger {sum(x > 0 for x in diff)}/{n}")


if __name__ == "__main__":
    main()
