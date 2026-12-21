"""What was publicly visible when a run called complete_task (variant pilot runs).
Public features come only from the agent's own code up to the completion call.
The graded outcome and the failed-test type are joined afterwards.
Code is parsed as text, never executed. Prints counts only."""
import collections, json, os, re

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")
CALL = re.compile(r"apis\.([a-z_]+)\.([a-z_]+)\(")
READ = {"show", "search", "get", "list", "login", "complete", "directory", "file"}


def features(steps):
    """-> dict of public features at the first completion call, or None if never called."""
    calls = []  # (step index, is_write)
    paged = False
    done = None
    answer = None
    for i, s in enumerate(steps):
        code = s.get("code") or ""
        if not (s.get("output") or "").startswith("No ```python block found"):
            for app, m in CALL.findall(code):
                if m == "complete_task":
                    continue
                calls.append((i, m.split("_")[0] not in READ))
            paged = paged or "page_index" in code
        m = re.search(r"complete_task\((.*?)\)", code, re.S)
        if m:
            done = i
            a = m.group(1)
            answer = bool(re.search(r"answer\s*=\s*(?!None)", a))
            break
    if done is None:
        return None
    writes = [i for i, w in calls if w]
    last_w = writes[-1] if writes else None
    # a read in a later step than the last write, before completion; same-step reads after a write are not counted
    readback = last_w is not None and any((not w) and i > last_w for i, w in calls)
    last_out = (steps[done - 1].get("output") or "") if done > 0 else ""
    return dict(answer=answer, writes=len(writes), any_write=bool(writes), readback=readback,
                write_in_completion_step=last_w == done, paged=paged,
                prev_step_failed=last_out.startswith("Execution failed"),
                steps_to_done=done + 1)


def fail_type(tests):
    bad = [t["requirement"] for t in tests if not t["passed"]]
    ans = any(b.strip().startswith("assert answers match") for b in bad)
    state = any(not b.strip().startswith("assert answers match") for b in bad)
    return "answer_and_state" if ans and state else "answer_only" if ans else "state_only" if state else "none"


def main():
    rows = [json.loads(l) for l in open(RUNS) if l.strip()]
    V = [r for r in rows if TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    F = []
    for r in V:
        f = features([json.loads(l) for l in open(r["trajectory"]) if l.strip()])
        if f:
            f.update(ok=bool(r["success"]), ft=fail_type(r["tests"]), task=r["task"])
            F.append(f)
    ok = [f for f in F if f["ok"]]; bad = [f for f in F if not f["ok"]]
    print(f"completion calls {len(F)}: solved {len(ok)}, failed {len(bad)}")
    print("failed-test type among failed completions:", dict(collections.Counter(f["ft"] for f in bad)))

    def kind(f):
        if f["any_write"]:
            return "wrote, read back afterwards" if f["readback"] else "wrote, no later read before completing"
        return "read-only, answered" if f["answer"] else "read-only, no answer"
    print("\npublic situation at completion: failed / solved / failure rate")
    for k in sorted({kind(f) for f in F}):
        b = sum(kind(f) == k for f in bad); o = sum(kind(f) == k for f in ok)
        print(f"  {k:42s} {b:3d} {o:4d} {b/max(b+o,1):5.0%}")
    print("\nsingle public flags: failed with flag / solved with flag / failure rate with / without")
    for name in ("paged", "write_in_completion_step", "prev_step_failed", "answer"):
        b = sum(f[name] for f in bad); o = sum(f[name] for f in ok)
        nb, no = len(bad) - b, len(ok) - o
        print(f"  {name:26s} {b:3d} {o:4d} {b/max(b+o,1):5.0%} {nb/max(nb+no,1):5.0%}")
    print("\nfailed completions by public situation and failed-test type:")
    t = collections.Counter((kind(f), f["ft"]) for f in bad)
    for k, v in sorted(t.items()):
        print(f"  {k[0]:42s} {k[1]:18s} {v}")
    # task confounding: within-task comparison for the main contrast
    per = collections.defaultdict(lambda: collections.defaultdict(list))
    for f in F:
        if f["any_write"]:
            per[f["task"]][f["readback"]].append(not f["ok"])
    d = [sum(v[False]) / len(v[False]) - sum(v[True]) / len(v[True]) for v in per.values() if v[False] and v[True]]
    print(f"\nwithin-task: failure rate without read-back minus with read-back, over {len(d)} tasks having both: "
          f"mean {sum(d)/max(len(d),1):+.2f}; positive on {sum(x>0 for x in d)}, negative on {sum(x<0 for x in d)}, zero on {sum(x==0 for x in d)}")


if __name__ == "__main__":
    main()
