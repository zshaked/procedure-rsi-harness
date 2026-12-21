"""Public-event counts from saved AppWorld trajectories (variant pilot runs).
Events are defined on what the agent could see (its code and the tool output);
the graded outcome is joined afterwards and never used to define an event.
Prints aggregates only: no task text, replies, code or outputs."""
import ast, collections, json, os, re

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")


def calls_complete(code):
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return "complete_task" in (code or "")
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "complete_task"
               for n in ast.walk(tree))


def exc_class(output):
    """Last exception name in a traceback; API errors are reported by status class."""
    m = re.search(r"status code is (\d)\d\d", output)
    if m:
        return f"api_{m.group(1)}xx"
    names = re.findall(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception))\b", output, flags=re.M)
    return names[-1].split(".")[-1] if names else "other"


def events(steps):
    e = collections.Counter()
    kinds = collections.Counter()
    prev = None
    done_at = None
    for i, s in enumerate(steps):
        out, code = s.get("output") or "", (s.get("code") or "").strip()
        if out.startswith("Execution failed"):
            e["exec_fail"] += 1
            kinds[exc_class(out)] += 1
        elif out.startswith("No ```python block found"):
            e["no_code"] += 1
        if code and code == prev:
            e["repeat_call"] += 1
        prev = code or prev
        if done_at is None and calls_complete(code):
            done_at = i
            e["fail_before_done"] = e["exec_fail"] - (1 if out.startswith("Execution failed") else 0)
            e["nocode_before_done"] = e["no_code"]
    return e, kinds, done_at


def main():
    rows = [json.loads(l) for l in open(RUNS) if l.strip()]
    V = [r for r in rows if TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    cat = collections.Counter(); ok = collections.Counter(); kinds = collections.Counter()
    flags = collections.defaultdict(lambda: [0, 0]); per_task = collections.defaultdict(list)
    steps_by = collections.defaultdict(list)
    for r in V:
        steps = [json.loads(l) for l in open(r["trajectory"]) if l.strip()]
        e, k, done_at = events(steps)
        kinds.update(k)
        if done_at is None:
            c = "no_completion_call"
        elif e["fail_before_done"] == 0 and e["nocode_before_done"] == 0:
            c = "silent_completion"
        elif e["fail_before_done"] == 0:
            c = "completion_after_format_miss_only"
        else:
            c = "completion_after_visible_error"
        cat[c] += 1; ok[c] += r["success"]; steps_by[c].append(len(steps)); per_task[r["task"]].append(c)
        for name, hit in (("any_exec_fail", e["exec_fail"] > 0), ("any_api_error", any(x.startswith("api_") for x in k)),
                          ("any_repeat_call", e["repeat_call"] > 0), ("any_no_code", e["no_code"] > 0)):
            flags[name][0] += hit; flags[name][1] += hit and r["success"]
    n = len(V)
    print(f"runs {n}, solved {sum(r['success'] for r in V)}")
    print("\nmutually exclusive public category: runs, share, solved, solve rate, median steps")
    for c, v in cat.most_common():
        s = sorted(steps_by[c])
        print(f"  {c:36s} {v:4d} {v/n:5.0%} {ok[c]:4d} {ok[c]/v:5.0%} {s[len(s)//2]:3d}")
    print("\noverlapping flags: runs with flag, share, solve rate with flag, solve rate without")
    tot = sum(r["success"] for r in V)
    for name, (h, s) in flags.items():
        print(f"  {name:18s} {h:4d} {h/n:5.0%} {s/max(h,1):5.0%} {(tot-s)/max(n-h,1):5.0%}")
    print("\nexception classes over all failed steps:", dict(kinds.most_common(8)))
    sil = [sum(c == "silent_completion" for c in v) / len(v) for v in per_task.values()]
    print(f"\ntasks {len(per_task)}: silent-completion share per task: 0% on {sum(x==0 for x in sil)}, "
          f"100% on {sum(x==1 for x in sil)}, mixed on {sum(0<x<1 for x in sil)}")
    sf = [(sum(c == 'silent_completion' for c in v)) for v in per_task.values()]
    print("silent completions that failed the hidden check:", cat["silent_completion"] - ok["silent_completion"],
          f"of {n} runs = {(cat['silent_completion']-ok['silent_completion'])/n:.0%} (the headroom for a silent-defect guard)")


if __name__ == "__main__":
    main()
