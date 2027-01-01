"""C1: answer self-consistency as a selector on four-attempt pools (train-only, model-free). Counts only."""
import json,os,re,collections,itertools,statistics as st
from pathlib import Path
RUNS=Path(os.environ.get('LAB_RUNS_DIR', Path.home()/'lab_runs')); AW=Path(os.environ.get('APPWORLD_ROOT', Path.home()/'appworld'))
O=AW/'experiments'/'outputs'
train=set((AW/'data/datasets/train.txt').read_text().split())
R=[]
for l in open(RUNS/'appworld'/'runs.jsonl'):
    try: r=json.loads(l)
    except Exception: continue
    if r.get('completed') and r.get('score') is not None and r.get('model')!='dry-run' and r.get('task') in train and r.get('trajectory') and Path(r['trajectory']).is_file(): R.append(r)
cnt=collections.Counter(r['trajectory'] for r in R); R=[r for r in R if cnt[r['trajectory']]==1]
def norm(a):
    if a is None: return None
    s=str(a).strip().lower().strip('."\'')
    s=re.sub(r'\s+',' ',s); s=s.replace(',','') if re.fullmatch(r'[\$\d,\.\- ]+',s) else s
    s=s.lstrip('$')
    try: return repr(round(float(s),2))
    except ValueError: return s
def submitted(r):
    f=O/f"lab_{r['tag']}_s{r.get('seed',100)}_{r.get('harness') or 'plain'}"/'tasks'/r['task']/'dbs'/'supervisor.jsonl'
    if not f.is_file(): return ('missing',None)
    ans=('none',None)
    for l in open(f):
        if l.strip():
            x=json.loads(l)
            if x[0].startswith('UPDATE tasks SET status'): ans=('done',norm(x[1][2]))
    return ans
bt=collections.defaultdict(list); miss=0
for r in R:
    st_,a=submitted(r); miss+=st_=='missing'
    fin='complete_task(' in Path(r['trajectory']).read_text()
    bt[r['task']].append(dict(done=st_=='done',a=a,y=bool(r['success']),fin=fin))
print('rows',len(R),'output missing',miss,'db says done',sum(v['done'] for t in bt.values() for v in t),'traj has completion',sum(v['fin'] for t in bt.values() for v in t))
ans_task={t for t,v in bt.items() if sum(x['a'] is not None for x in v)>=len(v)/2}
print('tasks',len(bt),'answer-type tasks',len(ans_task),'runs on them',sum(len(bt[t]) for t in ans_task),'success on them',sum(x['y'] for t in ans_task for x in bt[t]))
# answer agreement stats on answer tasks
corr_major=0; n_major=0
for t in ans_task:
    v=[x for x in bt[t] if x['a'] is not None]; c=collections.Counter(x['a'] for x in v)
    top,k=c.most_common(1)[0]; ok=[x['y'] for x in v if x['a']==top]
    n_major+=1; corr_major+=(sum(ok)/len(ok)>0.5)
    
print('answer tasks where the plurality answer is (mostly) the correct one',corr_major,'of',n_major)
print('distinct answers per answer task: median',st.median(len({x['a'] for x in bt[t] if x['a'] is not None}) for t in ans_task))
def sel(v,rule):
    tot=n=0
    for sub in itertools.combinations(range(len(v)),4):
        P=[v[i] for i in sub]
        if rule=='random': ks=[0]*4
        elif rule=='done': ks=[p['done'] for p in P]
        else:
            c=collections.Counter(p['a'] for p in P if p['done'] and p['a'] is not None)
            ks=[(p['done'], c[p['a']] if (p['done'] and p['a'] is not None) else (1 if p['done'] else 0)) for p in P]
        m=max(ks); best=[p for p,k in zip(P,ks) if k==m]; tot+=sum(p['y'] for p in best)/len(best); n+=1
    return tot/n
def orc(v):
    s=list(itertools.combinations(range(len(v)),4)); return sum(any(v[i]['y'] for i in sub) for sub in s)/len(s)
for label,T in (('all tasks >=4 runs',[t for t in bt if len(bt[t])>=4]),('answer-type tasks',[t for t in ans_task if len(bt[t])>=4]),('action-type tasks',[t for t in bt if t not in ans_task and len(bt[t])>=4])):
    res={r:{t:sel(bt[t],r) for t in T} for r in ('random','done','agree')}
    o=st.mean(orc(bt[t]) for t in T)
    d=[res['agree'][t]-res['done'][t] for t in T]
    print('%-22s n=%2d random %.2f%% completion %.2f%% +agreement %.2f%% oracle %.2f%% | agreement vs completion: up %d down %d same %d'%(label,len(T),*(100*st.mean(res[r].values()) for r in ('random','done','agree')),100*o,sum(x>1e-9 for x in d),sum(x<-1e-9 for x in d),sum(abs(x)<=1e-9 for x in d)))
import random
T=[t for t in bt if len(bt[t])>=4]
empt=sum(1 for t in bt for x in bt[t] if x['done'] and x['a'] in (None,'','none','null'))
print('done runs with empty/None answer',empt,'; tasks with >=2 distinct non-empty answers',sum(len({x['a'] for x in bt[t] if x['a'] not in (None,'','none','null')})>=2 for t in T))
D=[sel(bt[t],'agree')-sel(bt[t],'done') for t in T]
rng=random.Random(7); bs=sorted(st.mean(rng.choices(D,k=len(D))) for _ in range(5000))
print('agreement minus completion: mean %+.2f pts, task bootstrap 95%% [%+.2f, %+.2f]'%(100*st.mean(D),100*bs[125],100*bs[4875]))
# plurality answer wrong cases: unanimous-wrong pools share
def unan_wrong(v):
    s=list(itertools.combinations(range(len(v)),4)); k=0
    for sub in s:
        P=[v[i] for i in sub if v[i]['done']]
        if P:
            c=collections.Counter(p['a'] for p in P); top=c.most_common(1)[0][0]
            k+= all(not p['y'] for p in P if p['a']==top) and c[top]>=2
    return k/len(s)
print('share of pools where a repeated top answer is wrong: mean over tasks %.2f%%'%(100*st.mean(unan_wrong(bt[t]) for t in T)))
# pool size sensitivity
for K in (2,3,4,6):
    def selK(v,rule):
        tot=n=0
        for sub in itertools.combinations(range(len(v)),K):
            P=[v[i] for i in sub]
            if rule=='done': ks=[p['done'] for p in P]
            else:
                c=collections.Counter(p['a'] for p in P if p['done'])
                ks=[(p['done'], c[p['a']] if p['done'] else 0) for p in P]
            m=max(ks); best=[p for p,k in zip(P,ks) if k==m]; tot+=sum(p['y'] for p in best)/len(best); n+=1
        return tot/n
    TK=[t for t in bt if len(bt[t])>=max(K,4) and len(bt[t])<=22]
    print('pool size',K,'tasks',len(TK),'completion %.2f%% agreement %.2f%%'%(100*st.mean(selK(bt[t],'done') for t in TK),100*st.mean(selK(bt[t],'agree') for t in TK)))
