"""Two training-only checks on the variant pilot runs. Syntax trees only, nothing executed, counts only.
1. Instruction with an observable intermediate action: the base prompt says to look up an API's
   documentation before calling it. Per first use of an API: was its doc shown in an earlier step?
2. Reward shape: would a dense-plus-binary reward give a failed run a positive group advantage?"""
import ast, collections, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import completion_scope_check as c

SKIP_APPS = {"api_docs", "supervisor"}


def steps_calls(steps):
    """-> per step: list of (app, api, kwargs dict of constant strings)."""
    out = []
    for s in steps:
        calls = []
        if not (s.get("output") or "").startswith("No ```python block found"):
            try:
                tree = ast.parse(s.get("code") or "")
            except SyntaxError:
                tree = None
            if tree:
                for n in ast.walk(tree):
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Attribute) \
                            and isinstance(n.func.value.value, ast.Name) and n.func.value.value.id == "apis":
                        kw = {k.arg: k.value.value for k in n.keywords if isinstance(k.value, ast.Constant) and isinstance(k.value.value, str)}
                        calls.append((n.func.value.attr, n.func.attr, kw))
        out.append(calls)
    return out


def doc_compliance(steps):
    seen_doc, used, ok, listed = set(), set(), 0, set()
    first = []
    for calls in steps_calls(steps):
        docs_here = set()
        for app, api, kw in calls:
            if app == "api_docs" and api == "show_api_doc" and "app_name" in kw and "api_name" in kw:
                docs_here.add((kw["app_name"], kw["api_name"]))
            if app == "api_docs" and api == "show_api_descriptions" and "app_name" in kw:
                listed.add(kw["app_name"])
        for app, api, kw in calls:
            if app in SKIP_APPS or (app, api) in used:
                continue
            used.add((app, api))
            first.append(((app, api) in seen_doc, app in listed))
        seen_doc |= docs_here
    return first


def main():
    rows = [json.loads(l) for l in open(c.RUNS) if l.strip()]
    V = [r for r in rows if c.TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    per_run = []
    for r in V:
        f = doc_compliance([json.loads(l) for l in open(r["trajectory"]) if l.strip()])
        if f:
            g = ""
            p = os.path.join(r["harness_dir"], "guidance.md")
            if os.path.isfile(p):
                g = open(p).read().lower()
            per_run.append(dict(task=r["task"], variant=r["tag"][-4:], ok=bool(r["success"]), n=len(f),
                                full=sum(a for a, b in f), listed=sum((not a) and b for a, b in f),
                                restated=len(re.findall(r"api_doc|documentation", g))))
    N = sum(x["n"] for x in per_run); F = sum(x["full"] for x in per_run); Ls = sum(x["listed"] for x in per_run)
    print(f"first uses of an API: {N}; full doc shown in an earlier step: {F} ({F/N:.0%});"
          f" only the app's API list shown: {Ls} ({Ls/N:.0%}); neither: {N-F-Ls} ({(N-F-Ls)/N:.0%})")
    allc = sum(x["full"] == x["n"] for x in per_run)
    print(f"runs that looked up every API before first use: {allc} of {len(per_run)}")
    for name, sel in (("guidance restates it (2+ mentions)", lambda x: x["restated"] >= 2), ("guidance mentions it once or never", lambda x: x["restated"] <= 1)):
        g = [x for x in per_run if sel(x)]
        print(f"  {name}: variants {len({x['variant'] for x in g})}, runs {len(g)}, lookup rate {sum(x['full'] for x in g)/sum(x['n'] for x in g):.0%},"
              f" solved {sum(x['ok'] for x in g)/len(g):.0%}")
    # within-task: lookup rate of solved vs failed runs
    per = collections.defaultdict(lambda: {True: [], False: []})
    for x in per_run:
        per[x["task"]][x["ok"]].append(x["full"] / x["n"])
    d = [sum(v[True]) / len(v[True]) - sum(v[False]) / len(v[False]) for v in per.values() if v[True] and v[False]]
    print(f"within-task lookup rate, solved minus failed, over {len(d)} tasks with both: mean {sum(d)/len(d):+.3f};"
          f" positive {sum(x>0 for x in d)}, negative {sum(x<0 for x in d)}")
    # within-task: does restating change the action?
    per2 = collections.defaultdict(lambda: {True: [], False: []})
    for x in per_run:
        per2[x["task"]][x["restated"] >= 2].append(x["full"] / x["n"])
    d2 = [sum(v[True]) / len(v[True]) - sum(v[False]) / len(v[False]) for v in per2.values() if v[True] and v[False]]
    print(f"within-task lookup rate, restated minus not, over {len(d2)} tasks: mean {sum(d2)/len(d2):+.3f};"
          f" positive {sum(x>0 for x in d2)}, negative {sum(x<0 for x in d2)}")

    # 2. reward shape on real groups: task-level groups of completed runs (pseudo-groups, unequal sizes)
    G = collections.defaultdict(list)
    for r in V:
        G[r["task"]].append((r["pass_count"] / r["num_tests"], bool(r["success"])))
    fails = pos = groups = mixed = 0
    near = []
    for g in G.values():
        m = sum(s for f, s in g)
        if 0 < m < len(g):
            mixed += 1
            dense = [0.5 * f + 0.5 * s for f, s in g]
            mean = sum(dense) / len(dense)
            for (f, s), d_ in zip(g, dense):
                if not s:
                    fails += 1; pos += d_ > mean; near.append(f)
    fr = [r["pass_count"] / r["num_tests"] for r in V if not r["success"]]
    print(f"\nfailed runs: pass fraction median {sorted(fr)[len(fr)//2]:.2f}; share with pass fraction >= 0.5: {sum(x>=0.5 for x in fr)/len(fr):.0%}")
    print(f"task groups with both solved and failed runs: {mixed}; failed runs in them: {fails};"
          f" failed runs that would get a positive advantage under 0.5*fraction + 0.5*solved: {pos} ({pos/max(fails,1):.0%})")


if __name__ == "__main__":
    main()
