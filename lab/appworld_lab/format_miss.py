"""Classify replies from which the harness extracted no code (variant pilot runs).
Reads saved replies as text only: nothing is executed. Prints counts only.
The harness accepts the first ```python or ```py fence that is closed."""
import collections, json, os, re

RUNS = os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")), "appworld/runs.jsonl")
TAG = re.compile(r"engine_pilot_v\d{3}")
OPEN = re.compile(r"```([A-Za-z0-9_+-]*)[ \t]*(\n|$)")


def classify(reply, tokens_out):
    t = reply or ""
    if not t.strip():
        return "empty_reply"
    fences = t.count("```")
    opens = [m.group(1).lower() for m in OPEN.finditer(t)]
    if fences == 0:
        return "prose_only_looks_like_code" if re.search(r"^\s*(apis\.|print\(|import |[a-z_]+ = )", t, re.M) else "prose_only"
    if re.search(r"```(?:python|py)\s*\n", t):
        return "python_fence_never_closed"
    if re.search(r"```(?:python|py)\S", t) or re.search(r"```(?:python|py)[ \t]+\S", t):
        return "python_fence_code_on_same_line"
    tags = [o for o in opens if o]
    if tags:
        return "other_language_tag"
    return "untagged_fence"


def main():
    rows = [json.loads(l) for l in open(RUNS) if l.strip()]
    V = [r for r in rows if TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    by = {"timeout": collections.Counter(), "other": collections.Counter()}
    tags = collections.Counter(); first_miss = {"timeout": [], "other": []}
    streak = {"timeout": collections.Counter(), "other": collections.Counter()}
    toks = collections.defaultdict(list); in_streak = {"timeout": [0, 0], "other": [0, 0]}
    early = collections.Counter()
    for r in V:
        steps = [json.loads(l) for l in open(r["trajectory"]) if l.strip()]
        called = any("complete_task" in (s.get("code") or "") for s in steps)
        grp = "timeout" if (not called and len(steps) >= 40) else "other"
        miss = [(s.get("output") or "").startswith("No ```python block found") for s in steps]
        run = 0; longest = 0
        for i, (s, m) in enumerate(zip(steps, miss)):
            if m:
                c = classify(s.get("reply"), s.get("tokens_out"))
                by[grp][c] += 1; toks[c].append(s.get("tokens_out") or 0)
                if c == "other_language_tag":
                    tags.update(o for o in (m_.group(1).lower() for m_ in OPEN.finditer(s.get("reply") or "")) if o)
                run += 1; longest = max(longest, run)
                in_streak[grp][0] += 1; in_streak[grp][1] += run >= 2 or (i + 1 < len(miss) and miss[i + 1])
            else:
                run = 0
        if any(miss):
            first_miss[grp].append(miss.index(True) + 1)
        streak[grp]["none" if longest == 0 else "single only" if longest == 1 else "2-4 in a row" if longest < 5 else "5+ in a row"] += 1
        # early detectability: 2 misses in a row within the first 10 steps
        e = any(miss[i] and miss[i + 1] for i in range(min(9, len(miss) - 1)))
        early[(grp, e)] += 1
    for grp in by:
        n = sum(by[grp].values())
        print(f"\n{grp}: {n} format-miss steps")
        for c, v in by[grp].most_common():
            print(f"  {c:32s} {v:4d} {v/max(n,1):5.0%}")
        print("  runs by longest miss streak:", dict(streak[grp]))
        fm = sorted(first_miss[grp])
        print(f"  share of miss steps inside a streak of 2+: {in_streak[grp][1]/max(in_streak[grp][0],1):.0%};"
              f" first miss at step (median): {fm[len(fm)//2] if fm else None}")
    print("\nother language tags seen:", dict(tags.most_common(6)))
    print("median output tokens by class:", {c: sorted(v)[len(v)//2] for c, v in toks.items()},
          "| replies at or above 7900 output tokens:", sum(x >= 7900 for v in toks.values() for x in v))
    t1, t0 = early[("timeout", True)], early[("timeout", False)]; o1, o0 = early[("other", True)], early[("other", False)]
    print(f"\nearly rule (two misses in a row within the first 10 steps): fires on {t1}/{t1+t0} timeouts and {o1}/{o1+o0} other runs;"
          f" of the {t1+o1} runs it fires on, {t1} time out")


if __name__ == "__main__":
    main()
