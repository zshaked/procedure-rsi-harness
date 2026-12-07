"""v8: the improvement loop (propose -> check on held-out labeled cases -> keep if better) vs one-shot with the same labels.

Arms (Haiku, 25 histories, no operator):
  L    loop. Start: the v6 H25 procedure of the same policy and replicate. Two rounds. In each round a fresh run
       gets the current procedure, the 25 histories, and feedback.jsonl: the cases among 50 labeled "feedback" cases
       where the current procedure disagrees with the operator. After each round the new procedure is kept only if
       its agreement with the operator on 50 other labeled "gate" cases does not drop (GEPA / harness-evolution style).
  LH   loop with an edit log (v8.1 ablation of L). Identical to L, except each round's sandbox also holds
       edit_log.jsonl: every earlier attempt in this policy/replicate (what it targeted, the change as a diff, the
       gate score before and after, kept or rejected, why), and the run must write CHANGE.md saying what it
       targeted and what it changed. Only aggregate gate counts are shown, never gate cases.
  H125 one shot with the same labels: 25 histories + the 100 labeled cases (feedback + gate) as further histories.

The 100 labeled cases are the benchmark's search_validation split (operator replies, with operator mistakes).

  python3 v8_build.py h125 <policy> <rep>
  python3 v8_build.py round <policy> <rep> <k>      builds round k from the current kept procedure
  python3 v8_build.py gate <policy> <rep> <k>       scores round k on the gate cases and updates the kept procedure
  python3 v8_build.py round|gate <policy> <rep> <k> LH     the same for the edit-log arm
"""
from __future__ import annotations
import difflib, importlib.util, json, shutil, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bench import grade  # noqa: E402
from bench2 import README2, export, load2  # noqa: E402
from paths import run_root  # noqa: E402

ROOT = run_root("v8")
FIELDS = ("account_id", "instrument_id", "as_of", "as_of_assumed", "settled", "pending", "pending_date")


def val(policy):
    v = [r for r in load2(policy) if r["role"] == "search_validation"]
    return v[:50], v[50:]


def hist_row(r):
    return {"case_id": r["case_id"], "request": r["request"], "reply_text": r["reply_text"],
            "reply_outcome": r["hidden"]["operator_reply"]["outcome"],
            "reply_fields": {f: r["hidden"]["operator_reply"].get(f) for f in FIELDS}}


def run_proc(sb: Path, proc_path: Path, rows):
    sys.path.insert(0, str(sb))
    spec = importlib.util.spec_from_file_location("t" + sb.name, sb / "tools.py"); t = importlib.util.module_from_spec(spec); spec.loader.exec_module(t)
    spec = importlib.util.spec_from_file_location("p" + str(abs(hash(str(proc_path)))), proc_path); p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)
    out = []
    for r in rows:
        try:
            out.append(p.respond(r["request"], t))
        except Exception as e:  # noqa: BLE001
            out.append({"outcome": "ERROR:" + repr(e)[:60]})
    return out


def state_file(policy, rep, arm="L"):
    return ROOT / f"{policy}_{arm}_r{rep}.state.json"


def diff_text(old: Path, new: Path, limit=3000):
    d = "".join(difflib.unified_diff(old.read_text().splitlines(True), new.read_text().splitlines(True),
                                     "kept/procedure.py", "proposed/procedure.py", n=1))
    return d if len(d) <= limit else d[:limit] + f"\n... [{len(d) - limit} more characters]"


def edit_entry(k, S, sb, old, new, keep):
    note = (sb / "CHANGE.md").read_text().strip()[:1500] if (sb / "CHANGE.md").exists() else "(no CHANGE.md written)"
    proposed = sb / "procedure.py"
    if new < 0:
        why = "no procedure.py produced"
    elif new > old:
        why = f"kept: gate agreement rose {old} -> {new} of 50"
    elif new == old:
        why = f"kept: gate agreement unchanged at {old} of 50 (ties keep the new version)"
    else:
        why = f"rejected: gate agreement fell {old} -> {new} of 50"
    return {"round": k, "started_from_round": S["kept_round"], "change_note": note,
            "diff": diff_text(Path(S["kept"]), proposed) if proposed.exists() else "",
            "gate_before": old, "gate_after": new, "kept": keep, "why": why}


def main():
    cmd, policy, rep = sys.argv[1], sys.argv[2], int(sys.argv[3])
    arm = sys.argv[5] if len(sys.argv) > 5 else "L"
    assert arm in ("L", "LH"), arm
    ROOT.mkdir(exist_ok=True)
    fb, gt = val(policy)
    if cmd == "h125":
        sb = ROOT / f"{policy}_H125_r{rep}"
        export(policy, sb, 25, 0)
        rows = [json.loads(l) for l in (sb / "histories.jsonl").read_text().splitlines()] + [hist_row(r) for r in fb + gt]
        (sb / "histories.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
        extra = "- `unlabeled.jsonl` — further requests from the same period, with no reply. Use them as you see fit.\n"
        (sb / "README.md").write_text(README2.format(n=len(rows), oracle=extra))
        print("built", sb.name, len(rows)); return
    st = state_file(policy, rep, arm)
    if not st.exists():
        st.write_text(json.dumps({"kept": str(HERE / "results" / "arms_v6" / f"{policy}_H25_r{rep}" / "procedure.py"), "kept_round": 0, "log": [], "edits": []}))
    S = json.loads(st.read_text())
    k = int(sys.argv[4])
    sb = ROOT / f"{policy}_{arm}{k}_r{rep}"
    if cmd == "round":
        export(policy, sb, 25, 0)
        shutil.copy(S["kept"], sb / "procedure.py")
        resp = run_proc(sb, sb / "procedure.py", fb)
        bad = []
        for r, out in zip(fb, resp):
            if not grade(out, r["hidden"]["operator_reply"])[0]:
                h = hist_row(r)
                bad.append({**h, "your_response": out})
        (sb / "feedback.jsonl").write_text("\n".join(json.dumps(b) for b in bad))
        extra = (f"- `unlabeled.jsonl` — further requests from the same period, with no reply.\n"
                 f"- `procedure.py` — already exists: the current version of the procedure, written earlier from the same histories.\n"
                 f"- `feedback.jsonl` — {len(bad)} further past emails (not in histories.jsonl) where the current procedure's response "
                 f"(`your_response`) differs from the reply an operator actually sent. Same fields as histories. These came from a review of "
                 f"{len(fb)} such emails; on the other {len(fb) - len(bad)} the procedure agreed with the operator. Operators are occasionally wrong.\n")
        if arm == "LH":
            edits = S.get("edits", [])
            (sb / "edit_log.jsonl").write_text("\n".join(json.dumps(e) for e in edits))
            extra += (f"- `edit_log.jsonl` — {len(edits)} earlier attempts to improve this procedure, oldest first: what each "
                      f"targeted (`change_note`), the change (`diff`), agreement with the operator on 50 held-back labeled "
                      f"emails before and after (`gate_before`, `gate_after`; you never see those emails), and whether it was "
                      f"kept. Read it first. Do not repeat a rejected change unless feedback.jsonl gives new evidence for it; "
                      f"a fall of one or two out of 50 can be noise.\n"
                      f"- When you finish, write `CHANGE.md`: which feedback cases you targeted, the general rule you changed, "
                      f"and what you expect it to fix. Under 200 words.\n")
        (sb / "README.md").write_text(README2.format(n=25, oracle=extra))
        S["log"].append({"round": k, "start_from_round": S["kept_round"], "feedback_failures": len(bad)})
        st.write_text(json.dumps(S, indent=1))
        print("built", sb.name, "feedback failures", len(bad), "of", len(fb)); return
    if cmd == "gate":
        old = sum(grade(o, r["hidden"]["operator_reply"])[0] for o, r in zip(run_proc(sb, Path(S["kept"]), gt), gt))
        new = sum(grade(o, r["hidden"]["operator_reply"])[0] for o, r in zip(run_proc(sb, sb / "procedure.py", gt), gt)) if (sb / "procedure.py").exists() else -1
        keep = new >= old
        if arm == "LH":  # before the kept procedure is replaced, so the diff is against what the run started from
            S.setdefault("edits", []).append(edit_entry(k, S, sb, old, new, keep))
        if keep:
            dst = ROOT / f"{policy}_{arm}_r{rep}.kept_round{k}.py"
            shutil.copy(sb / "procedure.py", dst)
            S["kept"], S["kept_round"] = str(dst), k
        S["log"].append({"round": k, "gate_old": old, "gate_new": new, "kept": keep})
        st.write_text(json.dumps(S, indent=1))
        print(sb.name, "gate", old, "->", new, "kept" if keep else "rejected")


if __name__ == "__main__":
    main()
