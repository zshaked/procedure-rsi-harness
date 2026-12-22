"""How new are the train generators the variant pilot never used? Counts only.

Uses the train manifest, the pilot task lists, the local run log (task ids and tags only) and
two per-task labels shipped with the public train split (required apps, difficulty). It reads
no instructions, solutions, answers, dev or test data, and prints no task ids.

    LAB_RUNS_DIR=... APPWORLD_ROOT=... python3 lab/appworld_lab/transfer_exposure.py
"""
import collections
import json
import os
from pathlib import Path

AW = Path(os.environ.get("APPWORLD_ROOT", Path.home() / "zshaked/appworld")) / "data"
RUNS = Path(os.environ.get("LAB_RUNS_DIR", Path.home() / "zshaked/lab_runs")) / "appworld"
gen = lambda t: t.split("_")[0]  # noqa: E731


def label(t, name):
    return json.loads((AW / "tasks" / t / "ground_truth" / name).read_text())


def main():
    ids = sorted(x.split(":")[0] for x in (AW / "datasets/train.txt").read_text().split())
    p = json.loads((RUNS / "variants/engine_pilot/tasks.json").read_text())
    learn, ev = set(p["learn"]), set(p["eval"])
    pilot = learn | ev
    gens, pg = {gen(t) for t in ids}, {gen(t) for t in pilot}
    absent = gens - pg
    per = collections.Counter(collections.Counter(gen(t) for t in pilot).values())
    print(f"train ids {len(ids)}  generators {len(gens)}  pilot learn/eval ids {len(learn)}/{len(ev)}")
    print(f"pilot generators {len(pg)}  shared learn-eval generators {len({gen(t) for t in learn} & {gen(t) for t in ev})}")
    print(f"generators absent from pilot {len(absent)}  their ids {sum(gen(t) in absent for t in ids)}  "
          f"ids absent from pilot {len(set(ids) - pilot)}  pilot ids per generator {dict(sorted(per.items()))}")

    ran = collections.defaultdict(set)
    for line in open(RUNS / "runs.jsonl"):
        if line.strip():
            r = json.loads(line)
            ran[r["task"]].add(r.get("tag", ""))
    tr = set(ids) & set(ran)
    print(f"local run log: train ids ever run {len(tr)}, outside the pilot lists {len(tr - pilot)}, "
          f"in absent generators {sum(gen(t) in absent for t in tr)}")

    apps = {t: frozenset(label(t, "required_apps.json")) for t in ids}
    diff = {t: label(t, "metadata.json")["difficulty"] for t in ids}
    assert all(len({apps[t] for t in ids if gen(t) == g}) == 1 for g in gens), "apps vary within a generator"
    gapps = {g: next(apps[t] for t in ids if gen(t) == g) for g in gens}
    gdiff = {g: next(diff[t] for t in ids if gen(t) == g) for g in gens}
    pilot_apps = set().union(*(gapps[g] for g in pg))
    pilot_sets = {gapps[g] for g in pg}
    print(f"distinct apps in train {len(set().union(*gapps.values()))}, used by pilot generators {len(pilot_apps)}")
    print(f"absent generators whose apps are all used in the pilot: {sum(gapps[g] <= pilot_apps for g in absent)}/{len(absent)}")
    print(f"absent generators with exactly the app set of some pilot generator: {sum(gapps[g] in pilot_sets for g in absent)}/{len(absent)}")
    print(f"apps per generator: absent {sorted(len(gapps[g]) for g in absent)}  pilot mean {sum(len(gapps[g]) for g in pg) / len(pg):.2f}")
    for name, group in (("absent", absent), ("pilot", pg)):
        print(f"difficulty of {name} generators: {dict(sorted(collections.Counter(gdiff[g] for g in group).items()))}")
    # the proposed probes: third id of generators with exactly two pilot ids
    two = [g for g in pg if sum(gen(t) == g for t in pilot) == 2]
    in_learn = sum(any(gen(t) == g for t in learn) for g in two)
    print(f"probe-eligible generators (two pilot ids) {len(two)}; with a learn id {in_learn}; "
          f"difficulty {dict(sorted(collections.Counter(gdiff[g] for g in two).items()))}")
    ones = [g for g in pg if sum(gen(t) == g for t in pilot) != 2]
    print(f"other pilot generators {len(ones)}; difficulty {dict(sorted(collections.Counter(gdiff[g] for g in ones).items()))}")


if __name__ == "__main__":
    main()
