"""Independent check of the paging code rule against AppWorld's request logs. Counts only.

1. Cross-tab of paging_check.py's code rule against "the log shows a request for page_index >= 1"
   (AppWorld pages start at 0), on the same exposed runs, and why the two disagree.
2. Whether any public record gives the number of items a list call returned: the request log
   does not, so this counts how often the step output is itself a printed JSON list.

    LAB_RUNS_DIR=... APPWORLD_ROOT=... python3 lab/appworld_lab/paging_requests_check.py
"""
import ast
import collections
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paging_check as pc  # noqa: E402

ROOT = Path(os.environ.get("APPWORLD_ROOT", Path.home() / "zshaked/appworld"))
RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")


def log_pages(r):
    """-> list of (page_index, page_limit or None) for logged requests that carry page_index."""
    base = ROOT / "experiments/outputs"
    cands = [base / f"lab_{r['tag']}_s{r['seed']}_{r['harness']}_{r.get('run_id')}", base / f"lab_{r['tag']}_s{r['seed']}_{r['harness']}"]
    for c in cands:
        f = c / "tasks" / r["task"] / "logs/api_calls.jsonl"
        if f.exists():
            out = []
            for line in open(f):
                if line.strip():
                    d = json.loads(line).get("data") or {}
                    if "page_index" in d or "page_limit" in d:
                        out.append((int(d.get("page_index", 0) or 0), d.get("page_limit")))
            return out
    return None


def code_shape(steps, pg):
    """-> (constant index >= 1 somewhere, a pageable call in a loop, single-call list prints with parsed length)."""
    const_later = looped = False
    lens = []
    for s in steps:
        try:
            tree = ast.parse(s.get("code") or "")
        except SyntaxError:
            continue
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and isinstance(n.func.value, ast.Attribute) and isinstance(n.func.value.value, ast.Name)
                 and n.func.value.value.id == "apis" and (n.func.value.attr, n.func.attr) in pg]
        loops = {id(c) for l in ast.walk(tree) if isinstance(l, (ast.For, ast.While, ast.ListComp, ast.GeneratorExp)) for c in ast.walk(l)}
        for n in calls:
            v = {k.arg: k.value for k in n.keywords}.get("page_index")
            const_later |= isinstance(v, ast.Constant) and isinstance(v.value, int) and v.value >= 1
            looped |= id(n) in loops
        all_calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                     and isinstance(n.func.value, ast.Attribute) and isinstance(n.func.value.value, ast.Name)
                     and n.func.value.value.id == "apis"]
        if len(calls) == 1 and len(all_calls) == 1 and id(calls[0]) not in loops:
            m = re.fullmatch(r"Output:\n```\n(.*)\n```", s.get("output") or "", re.S)
            body = (m.group(1) if m else s.get("output") or "").strip()
            lim = {k.arg: k.value for k in calls[0].keywords}.get("page_limit")
            lim = lim.value if isinstance(lim, ast.Constant) else 5 if lim is None else None
            try:
                val = json.loads(body)
                lens.append((len(val), lim) if isinstance(val, list) else None)
            except ValueError:
                lens.append(None)
    return const_later, looped, lens


def main():
    pg = pc.pageable()
    tab, why = collections.Counter(), collections.Counter()
    linked = n = 0
    single = parsed = full = short = runs_with_len = 0
    for line in open(RUNS):
        r = json.loads(line) if line.strip() else None
        if not (r and TAG.fullmatch(r.get("tag", "")) and r["completed"]):
            continue
        n += 1
        steps = [json.loads(l) for l in open(r["trajectory"]) if l.strip()]
        pages = log_pages(r)
        linked += pages is not None
        used, through, done = pc.run_paging(steps, pg)
        const_later, looped, lens = code_shape(steps, pg)
        single += len(lens)
        good = [x for x in lens if x and x[1]]
        parsed += len(good)
        full += sum(a >= b for a, b in good)
        short += sum(a < b for a, b in good)
        runs_with_len += bool(good)
        if not (done and used) or pages is None:
            continue
        later = any(i >= 1 for i, _ in pages)
        tab[(through, later)] += 1
        if through and not later:
            why["code yes, log no: a loop that sent only page 0" if looped else "code yes, log no: other"] += 1
        if later and not through:
            why["code no, log yes: literal page_index of 1 or more outside a loop" if const_later else
                "code no, log yes: other (index held in a variable outside a loop, or a helper)"] += 1
    print(f"runs {n}, linked to a request log {linked}")
    print(f"exposed runs: code yes/log yes {tab[(True, True)]}, code yes/log no {tab[(True, False)]}, "
          f"code no/log yes {tab[(False, True)]}, code no/log no {tab[(False, False)]}")
    for k, v in sorted(why.items()):
        print(f"  {k}: {v}")
    print(f"returned counts: request log fields are method, url, data only (no response).")
    print(f"  steps that are one bare pageable call: {single}; output parses as a JSON list with a known limit: {parsed} "
          f"(full page {full}, short page {short}); runs with at least one such step: {runs_with_len}/{n}")


if __name__ == "__main__":
    main()
