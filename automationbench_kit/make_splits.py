"""Fixed train/test split of AutomationBench tasks, from a completed baseline export.

  python make_splits.py runs/stock_s1.json > splits.json

60% train / 40% test within each domain, seed 0, sorted by task name first so the split does not depend on run order.
Train is further split into 'build' (used to write harnesses) and 'gate' (used only by arms that select candidates).
"""
import collections
import json
import random
import sys

tasks = [t["name"] for t in json.load(open(sys.argv[1]))["tasks"]]
by = collections.defaultdict(list)
for n in sorted(set(tasks)):
    by[n.split(".")[0]].append(n)
out = {"build": [], "gate": [], "test": []}
for dom, names in sorted(by.items()):
    if dom == "simple":
        continue
    r = random.Random(0)
    names = names[:]
    r.shuffle(names)
    n_train = round(0.6 * len(names))
    train, test = names[:n_train], names[n_train:]
    n_gate = round(0.25 * len(train))
    out["gate"] += train[:n_gate]
    out["build"] += train[n_gate:]
    out["test"] += test
print(json.dumps(out, indent=1))
print({k: len(v) for k, v in out.items()}, file=sys.stderr)
