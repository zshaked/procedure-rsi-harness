"""Is fetching every page of a list tied to solving, within task? Archive only, counts only.

KNOWN FAULT (kept so the earlier board row can be reproduced): this rule treats a literal
page_index of 1 as the first page, but AppWorld pages start at 0, and it counts a loop that
sent only page 0 as paging through. It disagrees with the request log on 46 of 147 runs.
Use paging_requests_check.py, which reads the logged requests, for any conclusion.

A run is "exposed" if it finished with a completion call and called at least one app API that
accepts page_index (from AppWorld's public API docs). Among exposed runs it "pages through" if
some pageable call sits inside a for/while loop or page_index is passed a non-constant or a
value above the first page. Compared within task; null by sign-flip over tasks.

    LAB_RUNS_DIR=... APPWORLD_ROOT=... python3 lab/appworld_lab/paging_check.py
"""
import ast
import collections
import glob
import json
import os
import random
import re
from pathlib import Path

AW = Path(os.environ.get("APPWORLD_ROOT", Path.home() / "zshaked/appworld")) / "data"
RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")


def pageable():
    out = set()
    for f in glob.glob(str(AW / "api_docs/standard/*.json")):
        app = Path(f).stem
        for api, doc in json.loads(Path(f).read_text()).items():
            if any(p.get("name") == "page_index" for p in doc.get("parameters", [])):
                out.add((app, api))
    return out


def run_paging(steps, pg):
    """-> (called a pageable API, paged through, finished with a completion call)."""
    used = through = done = False
    for s in steps:
        try:
            tree = ast.parse(s.get("code") or "")
        except SyntaxError:
            continue
        loops = [n for n in ast.walk(tree) if isinstance(n, (ast.For, ast.While, ast.ListComp, ast.GeneratorExp))]
        in_loop = {id(c) for l in loops for c in ast.walk(l)}
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Attribute) \
                    and isinstance(n.func.value.value, ast.Name) and n.func.value.value.id == "apis":
                app, api = n.func.value.attr, n.func.attr
                done |= api == "complete_task"
                if (app, api) in pg:
                    used = True
                    kw = {k.arg: k.value for k in n.keywords}
                    v = kw.get("page_index")
                    later = v is not None and not (isinstance(v, ast.Constant) and v.value in (0, 1))
                    through |= later or (id(n) in in_loop and v is not None)
    return used, through, done


def main():
    pg = pageable()
    print(f"pageable app APIs in the public docs: {len(pg)}")
    by = collections.defaultdict(list)
    tot = collections.Counter()
    for line in open(RUNS):
        r = json.loads(line) if line.strip() else None
        if r and TAG.fullmatch(r.get("tag", "")) and r["completed"]:
            used, through, done = run_paging([json.loads(l) for l in open(r["trajectory"]) if l.strip()], pg)
            tot["runs"] += 1
            tot["finished"] += done
            if done and used:
                by[r["task"]].append((through, bool(r["success"]), r["pass_count"] / r["num_tests"] if r["num_tests"] else 0.0))
    ex = [x for v in by.values() for x in v]
    a, b = [x for x in ex if x[0]], [x for x in ex if not x[0]]
    print(f"runs {tot['runs']}, finished with a completion call {tot['finished']}, exposed {len(ex)} on {len(by)} tasks")
    print(f"paged through: {len(a)} runs, solved {sum(x[1] for x in a)}; first page only: {len(b)} runs, solved {sum(x[1] for x in b)}")
    kinds = collections.Counter("all page" if all(x[0] for x in v) else "none page" if not any(x[0] for x in v) else "mixed" for v in by.values())
    print(f"tasks by behaviour: {dict(kinds)}")
    for name, col in (("full solve", 1), ("share of tests passed", 2)):
        d = []
        for v in by.values():
            y, z = [x[col] for x in v if x[0]], [x[col] for x in v if not x[0]]
            if y and z:
                d.append(sum(y) / len(y) - sum(z) / len(z))
        m, rng = sum(d) / len(d), random.Random(0)
        p = sum(abs(sum(x * rng.choice((-1, 1)) for x in d) / len(d)) >= abs(m) - 1e-12 for _ in range(20000)) / 20000
        print(f"within-task difference in {name}, paged minus first-page-only: {m:+.3f} on {len(d)} mixed tasks "
              f"(sign-flip p {p:.3f}; higher on {sum(x > 0 for x in d)}, lower on {sum(x < 0 for x in d)})")


if __name__ == "__main__":
    main()
