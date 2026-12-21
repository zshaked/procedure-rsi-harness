"""Challenge to 'earlier documentation -> fewer first-use errors' (variant pilot runs).
Syntax trees and step outputs only. Nothing executed. Counts only.
1. What kind of error follows a first use? API-argument errors (status 4xx) are the kind a doc
   could prevent; Python errors (NameError, KeyError, ...) are a negative-control outcome.
2. What happens after a first-use error: targeted lookup, direct retry, abandonment.
3. Is the gap a property of the run? Compare error rates on steps where doc exposure is irrelevant."""
import collections, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import completion_scope_check as c
import doc_lookup_check as d

SKIP = {"api_docs", "supervisor"}


def err_kind(out):
    if not out.startswith("Execution failed"):
        return None
    if re.search(r"status code is 4\d\d", out):
        return "api_4xx"
    if re.search(r"status code is 5\d\d", out):
        return "api_5xx"
    return "python"


def main():
    rows = [json.loads(l) for l in open(c.RUNS) if l.strip()]
    V = [r for r in rows if c.TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    first = []            # per first use with exactly one app call in the step
    later = collections.Counter()
    run_level = []
    for r in V:
        raw = [json.loads(l) for l in open(r["trajectory"]) if l.strip()]
        steps = d.steps_calls(raw)
        docs, used = set(), set()
        n_first = n_doc = 0; other_steps = other_err = 0
        for i, calls in enumerate(steps):
            app_calls = [(a, b) for a, b, k in calls if a not in SKIP]
            new_docs = {(k["app_name"], k["api_name"]) for a, b, k in calls
                        if a == "api_docs" and b == "show_api_doc" and "app_name" in k and "api_name" in k}
            fresh = [x for x in dict.fromkeys(app_calls) if x not in used]
            kind = err_kind(raw[i].get("output") or "")
            if not fresh and app_calls:
                other_steps += 1; other_err += kind is not None      # steps with only repeat uses
            for x in fresh:
                n_first += 1; n_doc += x in docs
            if len(app_calls) == 1 and fresh:
                x = fresh[0]
                rec = dict(task=r["task"], api=x, doc=x in docs, kind=kind, login=x[1] == "login", after=None)
                if kind:
                    # next three steps: targeted lookup / same call again / neither
                    looked = False; again = None
                    for j in range(i + 1, min(i + 4, len(steps))):
                        for a, b, k in steps[j]:
                            if a == "api_docs" and b == "show_api_doc" and (k.get("app_name"), k.get("api_name")) == x:
                                looked = True
                        if again is None and any((a, b) == x for a, b, k in steps[j]):
                            again = err_kind(raw[j].get("output") or "") is None
                    rec["after"] = ("lookup then " if looked else "no lookup, ") + \
                                   ("retry clean" if again else "retry errors" if again is False else "not retried in 3 steps")
                first.append(rec)
            used |= set(fresh); docs |= new_docs
        if n_first:
            run_level.append((n_doc / n_first, other_err / other_steps if other_steps else None, r["task"]))

    def rate(g, kinds):
        return sum(x["kind"] in kinds for x in g) / max(len(g), 1)
    for label, sel in (("all single-call first uses", lambda x: True), ("excluding login", lambda x: not x["login"])):
        g = [x for x in first if sel(x)]
        a = [x for x in g if x["doc"]]; b = [x for x in g if not x["doc"]]
        print(f"\n{label}: doc earlier n={len(a)}, no doc n={len(b)}")
        for name, kinds in (("any error", {"api_4xx", "api_5xx", "python"}), ("API 4xx (doc-preventable)", {"api_4xx"}), ("Python error (negative control)", {"python"})):
            print(f"  {name:32s} doc {rate(a, kinds):5.1%}   no doc {rate(b, kinds):5.1%}")
    # within task+API cells with both exposure states
    cells = collections.defaultdict(lambda: {True: [], False: []})
    for x in first:
        cells[(x["task"], x["api"])][x["doc"]].append(x["kind"])
    both = [v for v in cells.values() if v[True] and v[False]]
    for name, kinds in (("API 4xx", {"api_4xx"}), ("Python error", {"python"})):
        dd = [sum(k in kinds for k in v[False]) / len(v[False]) - sum(k in kinds for k in v[True]) / len(v[True]) for v in both]
        print(f"within task+API cells with both states ({len(both)}): {name} rate, no doc minus doc: mean {sum(dd)/len(dd):+.3f}; positive {sum(x>0 for x in dd)}, negative {sum(x<0 for x in dd)}")
    print("\nafter a first-use error (next three steps):")
    for doc in (True, False):
        t = collections.Counter(x["after"] for x in first if x["kind"] and x["doc"] == doc)
        print(f"  doc earlier={doc}: n={sum(t.values())}", dict(t.most_common()))
    # run-level negative control
    pairs = [(a, b) for a, b, t in run_level if b is not None]
    hi = [b for a, b in pairs if a >= 0.75]; lo = [b for a, b in pairs if a < 0.5]
    print(f"\nrun-level control: error rate on steps with only repeat uses: runs with lookup rate >= 0.75: {sum(hi)/len(hi):.1%} (n={len(hi)});"
          f" runs with lookup rate < 0.5: {sum(lo)/len(lo):.1%} (n={len(lo)})")


if __name__ == "__main__":
    main()
