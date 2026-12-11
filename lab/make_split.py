"""Frozen JobBench split for the lab: 31 train / 34 test, the sizes Harness² reports.

Harness² did not release its 31/34 partition, and its split_tasks.py (seed 42, fraction 0.5,
floor per occupation) gives 21/44 because 14 of 35 occupations have one task. This keeps the
official per-occupation shuffle (random.Random(f"{seed}:{domain}")) and allocates the 31 train
slots across occupations by largest remainder of n * 31/65, ties broken by a seeded draw.
"""
import json, random, sys
from collections import defaultdict
from pathlib import Path

root = Path(sys.argv[1])            # .../job-bench-eval/dataset/main
out = Path(sys.argv[2])
SEED, N_TRAIN = 42, 31
by = defaultdict(list)
for p in sorted(root.glob("*/task*/task_folder/TASK_INSTRUCTIONS.txt")):
    t = p.parent.parent.relative_to(root).as_posix()
    by[t.split("/")[0]].append(t)
total = sum(map(len, by.values()))
quota = {d: len(v) * N_TRAIN / total for d, v in by.items()}
base = {d: int(q) for d, q in quota.items()}
rng = random.Random(SEED)
order = sorted(by, key=lambda d: (-(quota[d] - base[d]), rng.random()))
for d in order[: N_TRAIN - sum(base.values())]:
    base[d] += 1
train, test = [], []
for d, ids in sorted(by.items()):
    ids = sorted(ids)
    random.Random(f"{SEED}:{d}").shuffle(ids)
    train += ids[: base[d]]; test += ids[base[d]:]
json.dump({"benchmark": "jb", "seed": SEED, "rule": "largest-remainder 31/65 per occupation",
           "train": sorted(train), "test": sorted(test)}, out.open("x"), indent=2)
print(f"{out}: {len(train)} train, {len(test)} test, {total} tasks")
