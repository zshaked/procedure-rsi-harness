"""How repeatable is the next action from an identical visible history? Archive only, counts only.

Pairs of archived runs (same task, same environment seed) whose replies and outputs are
identical for steps 1..k. For each pair, compare step k+1: same code text, and same set of API
calls. Pairs under the same system prompt give the noise floor of a next-action probe; pairs
under different guidance texts are a natural cue-swap at a fixed history.

    LAB_RUNS_DIR=... python3 lab/appworld_lab/next_action_floor.py
"""
import collections
import hashlib
import itertools
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doc_lookup_check as d  # noqa: E402

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
h = lambda s: hashlib.sha256((s or "").encode()).hexdigest()  # noqa: E731


def main():
    groups, seen = collections.defaultdict(list), set()
    for line in open(RUNS):
        r = json.loads(line) if line.strip() else None
        if not r or r.get("model") in (None, "dry-run") or r["trajectory"] in seen or not os.path.exists(r["trajectory"]):
            continue
        seen.add(r["trajectory"])
        steps = [json.loads(l) for l in open(r["trajectory"]) if l.strip()]
        calls = d.steps_calls(steps)
        key = ""
        for i in range(len(steps)):
            # history = everything before step i+1; depth 0 is the bare task prompt
            nxt = (h((steps[i]["code"] or "").strip()), frozenset((a, b, tuple(sorted(kw.items()))) for a, b, kw in calls[i]),
                   frozenset((a, b) for a, b, _ in calls[i]), bool(steps[i]["code"]))
            groups[(r["task"], r["seed"], r["model"], key, i)].append((r["harness"], nxt))
            key = h(key + h(steps[i]["reply"]) + h(steps[i]["output"]))
    tab = collections.defaultdict(lambda: [0, 0, 0, 0])
    for (task, seed, model, key, depth), v in groups.items():
        for (h1, a), (h2, b) in itertools.combinations(v, 2):
            if not (a[3] and b[3]):
                continue
            row = tab[("same system prompt" if h1 == h2 else "different guidance", "first action" if depth == 0 else "later action")]
            row[0] += 1
            row[1] += a[0] == b[0]
            row[2] += a[1] == b[1]
            row[3] += a[2] == b[2]
    print("pairs with an identical visible history; agreement of the next action")
    for k in sorted(tab):
        n, code, full, api = tab[k]
        print(f"  {k[0]:20s} {k[1]:13s} pairs {n:5d}  same code {code / n:.2f}  same calls and arguments {full / n:.2f}  same API set {api / n:.2f}")


if __name__ == "__main__":
    main()
