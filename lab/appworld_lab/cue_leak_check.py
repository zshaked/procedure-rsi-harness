"""Does a guidance text leave traces in the visible history of a run made under it? Counts only.

If a history from a guided run is reused as a "shared public prefix" with the guidance removed
from the system prompt, the guidance may still be present in two ways:
A. Wording: the model's own replies repeat phrases from the guidance. Measured as the share of
   replies containing at least one 5-word run from the run's own guidance, against the same
   replies scored with a different variant's guidance (chance overlap from shared vocabulary).
B. Content: the guidance names specific app APIs. Measured as how many variants name any, and
   on how many runs a named API is later called.
Phrases found in the base system prompt or the task text are removed first.

    LAB_RUNS_DIR=... python3 lab/appworld_lab/cue_leak_check.py
"""
import collections
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baseline  # noqa: E402
import doc_lookup_check as d  # noqa: E402

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")
N = 5


def grams(text):
    w = re.findall(r"[a-z0-9_]+", text.lower())
    return {" ".join(w[i:i + N]) for i in range(len(w) - N + 1)}


def main():
    rows = [json.loads(l) for l in open(RUNS) if l.strip()]
    rows = [r for r in rows if TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    base = grams(baseline.get("aw-base-0").system)
    guide = {}
    for r in rows:
        if r["tag"] not in guide:
            guide[r["tag"]] = open(os.path.join(r["harness_dir"], "guidance.md")).read()
    g5 = {t: grams(x) - base for t, x in guide.items()}
    tags = sorted(guide)
    own_runs = other_runs = n_runs = 0
    own_rep = other_rep = n_rep = 0
    first_step = []
    api_named = {t: set(re.findall(r"\b([a-z_]+)\.([a-z_]+)\(", x)) | set(re.findall(r"apis\.([a-z_]+)\.([a-z_]+)", x))
                 for t, x in guide.items()}
    api_named = {t: {(a, b) for a, b in v if a not in ("api_docs", "supervisor", "apis")} for t, v in api_named.items()}
    runs_named = runs_called = 0
    for r in rows:
        steps = [json.loads(l) for l in open(r["trajectory"]) if l.strip()]
        task_g = grams(r.get("instruction") or "")
        own = g5[r["tag"]] - task_g
        other = g5[tags[(tags.index(r["tag"]) + 7) % len(tags)]] - task_g - g5[r["tag"]]
        hit_own = hit_other = False
        for i, s in enumerate(steps):
            rg = grams(s["reply"] or "")
            a, b = bool(rg & own), bool(rg & other)
            own_rep += a
            other_rep += b
            n_rep += 1
            if a and not hit_own:
                first_step.append(i + 1)
            hit_own |= a
            hit_other |= b
        n_runs += 1
        own_runs += hit_own
        other_runs += hit_other
        if api_named[r["tag"]]:
            runs_named += 1
            called = {(app, api) for step in d.steps_calls(steps) for app, api, _ in step}
            runs_called += bool(called & api_named[r["tag"]])
    sizes = sorted(len(v) for v in g5.values())
    print(f"variants {len(tags)}; distinct 5-word runs per guidance (after removing base prompt): median {sizes[len(sizes) // 2]}")
    print(f"A. runs whose replies repeat a 5-word run from their own guidance: {own_runs}/{n_runs}; "
          f"from another variant's guidance (chance): {other_runs}/{n_runs}")
    print(f"   replies: own {own_rep}/{n_rep}, other {other_rep}/{n_rep}")
    if first_step:
        fs = sorted(first_step)
        print(f"   first repeating reply: median step {fs[len(fs) // 2]}, at step 1 in {sum(x == 1 for x in fs)} runs, by step 3 in {sum(x <= 3 for x in fs)}")
    print(f"B. variants naming a specific app API: {sum(bool(v) for v in api_named.values())}/{len(tags)}; "
          f"runs under those: {runs_named}; runs that then call a named API: {runs_called}")


if __name__ == "__main__":
    main()
