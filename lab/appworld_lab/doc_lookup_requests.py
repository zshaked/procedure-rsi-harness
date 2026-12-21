"""Documentation lookup before first use, two symmetric versions (variant pilot runs).
A. Recorded requests: AppWorld's own request log, in order. Routes are mapped to API names with
   the public OpenAPI files. Credit = a doc request for that API (or the app's API list) earlier
   in the log. Same-step lookups count here, because the log has no step boundaries.
B. Code steps: syntax trees of the agent's code. Credit only from a strictly earlier step, for
   the full doc and for the API list alike.
Nothing is executed. Counts only."""
import collections, glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import completion_scope_check as c
import doc_lookup_check as d

ROOT = os.environ.get("APPWORLD_ROOT", os.path.expanduser("~/zshaked/appworld"))
SKIP = {"api_docs", "supervisor"}


def route_table():
    table = []
    for f in glob.glob(os.path.join(ROOT, "data/api_docs/openapi/*.json")):
        app = os.path.basename(f)[:-5]
        for path, methods in json.load(open(f))["paths"].items():
            rx = re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", path) + "/?$")
            for method, spec in methods.items():
                if isinstance(spec, dict) and spec.get("operationId"):
                    table.append((app, method.lower(), rx, path.count("{"), spec["operationId"].split("__", 1)[-1]))
    table.sort(key=lambda t: t[3])  # literal routes before parameterised ones
    return table


def name_of(table, method, url):
    path = url.split("?")[0]
    app = path.strip("/").split("/")[0]
    for a, m, rx, _, op in table:
        if a == app and m == method.lower() and rx.match(path):
            return app, op
    return app, None


def requests_version(V):
    table = route_table()
    tot = collections.Counter(); unmapped = 0; per_run = []
    for r in V:
        p = os.path.join(ROOT, f"experiments/outputs/lab_{r['tag']}_s{r['seed']}_{r['harness']}/tasks/{r['task']}/logs/api_calls.jsonl")
        docs, lists, used = set(), set(), set()
        n = full = 0
        for line in open(p):
            x = json.loads(line)
            if x["url"].startswith("/api_docs/api_doc"):
                docs.add((x["data"].get("app_name"), x["data"].get("api_name")))
            elif x["url"].startswith("/api_docs/api_descriptions"):
                lists.add(x["data"].get("app_name"))
            elif not x["url"].startswith("/api_docs"):
                app, op = name_of(table, x["method"], x["url"])
                if app in SKIP:
                    continue
                if op is None:
                    unmapped += 1
                    continue
                if (app, op) in used:
                    continue
                used.add((app, op)); n += 1
                k = "full doc earlier" if (app, op) in docs else "API list only" if app in lists else "neither"
                tot[k] += 1; full += k == "full doc earlier"
        if n:
            per_run.append((r, full / n))
    return tot, unmapped, per_run


def steps_version(V):
    tot = collections.Counter(); per_run = []
    for r in V:
        steps = d.steps_calls([json.loads(l) for l in open(r["trajectory"]) if l.strip()])
        docs, lists, used = set(), set(), set()
        n = full = 0
        for calls in steps:
            new_docs, new_lists = set(), set()
            for app, api, kw in calls:
                if app == "api_docs" and api == "show_api_doc" and "app_name" in kw and "api_name" in kw:
                    new_docs.add((kw["app_name"], kw["api_name"]))
                if app == "api_docs" and api == "show_api_descriptions" and "app_name" in kw:
                    new_lists.add(kw["app_name"])
            for app, api, kw in calls:
                if app in SKIP or (app, api) in used:
                    continue
                used.add((app, api)); n += 1
                k = "full doc earlier" if (app, api) in docs else "API list only" if app in lists else "neither"
                tot[k] += 1; full += k == "full doc earlier"
            docs |= new_docs; lists |= new_lists
        if n:
            per_run.append((r, full / n))
    return tot, per_run


def report(name, tot, per_run):
    N = sum(tot.values())
    print(f"\n{name}: first uses {N}: " + ", ".join(f"{k} {v} ({v/N:.0%})" for k, v in tot.most_common()))
    restated = {}
    for r, _ in per_run:
        p = os.path.join(r["harness_dir"], "guidance.md")
        restated[r["tag"]] = len(re.findall(r"api_doc|documentation", open(p).read().lower())) >= 2 if os.path.isfile(p) else False
    for label, key, pos in (("restated minus not", lambda r: restated[r["tag"]], None), ("solved minus failed", lambda r: bool(r["success"]), None)):
        per = collections.defaultdict(lambda: {True: [], False: []})
        for r, rate in per_run:
            per[r["task"]][key(r)].append(rate)
        diff = [sum(v[True]) / len(v[True]) - sum(v[False]) / len(v[False]) for v in per.values() if v[True] and v[False]]
        print(f"  within-task lookup rate, {label}: mean {sum(diff)/len(diff):+.3f} over {len(diff)} tasks; positive {sum(x>0 for x in diff)}, negative {sum(x<0 for x in diff)}")


def main():
    rows = [json.loads(l) for l in open(c.RUNS) if l.strip()]
    V = [r for r in rows if c.TAG.fullmatch(r.get("tag", "")) and r["completed"]]
    tot, unmapped, per_run = requests_version(V)
    report("A. recorded requests (same-step lookups count)", tot, per_run)
    print(f"  requests whose route did not map to an API name: {unmapped}")
    tot, per_run = steps_version(V)
    report("B. code steps (strictly earlier step for both kinds)", tot, per_run)


if __name__ == "__main__":
    main()
