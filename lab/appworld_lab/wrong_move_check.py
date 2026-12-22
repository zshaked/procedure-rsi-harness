"""Where is a lookup or a retry the wrong move? Archive counts (variant pilot runs).
Syntax trees, step outputs and AppWorld's request log. Nothing executed. Counts only."""
import ast, collections, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import completion_scope_check as c
import doc_lookup_check as d
import doc_lookup_requests as q

SKIP = {"api_docs", "supervisor"}
READ = c.READ


def main():
    rows = [json.loads(l) for l in open(c.RUNS) if l.strip()]
    V = [r for r in rows if c.TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    table = q.route_table()
    look = collections.Counter(); retry = collections.Counter(); dup = collections.Counter()
    share = collections.defaultdict(list)
    for r in V:
        raw = [json.loads(l) for l in open(r["trajectory"]) if l.strip()]
        steps = d.steps_calls(raw)
        f = c.run_features(raw)
        cat = "timeout" if f is None else "solved" if r["success"] else "completed, failed"
        # --- lookups, from the request log (what was actually requested, in order)
        p = os.path.join(q.ROOT, f"experiments/outputs/lab_{r['tag']}_s{r['seed']}_{r['harness']}/tasks/{r['task']}/logs/api_calls.jsonl")
        seen = set(); ever_used = set(); order = []
        for line in open(p):
            x = json.loads(line)
            if x["url"].startswith("/api_docs/api_doc"):
                order.append(("doc", (x["data"].get("app_name"), x["data"].get("api_name"))))
            elif not x["url"].startswith("/api_docs"):
                app, op = q.name_of(table, x["method"], x["url"])
                if app not in SKIP and op:
                    order.append(("use", (app, op))); ever_used.add((app, op))
        used_so_far = set()
        for kind, key in order:
            if kind == "use":
                used_so_far.add(key); continue
            look["doc requests"] += 1
            if key in seen:
                look["repeat of a doc already requested in this run"] += 1
            elif key in used_so_far:
                look["first doc request after the API was already used"] += 1
            if key not in ever_used:
                look["doc for an API never called in this run"] += 1
            seen.add(key)
        doc_steps = sum(any(a == "api_docs" for a, b, k in s) for s in steps)
        share[cat].append(doc_steps / max(len(steps), 1))
        # --- retries after a failed step
        for i in range(len(raw) - 1):
            if (raw[i].get("output") or "").startswith("Execution failed"):
                a, b = (raw[i].get("code") or "").strip(), (raw[i + 1].get("code") or "").strip()
                if not b or (raw[i + 1].get("output") or "").startswith("No ```python"):
                    continue
                k = "identical code resubmitted" if a == b else "changed code"
                retry[k] += 1
                retry[k + ": fails again"] += (raw[i + 1].get("output") or "").startswith("Execution failed")
        # --- repeated identical write calls (same API, same literal arguments) that both ran without error
        writes = collections.Counter()
        for i, s in enumerate(raw):
            if (s.get("output") or "").startswith(("Execution failed", "No ```python")):
                continue
            try:
                tree = ast.parse(s.get("code") or "")
            except SyntaxError:
                continue
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Attribute) \
                        and isinstance(n.func.value.value, ast.Name) and n.func.value.value.id == "apis" \
                        and n.func.value.attr not in SKIP and n.func.attr.split("_")[0] not in READ:
                    if all(isinstance(k.value, ast.Constant) for k in n.keywords) and not n.args:
                        writes[(n.func.value.attr, n.func.attr, ast.dump(n))] += 1
        has_dup = any(v > 1 for v in writes.values())
        if f is not None:
            dup[("repeated identical write" if has_dup else "no repeated write", "solved" if r["success"] else "failed")] += 1
            if has_dup and not r["success"]:
                dup["repeated-write failures with a state test failed"] += c.fail_type(r["tests"]) in ("state only", "answer+state")
    n = look["doc requests"]
    print("lookups:")
    for k, v in look.items():
        print(f"  {k:52s} {v:5d} {v/n:5.0%}")
    print("share of steps that request documentation, by outcome (mean, n):")
    for k, v in share.items():
        print(f"  {k:20s} {sum(v)/len(v):5.0%}  n={len(v)}")
    print("after a failed step:")
    for k in ("identical code resubmitted", "changed code"):
        print(f"  {k:28s} {retry[k]:4d}, fails again {retry[k + ': fails again']:4d} ({retry[k + ': fails again']/max(retry[k],1):.0%})")
    print("completions with a repeated identical write call:", {str(k): v for k, v in dup.items()})


if __name__ == "__main__":
    main()
