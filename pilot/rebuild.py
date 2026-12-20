"""Recreate the run sandboxes behind the saved results, with no model calls.

The sandboxes of trials v6 to v9 lived outside the repository and are not committed. What is committed, under
results/arms_v6 ... results/arms_v9, is each run's output (procedure.py, NOTES.md or CHANGE.md). This script
rebuilds every sandbox from the benchmark seeds, puts the saved outputs back, and can then grade them again, so
you can check that your environment reproduces the committed numbers before you build on them.

  python3 rebuild.py                 data2 (if missing) and the sandboxes of v6, v7, v8 and v9 under $PILOT_RUNS
  python3 rebuild.py --check         the same, then grade again and compare with the committed results
  python3 rebuild.py v8 v9 --check   only the named trials (v7 needs v6; v9 needs results/arms_v6 only)

Sandboxes go to $PILOT_RUNS (default ~/pilot_runs, see paths.py). Existing files there are overwritten.
v8 is rebuilt by replaying its loop: each round's sandbox is built from the procedure kept so far, the saved
proposal is put in, and the gate decides again. The gate counts must match the saved state files.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from paths import RUNS, run_root  # noqa: E402

RES = HERE / "results"
problems: list[str] = []


def sh(*args: str) -> str:
    r = subprocess.run([sys.executable, *args], cwd=HERE, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"FAILED: python3 {' '.join(args)}\n{r.stdout[-2000:]}\n{r.stderr[-3000:]}")
    return r.stdout


def put_back(saved: Path, sandbox: Path) -> None:
    for f in saved.iterdir():
        if f.is_file():
            shutil.copy(f, sandbox / f.name)


def run_dirs(trial: str) -> list[Path]:
    return sorted(d for d in (RES / f"arms_{trial}").iterdir() if d.is_dir())


def parts(name: str) -> tuple[str, str, str]:
    policy, rest = name.split("_", 1)
    arm, rep = rest.rsplit("_r", 1)
    return policy, arm, rep


def grade(sandbox: Path) -> dict:
    """Fresh-mail accuracy of one sandbox. A subprocess per sandbox, because each has its own tools module."""
    code = "import json, sys\nfrom pathlib import Path\nimport v6_eval\nprint(json.dumps(v6_eval.one(Path(sys.argv[1]))))"
    r = subprocess.run([sys.executable, "-c", code, str(sandbox)], cwd=HERE, capture_output=True, text=True)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return {"valid": False, "error": (r.stderr or r.stdout)[-300:]}


def check_fresh(trial: str) -> None:
    saved = {r["run"]: r for r in json.loads((RES / f"{trial}_runs.json").read_text())}
    names = [d.name for d in run_dirs(trial) if d.name in saved]
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as ex:
        got = list(ex.map(lambda n: grade(run_root(trial) / n), names))
    bad = 0
    for n, g in zip(names, got):
        want = saved[n].get("fresh")
        have = g.get("fresh")
        if have is None or want is None or abs(have - want) > 1e-9:
            bad += 1
            problems.append(f"{trial} {n}: fresh {have} here, {want} committed {g.get('error', '')}")
    print(f"  {trial}: {len(names) - bad} of {len(names)} runs reproduce the committed fresh accuracy")


def build_v6(check: bool) -> None:
    for d in run_dirs("v6"):
        policy, arm, rep = parts(d.name)
        sh("v6_build.py", policy, arm, rep)
        put_back(d, run_root("v6") / d.name)
    print(f"  v6: {len(run_dirs('v6'))} sandboxes in {run_root('v6')}")
    if check:
        check_fresh("v6")


def build_v7(check: bool) -> None:
    for d in run_dirs("v7"):
        policy, arm, rep = parts(d.name)
        sh("v7_build.py", policy, arm, rep)
        put_back(d, run_root("v7") / d.name)
    print(f"  v7: {len(run_dirs('v7'))} sandboxes in {run_root('v7')}")
    if check:
        check_fresh("v7")


def build_v8(check: bool) -> None:
    from bench2 import export
    saved, root = RES / "arms_v8", run_root("v8")
    root.mkdir(parents=True, exist_ok=True)
    loops = sorted(saved.glob("*_L_r*.state.json"))
    for st in loops:
        policy, rep = st.name.split("_")[0], st.name.split("_r")[1].split(".")[0]
        sh("v8_build.py", "h125", policy, rep)
        put_back(saved / f"{policy}_H125_r{rep}", root / f"{policy}_H125_r{rep}")
        (root / st.name).unlink(missing_ok=True)          # replay the loop from its starting procedure
        want = [e for e in json.loads(st.read_text())["log"] if "gate_old" in e]
        for k in sorted({e["round"] for e in want}):
            sh("v8_build.py", "round", policy, rep, str(k))
            put_back(saved / f"{policy}_L{k}_r{rep}", root / f"{policy}_L{k}_r{rep}")
            sh("v8_build.py", "gate", policy, rep, str(k))
        got = [e for e in json.loads((root / st.name).read_text())["log"] if "gate_old" in e]
        if got != want:
            problems.append(f"v8 {policy} r{rep}: gate log {got} here, {want} committed")
        final = root / f"{policy}_L_r{rep}"                  # the procedure the loop ended with, as graded
        export(policy, final, 25, 0)
        put_back(saved / final.name, final)
    print(f"  v8: {len(loops)} loops replayed in {root}; gate counts "
          f"{'match' if not any(p.startswith('v8') for p in problems) else 'DIFFER from'} the saved state files")
    if check:
        check_fresh("v8")


def build_v9(check: bool) -> None:
    import v9_build as v
    saved, arms, root = RES / "v9", RES / "arms_v9", run_root("v9")
    root.mkdir(parents=True, exist_ok=True)
    (root / "scores.json").unlink(missing_ok=True)
    quiet = open(os.devnull, "w")
    out, sys.stdout = sys.stdout, quiet
    try:
        v.screen()
        v.plant()                                             # Part A sandboxes and truth files
        part_a = [d for d in run_dirs("v9") if (v.TRUTH / f"{d.name}.json").exists()]
        for d in part_a:
            put_back(d, root / d.name)
        v.score()                                             # Part A scores; examples() selects on them
        v.examples()
        v.localize()
        v.target()                                            # Part B sandboxes
        for d in run_dirs("v9"):
            if d not in part_a:
                put_back(d, root / d.name)
        v.score()
    finally:
        sys.stdout = out
        quiet.close()
    print(f"  v9: {len(run_dirs('v9'))} sandboxes in {root}")
    if check:
        same = 0
        files = ("screen.json", "plan.json", "localize.json", "scores.json", "repair_examples.md", "rule_kinds.md")
        for f in files:
            a, b = (root / f).read_text(), (saved / f).read_text()
            if f.endswith(".json"):
                a, b = json.loads(a), json.loads(b)
            if a == b:
                same += 1
            else:
                problems.append(f"v9 {f}: differs from results/v9/{f}")
        print(f"  v9: {same} of {len(files)} outputs reproduce results/v9 (screen, plan, localization, scores, examples)")


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    check = "--check" in sys.argv
    trials = args or ["v6", "v7", "v8", "v9"]
    if not (HERE / "data2" / "Q1.jsonl").exists():
        sh("bench2.py", "build")
        print("  data2: generated")
    print(f"sandboxes under {RUNS}")
    for t in trials:
        {"v6": build_v6, "v7": build_v7, "v8": build_v8, "v9": build_v9}[t](check)
    if problems:
        print("\nNOT REPRODUCED:")
        for p in problems:
            print("  " + p)
        sys.exit(1)
    print("done" + (": everything checked reproduces the committed results" if check else ""))


if __name__ == "__main__":
    main()
