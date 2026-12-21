"""Independent check of the answer-presence control and a mechanical intent label.
Reads the run log, agent code (syntax tree only) and public task instructions.
Nothing is executed. Prints counts only, no instruction text."""
import collections, itertools, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import completion_scope_check as c

ROOT = os.environ.get("APPWORLD_ROOT", os.path.expanduser("~/zshaked/appworld"))


def load(tag_re):
    rows = [json.loads(l) for l in open(c.RUNS) if l.strip()]
    out = []
    for r in rows:
        if re.fullmatch(tag_re, r.get("tag", "")) and r["completed"]:
            f = c.run_features([json.loads(l) for l in open(r["trajectory"]) if l.strip()])
            out.append(dict(task=r["task"], seed=r["seed"], harness=r["harness"], ok=bool(r["success"]),
                            done=f is not None, wrote=bool(f and f["wrote"]), answer=bool(f and f["answer"] != "none")))
    return out


def pairs(R):
    G = collections.defaultdict(list)
    for r in R:
        G[(r["task"], r["seed"])].append(r)
    res = collections.Counter()
    for g in G.values():
        for a, b in itertools.combinations(g, 2):
            if a["harness"] == b["harness"] or a["ok"] == b["ok"] or not (a["done"] and b["done"]):
                continue
            res["discordant completed pairs"] += 1
            w, l = (a, b) if a["ok"] else (b, a)
            for name, flag in (("no-answer rule", lambda r: r["answer"]),
                               ("interaction rule", lambda r: (r["wrote"] and r["answer"]) or (not r["wrote"] and not r["answer"]))):
                res[name + (": picks winner" if flag(l) and not flag(w) else ": picks loser" if flag(w) and not flag(l) else ": tie")] += 1
    return res


def intent(text):
    """Mechanical label from the instruction text only. 'answer' if it is phrased as a question."""
    t = text.strip().lower()
    q = t.endswith("?") or re.match(r"(what|which|who|whom|whose|how|when|where|is|are|does|do|did|was|were|name|list|tell|give me|find out)\b", t)
    return "asks a question" if q else "imperative, no question"


def main():
    V = load(r"engine_pilot_v\d{3}")
    L = load(r"engine_pilot_learn")
    print("variant pilot:", dict(pairs(V)))
    print("learn archive runs:", len(L), "tasks:", len({r["task"] for r in L}), dict(pairs(L)))
    stem = lambda t: t.split("_")[0]
    pv, pl = {r["task"] for r in V}, {r["task"] for r in L}
    print("task-id overlap pilot/learn:", len(pv & pl), "| learn tasks sharing a scenario stem with a pilot task:",
          sum(stem(t) in {stem(x) for x in pv} for t in pl), "of", len(pl),
          "| distinct scenario stems: pilot", len({stem(t) for t in pv}), "learn", len({stem(t) for t in pl}))
    # mechanical intent vs what solved runs did
    lab = {}
    for t in pv:
        spec = json.load(open(os.path.join(ROOT, "data/tasks", t, "specs.json")))
        lab[t] = intent(spec["instruction"])
    print("\nmechanical intent over", len(lab), "unique pilot tasks:", dict(collections.Counter(lab.values())),
          "| unique instruction texts:", len({json.load(open(os.path.join(ROOT, 'data/tasks', t, 'specs.json')))['instruction'] for t in pv}))
    tab = collections.Counter()
    for r in V:
        if r["done"]:
            tab[(lab[r["task"]], "answer" if r["answer"] else "no answer", "solved" if r["ok"] else "failed")] += 1
    print("intent label x answer given x outcome (completions):")
    for k in sorted(tab):
        print("  ", k, tab[k])
    # does any task have solved runs both with and without an answer? (would indicate 'both' or scoring tolerance)
    per = collections.defaultdict(set)
    for r in V:
        if r["done"] and r["ok"]:
            per[r["task"]].add(r["answer"])
    print("tasks whose solved runs include both answer and no-answer completions:", sum(len(v) == 2 for v in per.values()))
    wa = collections.defaultdict(set)
    for r in V:
        if r["done"] and r["ok"]:
            wa[r["task"]].add((r["wrote"], r["answer"]))
    print("tasks with any solved change+answer completion (a 'both' task):", sum((True, True) in v for v in wa.values()))


if __name__ == "__main__":
    main()
