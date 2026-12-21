"""Independent replication of the AppWorld variant-pair counts and a noise check
on the 5 same / 5 reversed cross-task comparisons. Reads only the local run log
(numbers and ids); no trajectories, no task text. Prints aggregates only."""
import json, os, re, random, collections, itertools, statistics as st
P=os.path.join(os.environ.get("LAB_RUNS_DIR", os.path.expanduser("~/zshaked/lab_runs")),"appworld/runs.jsonl")
rows=[json.loads(l) for l in open(P) if l.strip()]
V=[r for r in rows if re.fullmatch(r"engine_pilot_v\d{3}", r.get("tag",""))]
done=[r for r in V if r["completed"]]
print("variant rows", len(V), "completed", len(done), "incomplete", len(V)-len(done), "solves", sum(r["success"] for r in done))
# 198 vs 199: when were rows written, and any suspicious completed rows
ts=sorted(r["t"] for r in done); print("first/last completed timestamps", ts[0], ts[-1])
byday=collections.Counter(str(r["t"])[:10] for r in done); print("completed by day", dict(byday))
susp=[r for r in done if r["steps"]<=1 or r["tokens_out"]==0 or r.get("error")]
print("completed rows with <=1 step, zero output tokens or an error field:", len(susp), [(r["steps"],r["tokens_out"],bool(r.get("error")),r["score"]) for r in susp][:8])
G=collections.defaultdict(dict)
for r in done: G[(r["task"],r["seed"])][r["harness"]]=int(r["success"])
pairs=disc=0
for g in G.values():
    for a,b in itertools.combinations(sorted(g),2):
        pairs+=1; disc+= g[a]!=g[b]
print("matched pairs", pairs, "discordant", disc, "harnesses", len({r['harness'] for r in done}), "tasks", len({r['task'] for r in done}))
def cross(G):
    # per (task) and harness pair: winner sign, seed matched within task
    W=collections.defaultdict(dict)   # pair -> task -> sign list
    for (task,seed),g in G.items():
        for a,b in itertools.combinations(sorted(g),2):
            W[(a,b)].setdefault(task,[]).append(g[a]-g[b])
    same=rev=one=both=n=0
    for pr,d in W.items():
        for t1,t2 in itertools.combinations(sorted(d),2):
            for s1 in d[t1]:
                for s2 in d[t2]:
                    n+=1
                    if s1 and s2: same+= s1==s2; rev+= s1!=s2
                    elif s1 or s2: one+=1
                    else: both+=1
    return n,both,one,same,rev
print("cross-task comparisons, both tie, one tie, same winner, reversed:", cross(G))
# Null 1: harness labels carry no information. Shuffle labels within each task-seed group.
random.seed(7); sims=[]
for _ in range(4000):
    H={}
    for k,g in G.items():
        hs=list(g); vals=[g[h] for h in hs]; random.shuffle(vals); H[k]=dict(zip(hs,vals))
    n,both,one,same,rev=cross(H); sims.append((same,rev))
inf=[s+r for s,r in sims]; sm=[s for s,r in sims]
print("label-shuffle null: informative comparisons mean %.1f (5-95%%: %d-%d); same-winner mean %.1f; share same %.2f; P(same>=5)=%.2f"%(
    st.mean(inf), sorted(inf)[200], sorted(inf)[3800], st.mean(sm), sum(sm)/max(1,sum(inf)), sum(s>=5 for s in sm)/len(sm)))
# Is there any harness main effect at all? statistic: variance of task-centred harness means
def stat(G):
    acc=collections.defaultdict(list)
    for g in G.values():
        if len(g)<2: continue
        m=sum(g.values())/len(g)
        for h,v in g.items(): acc[h].append(v-m)
    return sum(len(v)*(sum(v)/len(v))**2 for v in acc.values())
obs=stat(G); null=[]
for _ in range(4000):
    H={}
    for k,g in G.items():
        hs=list(g); vals=[g[h] for h in hs]; random.shuffle(vals); H[k]=dict(zip(hs,vals))
    null.append(stat(H))
print("harness main effect: observed %.3f, null mean %.3f, permutation p=%.3f"%(obs, st.mean(null), sum(x>=obs for x in null)/len(null)))
# Repeat noise on binary success: same task, same harness, same tag family, repeated plain runs
plain=[r for r in rows if r["completed"] and r["tag"] in ("plain_appworld","edit6_plain") or (r["completed"] and r["tag"].startswith("temp0_r"))]
B=collections.defaultdict(list)
for r in rows:
    if r["completed"] and (r["harness"] in (None,"","plain") or r["tag"].startswith(("plain","temp0_r","edit6_plain"))):
        B[(r["task"], r["tag"].startswith("temp0"))].append(int(r["success"]))
fl=tot=0
for v in B.values():
    for a,b in itertools.combinations(v,2): tot+=1; fl+= a!=b
print("plain repeats: tasks with >=2 runs", sum(len(v)>1 for v in B.values()), "run pairs", tot, "binary flips", fl, "rate %.2f"%(fl/max(tot,1)))
# variant-level: fraction of discordant among different-harness pairs for comparison
print("different-harness same-task discordance %.2f"%(disc/pairs))
