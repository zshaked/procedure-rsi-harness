"""Independent check of the 'change plus answer' interaction at completion (variant pilot runs).
Completion and its answer argument are read from the syntax tree of the agent's code
(a real call, not a text mention). Nothing is executed. Prints counts only."""
import ast, collections, json, os, re

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")
READ = {"show", "search", "get", "list", "login", "complete", "directory", "file"}


def api_calls(code):
    """-> list of (method name, call node) for apis.<app>.<method>(...) calls; [] if code does not parse."""
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return None
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Attribute) \
                and isinstance(n.func.value.value, ast.Name) and n.func.value.value.id == "apis":
            out.append((n.func.attr, n))
    return out


def answer_state(node):
    """'none' (no answer argument, or the literal None), 'literal', or 'expression'."""
    args = [k.value for k in node.keywords if k.arg == "answer"] + list(node.args[:1])
    if not args:
        return "none"
    a = args[0]
    if isinstance(a, ast.Constant):
        return "none" if a.value is None else "literal"
    return "expression"


def run_features(steps):
    wrote = False
    for i, s in enumerate(steps):
        if (s.get("output") or "").startswith("No ```python block found"):
            continue
        calls = api_calls(s.get("code"))
        if calls is None:
            continue
        done = [n for m, n in calls if m == "complete_task"]
        wrote = wrote or any(m.split("_")[0] not in READ for m, n in calls)
        if done:
            return dict(wrote=wrote, answer=answer_state(done[0]), step=i + 1)
    return None


def fail_type(tests):
    bad = [t["requirement"].strip() for t in tests if not t["passed"]]
    a = any(b.startswith("assert answers match") for b in bad)
    s = any(not b.startswith("assert answers match") for b in bad)
    return "answer+state" if a and s else "answer only" if a else "state only" if s else "-"


def main():
    rows = [json.loads(l) for l in open(RUNS) if l.strip()]
    V = [r for r in rows if TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    F = []
    for r in V:
        f = run_features([json.loads(l) for l in open(r["trajectory"]) if l.strip()])
        if f:
            f.update(ok=bool(r["success"]), task=r["task"], ft=fail_type(r["tests"]), variant=r["tag"][-4:])
            F.append(f)
    print("completion calls found in the syntax tree:", len(F), "solved", sum(f["ok"] for f in F))
    cell = lambda f: ("change" if f["wrote"] else "no change") + " + " + ("answer" if f["answer"] != "none" else "no answer")
    print("\ncell: failed / solved; failed-test types among the failed")
    for c in sorted({cell(f) for f in F}):
        g = [f for f in F if cell(f) == c]
        print(f"  {c:24s} {sum(not f['ok'] for f in g):3d} / {sum(f['ok'] for f in g):3d}   "
              f"{dict(collections.Counter(f['ft'] for f in g if not f['ok']))}")
    flag = lambda f: (f["wrote"] and f["answer"] != "none") or (not f["wrote"] and f["answer"] == "none")
    fl = [f for f in F if flag(f)]
    print(f"\nflag (change+answer, or neither): {sum(not f['ok'] for f in fl)} failed, {sum(f['ok'] for f in fl)} solved;"
          f" tasks {len({f['task'] for f in fl})}; variants {len({f['variant'] for f in fl})}")
    # task-level view: is the cell a property of the task?
    per = collections.defaultdict(list)
    for f in F:
        per[f["task"]].append(f)
    kinds = collections.Counter()
    within = []
    for t, g in per.items():
        cells = {cell(f) for f in g}
        fset = {flag(f) for f in g}
        kinds["tasks always flagged" if fset == {True} else "tasks never flagged" if fset == {False} else "tasks with both"] += 1
        if fset == {True, False}:
            a = [f["ok"] for f in g if flag(f)]; b = [f["ok"] for f in g if not flag(f)]
            within.append((len(a), sum(a), len(b), sum(b)))
    print("task view:", dict(kinds))
    print("within tasks that have both flagged and unflagged completions (flagged n, solved; unflagged n, solved):")
    print("  totals:", tuple(sum(x[i] for x in within) for i in range(4)), "over", len(within), "tasks")
    alw = [g for g in per.values() if {flag(f) for f in g} == {True}]
    print(f"always-flagged tasks: {len(alw)} tasks, {sum(len(g) for g in alw)} completions, {sum(f['ok'] for g in alw for f in g)} solved;"
          f" timeouts/other runs on those tasks not counted here")
    ans = collections.Counter((f["answer"], f["ok"]) for f in F if f["wrote"] and f["answer"] != "none")
    print("answer argument in change+answer completions (kind, solved):", dict(ans))


if __name__ == "__main__":
    main()
