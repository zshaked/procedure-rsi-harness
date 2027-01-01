"""C1: selection on fixed four-attempt pools, train-only, model-free. Counts/ratios only."""
import json,os,re,glob,collections,itertools,statistics as st
from pathlib import Path
RUNS=Path(os.environ.get('LAB_RUNS_DIR', Path.home()/'lab_runs')); AW=Path(os.environ.get('APPWORLD_ROOT', Path.home()/'appworld'))
train=set((AW/'data/datasets/train.txt').read_text().split())
meth={}
for f in glob.glob(str(AW/'data/api_docs/standard/*.json')):
    if f.endswith('api_docs.json'): continue
    for n,a in json.load(open(f)).items(): meth[(a['app_name'],a['api_name'])]=a['method']
R=[]
for l in open(RUNS/'appworld'/'runs.jsonl'):
    try: r=json.loads(l)
    except Exception: continue
    if r.get('completed') and r.get('score') is not None and r.get('model')!='dry-run' and r.get('task') in train and r.get('trajectory') and Path(r['trajectory']).is_file(): R.append(r)
cnt=collections.Counter(r['trajectory'] for r in R); R=[r for r in R if cnt[r['trajectory']]==1]
CALL=re.compile(r'apis\.(\w+)\.(\w+)\(')
def bad(o): return 'Traceback' in o or 'Execution failed' in o or 'Exception' in o
def feats(r):
    S=[json.loads(l) for l in Path(r['trajectory']).read_text().splitlines() if l.strip()]
    codes=[(e.get('code') or '') for e in S]; outs=[(e.get('output') or '') for e in S]
    fin=bool(codes) and 'complete_task(' in codes[-1]
    anyc=any('complete_task(' in c for c in codes)
    w_ok=w_bad=0; last_w_ok=None; comp_ok=None; ans=False
    for c,o in zip(codes,outs):
        calls=CALL.findall(c)
        ws=[x for x in calls if meth.get(x,'GET')!='GET' and x[0]!='supervisor' and x[1] not in('login','logout')]
        if ws:
            if bad(o): w_bad+=1; last_w_ok=False
            else: w_ok+=1; last_w_ok=True
        if 'complete_task(' in c:
            comp_ok=not bad(o)
            m=re.search(r'complete_task\(([^)]*)\)',c); a=(m.group(1) if m else '').strip()
            ans=bool(a) and 'None' not in a and 'answer' in a or (bool(a) and 'status' not in a and 'None' not in a)
    return dict(fin=fin,anyc=anyc,w_ok=w_ok,w_bad=w_bad,last_w_ok=last_w_ok,comp_ok=comp_ok,ans=ans,n=len(S))
rules={
 'random': lambda f:0,
 'any completion call': lambda f:f['anyc'],
 'final-step completion': lambda f:f['fin'],
 'completion ran without error': lambda f:bool(f['anyc'] and f['comp_ok']),
 'effect evidence (ok write or answer given)': lambda f:bool(f['anyc'] and (f['w_ok']>0 or f['ans'])),
 'effect + last write ok': lambda f:(f['fin'],bool(f['w_ok']>0 or f['ans']),f['last_w_ok'] is not False),
 'final completion then fewest failed writes': lambda f:(f['fin'],-f['w_bad']),
 'final completion then fewest steps': lambda f:(f['fin'],-f['n']),
 'final completion then most ok writes': lambda f:(f['fin'],f['w_ok']),
}
bt=collections.defaultdict(list)
for r in R: bt[r['task']].append((feats(r),bool(r['success'])))
pools={t:v for t,v in bt.items() if len(v)>=4}
print('rows',len(R),'tasks with >=4',len(pools))
F=[f for v in bt.values() for f,_ in v]; Y=[s for v in bt.values() for _,s in v]
print('runs with any ok write',sum(f['w_ok']>0 for f in F),'with answer arg',sum(f['ans'] for f in F),'with a failed write',sum(f['w_bad']>0 for f in F))
def pool_score(v,key):
    tot=0;n=0
    for sub in itertools.combinations(range(len(v)),4):
        ks=[key(v[i][0]) for i in sub]; m=max(ks); best=[i for i,k in zip(sub,ks) if k==m]
        tot+=sum(v[i][1] for i in best)/len(best); n+=1
    return tot/n
res={}
for name,key in rules.items():
    per={t:pool_score(v,key) for t,v in pools.items()}; res[name]=per
    print('%-46s %6.2f%%'%(name,100*st.mean(per.values())))
orc=st.mean(sum(any(v[i][1] for i in sub) for sub in itertools.combinations(range(len(v)),4))/sum(1 for _ in itertools.combinations(range(len(v)),4)) for v in pools.values())
print('%-46s %6.2f%%'%('oracle (any success in pool)',100*orc))
base=res['final-step completion']
for name in rules:
    if name in('random','final-step completion'): continue
    d=[res[name][t]-base[t] for t in pools]; up=sum(x>1e-9 for x in d); dn=sum(x<-1e-9 for x in d)
    print('vs final-step: %-44s mean %+.2f pts, tasks up %d down %d same %d'%(name,100*st.mean(d),up,dn,len(d)-up-dn))
# single-run discrimination among runs with final completion
G=[(f,s) for f,s in zip(F,Y) if f['fin']]
def tab(cond,label):
    a=[s for f,s in G if cond(f)]; b=[s for f,s in G if not cond(f)]
    print('%-40s yes: %d/%d succeed (%.2f)   no: %d/%d (%.2f)'%(label,sum(a),len(a),sum(a)/max(1,len(a)),sum(b),len(b),sum(b)/max(1,len(b))))
print('among',len(G),'runs ending in completion:')
tab(lambda f:f['w_ok']>0 or f['ans'],'effect evidence'); tab(lambda f:f['w_bad']==0,'no failed write'); tab(lambda f:f['last_w_ok'] is not False,'last write ok'); tab(lambda f:f['w_ok']>0,'any ok write'); tab(lambda f:f['ans'],'answer argument given')
