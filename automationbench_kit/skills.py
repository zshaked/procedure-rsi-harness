"""Helpers for the skill-ablation experiment (SKILLS.md). No agent runs here; run_skills.sh calls these.

  python skills.py ablate   --harness H.txt --drop 3 --out H_minus3.txt
  python skills.py select   --splits splits.json --split build --domains a,b --full F1.json F2.json \
                            --ablated 1 A1.json --ablated 2 A2.json ... --out selected.json
  python skills.py newskills --before H_minus3.txt --after R3.txt            (prints the skills R3 added)
  python skills.py judge    --removed H.txt:3 --candidate R3.txt --model M  (blind: does R3 restate skill 3?)
  python skills.py recovery --splits splits.json --split gate --domains a,b --full F.json --minus M.json --repaired R.json
  python skills.py transfer-files --selected selected.json --harness H.txt --out-dir harnesses
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import statistics as st
from pathlib import Path

SKILL_RE = re.compile(r"^\s*\**\s*SKILL\s+(\d+)\s*[:.\-]\s*(.*)$", re.I)


def parse(text: str) -> list[dict]:
    skills, cur = [], None
    for line in text.splitlines():
        m = SKILL_RE.match(line)
        if m:
            cur = {"title": m.group(2).strip().strip("*").strip(), "body": []}
            skills.append(cur)
        elif cur is not None and line.strip():
            cur["body"].append(line.strip())
    for s in skills:
        s["body"] = " ".join(s["body"])
    return skills


def render(skills: list[dict]) -> str:
    return "\n\n".join(f"SKILL {i + 1}: {s['title']}\n{s['body']}" for i, s in enumerate(skills)) + "\n"


def norm(s: dict) -> str:
    return re.sub(r"\W+", " ", (s["title"] + " " + s["body"]).lower()).strip()


def task_pass(paths, names):
    per = {}
    for p in paths:
        for t in json.load(open(p))["tasks"]:
            if t["name"] in names:
                per.setdefault(t["name"], []).append(float(bool(t.get("passed"))))
    return {n: st.mean(v) for n, v in per.items()}


def names_for(splits, split, domains):
    names = json.load(open(splits))[split]
    if domains:
        d = set(domains.split(","))
        names = [n for n in names if n.split(".")[0] in d]
    return set(names)


def cmd_ablate(a):
    sk = parse(Path(a.harness).read_text())
    assert 1 <= a.drop <= len(sk), f"harness has {len(sk)} skills"
    Path(a.out).write_text(render([s for i, s in enumerate(sk, 1) if i != a.drop]))


def cmd_select(a):
    """Load-bearing skill = removing it costs >= MIN_DROP points on the source build tasks AND loses >= MIN_TASKS
    tasks that the full harness passed on every seed. Pre-registered in SKILLS.md. Top 3 by drop."""
    names = names_for(a.splits, a.split, a.domains)
    full = task_pass(a.full, names)
    rows = []
    for idx, path in a.ablated:
        ab = task_pass([path], names)
        common = sorted(set(full) & set(ab))
        drop = 100 * (st.mean(full[n] for n in common) - st.mean(ab[n] for n in common))
        lost = sum(1 for n in common if full[n] == 1.0 and ab[n] == 0.0)
        gained = sum(1 for n in common if full[n] == 0.0 and ab[n] == 1.0)
        rows.append({"skill": int(idx), "drop_pts": round(drop, 2), "lost_tasks": lost, "gained_tasks": gained,
                     "tasks": len(common)})
    rows.sort(key=lambda r: -r["drop_pts"])
    chosen = [r["skill"] for r in rows if r["drop_pts"] >= a.min_drop and r["lost_tasks"] >= a.min_tasks][:3]
    out = {"full_pass": round(100 * st.mean(full.values()), 2), "ablations": rows, "load_bearing": chosen,
           "rule": f"drop >= {a.min_drop} pts and lost >= {a.min_tasks} tasks, top 3"}
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


def new_skills(before_text, after_text, thresh=0.75):
    before = [norm(s) for s in parse(before_text)]
    return [s for s in parse(after_text)
            if not any(difflib.SequenceMatcher(None, norm(s), b).ratio() >= thresh for b in before)]


def cmd_newskills(a):
    print(render(new_skills(Path(a.before).read_text(), Path(a.after).read_text())), end="")


JUDGE = """Below is one rule (A) for a workflow-automation agent, and a list of rules (B). Does any rule in B tell the
agent to do substantially the same thing as A, even if worded differently or more narrowly? Answer with one line:
YES <number of the matching rule in B> or NO."""


def cmd_judge(a):
    from propose import call
    path, idx = a.removed.rsplit(":", 1)
    removed = parse(Path(path).read_text())[int(idx) - 1]
    cand = parse(Path(a.candidate).read_text())
    user = (f"A:\n{removed['title']}. {removed['body']}\n\nB:\n"
            + "\n".join(f"{i + 1}. {s['title']}. {s['body']}" for i, s in enumerate(cand)))
    text, _, _ = call(a.model, JUDGE, user, 0)
    verdict = text.strip().splitlines()[0] if text.strip() else "NO"
    print(json.dumps({"removed": idx, "candidate": a.candidate, "verdict": verdict}))


def cmd_recovery(a):
    names = names_for(a.splits, a.split, a.domains)
    f, m, r = task_pass(a.full, names), task_pass([a.minus], names), task_pass([a.repaired], names)
    common = sorted(set(f) & set(m) & set(r))
    pf, pm, pr = (100 * st.mean(x[n] for n in common) for x in (f, m, r))
    rec = (pr - pm) / (pf - pm) if pf - pm > 0 else None
    print(json.dumps({"tasks": len(common), "full": round(pf, 2), "minus": round(pm, 2), "repaired": round(pr, 2),
                      "recovery": None if rec is None else round(rec, 3)}))


def cmd_transfer_files(a):
    """Build the three transfer inputs from the repairs of the load-bearing skills:
    library.txt   the skills the repairs added (used directly on target domains: arm L)
    repair_examples.md  each repair as an episode: the failed checks it saw and the skill it wrote (arm X)
    skill_kinds.md      titles only of the skills that mattered on the source domains (arm K)"""
    sel = json.loads(Path(a.selected).read_text())
    H = parse(Path(a.harness).read_text())
    out = Path(a.out_dir)
    lib, ex, kinds = [], [], []
    for i in sel["load_bearing"]:
        minus, rep = out / f"H_minus{i}.txt", out / f"R{i}.txt"
        if not rep.exists():
            continue
        added = new_skills(minus.read_text(), rep.read_text())
        lib += added
        kinds.append(H[i - 1]["title"])
        fails = []
        for p in sorted(Path(a.runs).glob(f"H_minus{i}_build*.json")):
            for t in json.load(open(p))["tasks"]:
                if t["name"].split(".")[0] in set(a.domains.split(",")) and not t.get("passed"):
                    fails += [x.get("description") or x.get("assertion") or "" for x in t.get("assertion_results", [])
                              if not x.get("passed") and not x.get("excluded")]
        common = [f"- {c[:160]}" for c, _ in __import__("collections").Counter(fails).most_common(6)]
        ex.append(f"### Repair {len(ex) + 1}\n\nFailed checks the repairer saw most often:\n" + "\n".join(common)
                  + "\n\nThe skill it wrote in response:\n\n" + (render(added) if added else "(no new skill)\n"))
    (out / "library.txt").write_text(render(lib) if lib else "")
    (out / "repair_examples.md").write_text(
        "Worked repairs from OTHER kinds of business workflow. Apps, records and values there do not apply here. "
        "What carries over is the move from a pattern of failed checks to a general working habit.\n\n" + "\n".join(ex))
    (out / "skill_kinds.md").write_text(
        "Working habits that mattered most on other kinds of business workflow (titles only):\n"
        + "\n".join(f"- {k}" for k in kinds) + "\n")
    print(f"library: {len(lib)} skills; examples: {len(ex)}; kinds: {len(kinds)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ablate"); p.add_argument("--harness", required=True); p.add_argument("--drop", type=int, required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("select")
    for f in ("--splits", "--out"):
        p.add_argument(f, required=True)
    p.add_argument("--split", default="build"); p.add_argument("--domains")
    p.add_argument("--full", nargs="+", required=True); p.add_argument("--ablated", nargs=2, action="append", required=True)
    p.add_argument("--min-drop", type=float, default=3.0); p.add_argument("--min-tasks", type=int, default=4)
    p = sub.add_parser("newskills"); p.add_argument("--before", required=True); p.add_argument("--after", required=True)
    p = sub.add_parser("judge"); p.add_argument("--removed", required=True); p.add_argument("--candidate", required=True); p.add_argument("--model", required=True)
    p = sub.add_parser("recovery")
    for f in ("--splits", "--full", "--minus", "--repaired"):
        p.add_argument(f, required=True)
    p.add_argument("--split", default="gate"); p.add_argument("--domains")
    p = sub.add_parser("transfer-files")
    for f in ("--selected", "--harness", "--out-dir", "--runs", "--domains"):
        p.add_argument(f, required=True)
    a = ap.parse_args()
    if a.cmd == "recovery":
        a.full = [a.full]
    {"ablate": cmd_ablate, "select": cmd_select, "newskills": cmd_newskills, "judge": cmd_judge,
     "recovery": cmd_recovery, "transfer-files": cmd_transfer_files}[a.cmd](a)


if __name__ == "__main__":
    main()
