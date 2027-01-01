"""Track T3 step 1 baseline: model-free process verifiers on TRAIN-split AppWorld runs.

No model calls. Reads $LAB_RUNS_DIR/appworld/runs.jsonl and $APPWORLD_ROOT/data/datasets/train.txt.
Prints counts and ratios only (no task text), so the output is safe to paste back.
Any learned or LLM verifier has to beat these numbers, within task as well as overall.

    python lab/verifier/process_baseline.py
"""
import json,os,collections,re,statistics as st
from pathlib import Path
RUNS=Path(os.environ.get('LAB_RUNS_DIR', Path.home()/'lab_runs'))
AW=Path(os.environ.get('APPWORLD_ROOT', Path.home()/'appworld'))
train=set((AW/'data/datasets/train.txt').read_text().split())
R=[]
for l in open(RUNS/'appworld'/'runs.jsonl'):
    try: r=json.loads(l)
    except Exception: continue
    if r.get('completed') and r.get('score') is not None and r.get('model')!='dry-run' and r.get('task') in train and r.get('trajectory') and Path(r['trajectory']).is_file(): R.append(r)
def feats(r):
    S=[json.loads(l) for l in Path(r['trajectory']).read_text().splitlines() if l.strip()]
    outs=[(e.get('output') or '') for e in S]; codes=[(e.get('code') or '') for e in S]
    err=[('Traceback' in o or 'Execution failed' in o or 'Error' in o[:200]) for o in outs]
    called=any('complete_task(' in c for c in codes)
    last_called=bool(codes) and 'complete_task(' in codes[-1]
    n=len(S)
    write=sum(bool(re.search(r'\.(create|update|delete|add|remove|send|post|put|like|unlike|follow|pay|transfer|move|set)\w*\(',c)) for c in codes)
    return dict(self_report=float(called), last_step_complete=float(last_called),
        few_steps=-n, few_errors=-sum(err), low_error_rate=-(sum(err)/n if n else 1),
        no_error_in_last3=-float(any(err[-3:])), clean_final=-float(bool(err) and err[-1]),
        few_tokens=-sum(e.get('tokens_out',0) for e in S), has_write=float(write>0),
        complete_and_clean_tail=float(called and not any(err[-2:])))
X=[(r,feats(r)) for r in R]
y=[bool(r['success']) for r,_ in X]
print('runs',len(X),'tasks',len({r['task'] for r,_ in X}),'success',sum(y),'base rate',round(sum(y)/len(y),3))
def auc(pos,neg):
    if not pos or not neg: return None
    return sum((p>n)+0.5*(p==n) for p in pos for n in neg)/(len(pos)*len(neg))
bt=collections.defaultdict(list)
for (r,f),s in zip(X,y): bt[r['task']].append((f,s))
mixed={t:v for t,v in bt.items() if any(s for _,s in v) and not all(s for _,s in v)}
print('mixed tasks',len(mixed),'runs in mixed',sum(len(v) for v in mixed.values()))
print('%-26s %7s %9s %9s %9s %9s'%('verifier','AUROC','withinAUC','acceptFail','rejectSucc','(binary)'))
for k in X[0][1]:
    pos=[f[k] for (r,f),s in zip(X,y) if s]; neg=[f[k] for (r,f),s in zip(X,y) if not s]
    a=auc(pos,neg)
    # within-task: pooled pairs within same task
    num=den=0
    for t,v in mixed.items():
        P=[f[k] for f,s in v if s]; N=[f[k] for f,s in v if not s]
        num+=sum((p>n)+0.5*(p==n) for p in P for n in N); den+=len(P)*len(N)
    vals=set(pos+neg)
    if vals<={0.0,1.0}: fa=sum(n==1 for n in neg)/len(neg); rs=sum(p==0 for p in pos)/len(pos); b='%9.3f %9.3f'%(fa,rs)
    else: b='%9s %9s'%('-','-')
    print('%-26s %7.3f %9.3f %s'%(k,a,num/den,b))
# self-report detail
sr=[(f['self_report'],s) for (r,f),s in zip(X,y)]
print('self_report: said done',sum(a for a,_ in sr),'of those failed',sum(1 for a,s in sr if a and not s),'; never said done',sum(1 for a,_ in sr if not a),'of those succeeded',sum(1 for a,s in sr if not a and s))
# partial credit: among failures, fraction of tests passed
fr=[r['pass_count']/r['num_tests'] for r,_ in X if not r['success'] and r.get('num_tests')]
print('failed runs',len(fr),'median share of tests passed',round(st.median(fr),2),'share passing >=80% of tests',round(sum(x>=.8 for x in fr)/len(fr),2))
# which tests fail in failed runs that said done: label counts
lab=collections.Counter()
for (r,f),s in zip(X,y):
    if f['self_report'] and not s:
        for t in r['tests']:
            if not t['passed']: lab[t.get('label')]+=1
print('failed-test labels among confident failures',lab.most_common(6))
