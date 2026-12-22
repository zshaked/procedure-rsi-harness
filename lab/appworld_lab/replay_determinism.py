"""Is AppWorld's public state a deterministic function of the code run so far? Archive only.

Natural experiment, nothing is executed: when two archived runs of the same task and
environment seed sent exactly the same code for steps 1..k, did they see exactly the same
output at step k? If yes at every depth, a pre-decision state can be rebuilt by replaying a
prefix. Counts only; no code or output is printed.

    LAB_RUNS_DIR=... python3 lab/appworld_lab/replay_determinism.py
"""
import collections
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doc_lookup_check as d  # noqa: E402

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
h = lambda s: hashlib.sha256((s or "").encode()).hexdigest()  # noqa: E731
VOLATILE = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")           # access tokens


def main():
    groups = collections.defaultdict(list)   # (task, seed, code prefix hash, depth) -> [(output hash, masked hash, kinds)]
    seen = set()
    for line in open(RUNS):
        r = json.loads(line) if line.strip() else None
        if not r or r.get("model") in (None, "dry-run") or r["trajectory"] in seen or not os.path.exists(r["trajectory"]):
            continue
        seen.add(r["trajectory"])
        steps = [json.loads(l) for l in open(r["trajectory"]) if l.strip()]
        calls = d.steps_calls(steps)
        key, kinds = "", set()
        for i, s in enumerate(steps):
            if not s.get("code"):
                break                        # a format miss runs nothing; stop at the first one
            key = h(key + h(s["code"]))
            for app, api, _ in calls[i]:
                kinds.add("login" if api == "login" else "docs" if app == "api_docs" else
                          "supervisor" if app == "supervisor" else "app")
            groups[(r["task"], r["seed"], key, i + 1)].append((h(s["output"]), h(VOLATILE.sub("<token>", s["output"] or "")),
                                                               frozenset(kinds)))
    print(f"runs read {len(seen)}")
    by_depth = collections.defaultdict(lambda: [0, 0, 0])
    by_kind = collections.defaultdict(lambda: [0, 0, 0])
    for (task, seed, key, depth), v in groups.items():
        if len(v) < 2:
            continue
        same, masked = len({x[0] for x in v}) == 1, len({x[1] for x in v}) == 1
        kind = "with login" if "login" in v[0][2] else "with app call, no login" if "app" in v[0][2] else "docs and supervisor only"
        for table, k in ((by_depth, min(depth, 6)), (by_kind, kind)):
            table[k][0] += 1
            table[k][1] += same
            table[k][2] += masked
    tot = [sum(v[i] for v in by_depth.values()) for i in range(3)]
    print(f"identical-prefix groups (2+ runs): {tot[0]}; identical output {tot[1]}; identical after masking access tokens {tot[2]}")
    for k in sorted(by_depth):
        n, a, b = by_depth[k]
        print(f"  depth {k}{'+' if k == 6 else ' '}: groups {n}, identical {a}, identical after masking {b}")
    for k, (n, a, b) in sorted(by_kind.items()):
        print(f"  prefix {k}: groups {n}, identical {a}, identical after masking {b}")
    print(f"deepest shared prefix: {max(dep for (_, _, _, dep), v in groups.items() if len(v) > 1)} steps")


if __name__ == "__main__":
    main()
