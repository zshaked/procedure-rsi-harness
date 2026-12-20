"""v9: plant faults in a known-good procedure, have the proposer repair them, and test whether the repair
skill transfers to procedures that failed naturally. Pre-registered in PREREG_v9.md.

  python3 v9_build.py screen                      fault screen on the source policies (no model calls)
  python3 v9_build.py plant                       build Part A sandboxes (planted faults) per the pre-registered rule
  python3 v9_build.py localize                    Part C: spectrum-based fault localization on 1-fault sandboxes (no model)
  python3 v9_build.py examples                    after Part A: write repair_examples.md and rule_kinds.md from successes
  python3 v9_build.py target                      build Part B sandboxes (C / X / K arms on Q1, Q3 natural failures)
  python3 v9_build.py score                       grade every sandbox on 2,000 fresh emails
"""
from __future__ import annotations

import ast
import copy
import dataclasses
import difflib
import importlib.util
import inspect
import json
import math
import random
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ref_procedure2  # noqa: E402
from bench import grade  # noqa: E402
from bench2 import README2, export, load2, mentions, strip  # noqa: E402
from env2 import execute2, make_intents, make_world, policies2, render_email  # noqa: E402
from paths import run_root  # noqa: E402

ROOT = run_root("v9")
TRUTH = ROOT / "truth"
SOURCES = ("Q0", "Q2", "Q4")
TARGETS = ("Q1", "Q3")
FIELDS = ("account_id", "instrument_id", "as_of", "as_of_assumed", "settled", "pending", "pending_date")
POL = {p.name: p for p in policies2()}

# --------------------------------------------------------------------------- render the reference as plain code


class Fold(ast.NodeTransformer):
    """Inline policy parameters and remove the branches they switch off, so the code reads like a hand-written procedure."""

    def __init__(self, P, drop_tests=()):
        self.P, self.drop = P, set(drop_tests)

    def visit_Attribute(self, n):
        self.generic_visit(n)
        if isinstance(n.value, ast.Name) and n.value.id == "P":
            return ast.copy_location(ast.Constant(getattr(self.P, n.attr)), n)
        return n

    @staticmethod
    def const(n):
        return isinstance(n, ast.Constant)

    def visit_Compare(self, n):
        self.generic_visit(n)
        if self.const(n.left) and all(self.const(c) for c in n.comparators):
            return ast.copy_location(ast.Constant(eval(compile(ast.Expression(n), "<c>", "eval"))), n)
        return n

    def visit_BinOp(self, n):
        self.generic_visit(n)
        if self.const(n.left) and self.const(n.right):
            return ast.copy_location(ast.Constant(eval(compile(ast.Expression(n), "<b>", "eval"))), n)
        return n

    def visit_UnaryOp(self, n):
        self.generic_visit(n)
        if isinstance(n.op, ast.Not) and self.const(n.operand):
            return ast.copy_location(ast.Constant(not n.operand.value), n)
        return n

    def visit_BoolOp(self, n):
        self.generic_visit(n)
        keep = []
        for v in n.values:
            if self.const(v):
                if isinstance(n.op, ast.And) and not v.value:
                    return ast.copy_location(ast.Constant(False), n)
                if isinstance(n.op, ast.Or) and v.value:
                    return ast.copy_location(ast.Constant(True), n)
                continue
            keep.append(v)
        if not keep:
            return ast.copy_location(ast.Constant(isinstance(n.op, ast.And)), n)
        return keep[0] if len(keep) == 1 else ast.copy_location(ast.BoolOp(n.op, keep), n)

    def visit_IfExp(self, n):
        self.generic_visit(n)
        if self.const(n.test):
            return n.body if n.test.value else n.orelse
        return n

    def visit_If(self, n):
        if ast.unparse(n.test) in self.drop:
            return []
        self.generic_visit(n)
        if self.const(n.test):
            return (n.body if n.test.value else n.orelse) or []
        return n


def render(P, drop_tests=()) -> str:
    src = inspect.getsource(ref_procedure2)
    mod = ast.parse(src)
    helpers = [n for n in mod.body if not (isinstance(n, ast.FunctionDef) and n.name == "make_respond")
               and not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))
               and not (isinstance(n, ast.ImportFrom))]
    mk = next(n for n in mod.body if isinstance(n, ast.FunctionDef) and n.name == "make_respond")
    inner = copy.deepcopy(next(n for n in mk.body if isinstance(n, ast.FunctionDef) and n.name == "respond"))
    inner = Fold(P, drop_tests).visit(inner)
    out = ast.Module(body=helpers + [inner], type_ignores=[])
    ast.fix_missing_locations(out)
    return '"""Procedure for answering holding-confirmation emails."""\n' + ast.unparse(out) + "\n"


# --------------------------------------------------------------------------- fault catalog

STRUCT = {"drop_legal_hold": "prof['legal_hold']", "drop_future_date": "as_of > sent"}


def param_faults(P):
    """One alternative value per parameter: a plausible wrong rule a proposer could have induced."""
    alt = {
        "min_level": 3 if P.min_level == 2 else 2,
        "domain_rule": not P.domain_rule,
        "order": "resolve_first" if P.order == "auth_first" else "auth_first",
        "implicit_account": not P.implicit_account,
        "missing_asof": "request_info" if P.missing_asof == "assume_sent_date" else "assume_sent_date",
        "non_bday": "request_info" if P.non_bday == "roll_back" else "roll_back",
        "qty_basis": "total" if P.qty_basis == "settled" else "settled",
        "tol": 0.05 if P.tol != 0.05 else 0.10,
        "accept_presplit": not P.accept_presplit,
        "pending_min": 1000 if P.pending_min < 1000 else 0,
        "big_escalate": None if P.big_escalate else 1_000_000,
        "honor_opt_out": not P.honor_opt_out,
    }
    return alt


def faulty_source(policy, faults):
    P = dataclasses.replace(POL[policy])
    drops = []
    for f in faults:
        if f in STRUCT:
            drops.append(STRUCT[f])
        else:
            setattr(P, f, param_faults(POL[policy])[f])
    # ast.unparse renders the test with double quotes
    drops = [ast.unparse(ast.parse(d, mode="eval").body) for d in drops]
    return render(P, drops)


# --------------------------------------------------------------------------- running procedures

_TOOLS = {}


def tools_for(policy):
    if policy not in _TOOLS:
        sb = ROOT / "_tools" / policy
        if not (sb / "tools.py").exists():
            export(policy, sb, 0, 0)
        sys.path.insert(0, str(sb))
        spec = importlib.util.spec_from_file_location("tools_" + policy, sb / "tools.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _TOOLS[policy] = m
    return _TOOLS[policy]


def load_src(src, name):
    spec = importlib.util.spec_from_loader(name, loader=None)
    m = importlib.util.module_from_spec(spec)
    exec(compile(src, name, "exec"), m.__dict__)
    return m


def run(mod, reqs, tools):
    out = []
    for r in reqs:
        try:
            out.append(mod.respond(r, tools))
        except Exception as e:  # noqa: BLE001
            out.append({"outcome": "ERROR:" + repr(e)[:60]})
    return out


_FRESH = {}


def fresh(policy, n=2000):
    """Identical to bench2.evaluate's fresh set (same seeds), with gold."""
    if policy not in _FRESH:
        w = make_world(0)
        P = POL[policy]
        rng = random.Random(77)
        rows = []
        for it in make_intents(w, n, seed=7000 + int(policy[1:])):
            g = execute2(it, w, P)
            rows.append(({**render_email(it, w, rng), "mentions": mentions(it)}, strip(g)))
        _FRESH[policy] = rows
    return _FRESH[policy]


def labeled(policy):
    """What a sandbox's proposer sees with labels: 25 histories + 50 feedback-pool cases (operator replies)."""
    rows = load2(policy)
    learn = [r for r in rows if r["role"] == "learning"][:25]
    fb = [r for r in rows if r["role"] == "search_validation"][:50]
    return learn, fb


def hist_row(r):
    return {"case_id": r["case_id"], "request": r["request"], "reply_text": r["reply_text"],
            "reply_outcome": r["hidden"]["operator_reply"]["outcome"],
            "reply_fields": {f: r["hidden"]["operator_reply"].get(f) for f in FIELDS}}


def fresh_acc(mod, policy):
    fr = fresh(policy)
    outs = run(mod, [q for q, _ in fr], tools_for(policy))
    return outs, [grade(o, g)[0] for o, (_, g) in zip(outs, fr)]


# --------------------------------------------------------------------------- screen and plant

def screen():
    res = {}
    for pol in SOURCES:
        ref = load_src(render(POL[pol]), "ref_" + pol)
        _, ok_ref = fresh_acc(ref, pol)
        learn, fb = labeled(pol)
        t = tools_for(pol)
        rows = []
        for f in list(param_faults(POL[pol])) + list(STRUCT):
            m = load_src(faulty_source(pol, [f]), f"f_{pol}_{f}")
            _, ok = fresh_acc(m, pol)
            fo = run(m, [r["request"] for r in fb], t)
            ho = run(m, [r["request"] for r in learn], t)
            fb_fail = sum(not grade(o, r["hidden"]["operator_reply"])[0] for o, r in zip(fo, fb))
            ref_fo = run(ref, [r["request"] for r in fb], t)
            ref_fail = sum(not grade(o, r["hidden"]["operator_reply"])[0] for o, r in zip(ref_fo, fb))
            hist_dis = sum(not grade(o, r["hidden"]["operator_reply"])[0] for o, r in zip(ho, learn))
            rows.append({"fault": f, "fresh": round(sum(ok) / len(ok), 4), "drop_pts": round(100 * (sum(ok_ref) - sum(ok)) / len(ok), 2),
                         "fb_failures": fb_fail, "fb_failures_ref": ref_fail, "hist_disagree": hist_dis})
        res[pol] = {"ref_fresh": round(sum(ok_ref) / len(ok_ref), 4), "faults": rows}
        print(pol, "ref", res[pol]["ref_fresh"])
        for r in sorted(rows, key=lambda r: -r["drop_pts"]):
            print("  ", r)
    ROOT.mkdir(exist_ok=True)
    (ROOT / "screen.json").write_text(json.dumps(res, indent=1))
    return res


def choose(res):
    """Pre-registered rule: eligible = fresh drop >= 2 points and >= 2 more feedback failures than the reference.
    Single-fault sandboxes: per source policy, in order Q0, Q2, Q4, the two eligible faults with the most extra feedback
    failures (ties: larger drop) among kinds not already used by an earlier policy, so the six cover six kinds.
    Three-fault sandbox: the top three eligible faults of that policy, kinds may repeat."""
    plan, used = {}, set()
    for pol in SOURCES:
        el = [r for r in res[pol]["faults"] if r["drop_pts"] >= 2 and r["fb_failures"] - r["fb_failures_ref"] >= 2]
        el.sort(key=lambda r: (-(r["fb_failures"] - r["fb_failures_ref"]), -r["drop_pts"]))
        single = [r["fault"] for r in el if r["fault"] not in used][:2]
        used |= set(single)
        plan[pol] = {"single": single, "triple": [r["fault"] for r in el[:3]]}
    return plan


def build_repair_sandbox(pol, name, src_text, extra_files=None, extra_readme=""):
    sb = ROOT / name
    export(pol, sb, 25, 0)
    (sb / "procedure.py").write_text(src_text)
    learn, fb = labeled(pol)
    m = load_src(src_text, "cur_" + name)
    outs = run(m, [r["request"] for r in fb], tools_for(pol))
    bad = [{**hist_row(r), "your_response": o} for r, o in zip(fb, outs) if not grade(o, r["hidden"]["operator_reply"])[0]]
    (sb / "feedback.jsonl").write_text("\n".join(json.dumps(b) for b in bad))
    for fn, text in (extra_files or {}).items():
        (sb / fn).write_text(text)
    extra = ("- `unlabeled.jsonl` — further requests from the same period, with no reply.\n"
             "- `procedure.py` — already exists: the current version of the procedure, written earlier from the same histories.\n"
             f"- `feedback.jsonl` — {len(bad)} further past emails (not in histories.jsonl) where the current procedure's response "
             f"(`your_response`) differs from the reply an operator actually sent. Same fields as histories. These came from a review of "
             f"{len(fb)} such emails; on the other {len(fb) - len(bad)} the procedure agreed with the operator. Operators are occasionally wrong.\n"
             + extra_readme)
    (sb / "README.md").write_text(README2.format(n=25, oracle=extra))
    return sb, len(bad)


def plant():
    res = json.loads((ROOT / "screen.json").read_text())
    plan = choose(res)
    TRUTH.mkdir(parents=True, exist_ok=True)
    (ROOT / "plan.json").write_text(json.dumps(plan, indent=1))
    for pol, p in plan.items():
        jobs = [(f"{pol}_A1_{f}", [f]) for f in p["single"]] + [(f"{pol}_A3", p["triple"])]
        for name, faults in jobs:
            src = faulty_source(pol, faults)
            sb, nbad = build_repair_sandbox(pol, name, src)
            (TRUTH / f"{name}.json").write_text(json.dumps({"policy": pol, "faults": faults, "ref": render(POL[pol]), "faulty": src}))
            print("built", name, faults, "feedback failures", nbad)


# --------------------------------------------------------------------------- Part C: localization without a model

def localize():
    """Ochiai spectrum-based fault localization on the 75 labeled cases a proposer sees (operator replies, noisy)."""
    out = {}
    for tf in sorted(TRUTH.glob("*_A1_*.json")):
        T = json.loads(tf.read_text())
        pol, src, ref = T["policy"], T["faulty"], T["ref"]
        fname = f"<faulty:{tf.stem}>"
        m = load_src(src.replace("\r", ""), fname)
        code_name = m.respond.__code__.co_filename
        learn, fb = labeled(pol)
        cases = learn + fb
        t = tools_for(pol)
        cover, passed = [], []
        for r in cases:
            lines = set()

            def tr(frame, ev, arg):
                if frame.f_code.co_filename == code_name and ev == "line":
                    lines.add(frame.f_lineno)
                return tr
            sys.settrace(tr)
            try:
                o = m.respond(r["request"], t)
            except Exception:  # noqa: BLE001
                o = None
            finally:
                sys.settrace(None)
            cover.append(lines)
            passed.append(grade(o, r["hidden"]["operator_reply"])[0])
        nf = sum(not p for p in passed)
        allines = set().union(*cover)
        score = {}
        for ln in allines:
            ef = sum(1 for c, p in zip(cover, passed) if ln in c and not p)
            ep = sum(1 for c, p in zip(cover, passed) if ln in c and p)
            score[ln] = ef / math.sqrt(nf * (ef + ep)) if nf and (ef + ep) else 0.0
        # fault lines: lines of the faulty source that differ from the reference, or, for a deletion, the next line
        sm = difflib.SequenceMatcher(None, ref.splitlines(), src.splitlines())
        fault_lines = set()
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op in ("replace", "insert"):
                fault_lines |= set(range(j1 + 1, j2 + 1))
            elif op == "delete":
                fault_lines |= {j1, j1 + 1}
        ranked = sorted(score, key=lambda ln: -score[ln])
        # rank with ties counted pessimistically: position of the last line sharing the best fault-line score
        best = max((score.get(ln, 0.0) for ln in fault_lines), default=0.0)
        rank = sum(1 for ln in ranked if score[ln] >= best) if best > 0 else None
        out[tf.stem] = {"faults": T["faults"], "failing_cases": nf, "fault_lines": sorted(fault_lines),
                        "rank_of_fault": rank, "lines_executed": len(allines),
                        "top5": [(ln, round(score[ln], 3), src.splitlines()[ln - 1].strip()[:70]) for ln in ranked[:5]]}
        print(tf.stem, "failing", nf, "rank", rank, "of", len(allines))
    (ROOT / "localize.json").write_text(json.dumps(out, indent=1))


# --------------------------------------------------------------------------- Part B: transfer to natural failures

def examples():
    """Worked examples from Part A repairs that restored >= 80% of the fault-affected emails (pre-registered)."""
    sc = json.loads((ROOT / "scores.json").read_text())
    ex, kinds = [], set()
    for name, s in sorted(sc.items()):
        if "_A" not in name or s.get("restored") is None or s["restored"] < 0.8:
            continue
        T = json.loads((TRUTH / f"{name}.json").read_text())
        sb = ROOT / name
        note = (sb / "CHANGE.md").read_text().strip() if (sb / "CHANGE.md").exists() else "(no note)"
        diff = "".join(difflib.unified_diff(T["faulty"].splitlines(True), (sb / "procedure.py").read_text().splitlines(True),
                                            "before.py", "after.py", n=2))
        if len(diff) > 2500:
            diff = diff[:2500] + "\n... [diff truncated]\n"
        ex.append(f"### Example {len(ex) + 1}\n\nThe repairer's own note:\n\n{note}\n\nThe change it made:\n\n```diff\n{diff}```\n")
        kinds |= set(T["faults"])
    head = ("# Worked repair examples\n\nEach example is a past repair of a procedure for a DIFFERENT desk, whose rules and thresholds "
            "differ from this one. The values in them do not apply here. What carries over is how the repairer went from the "
            "feedback to the faulty rule, checked it against the histories, and changed the rule rather than individual emails.\n\n")
    (ROOT / "repair_examples.md").write_text(head + "\n".join(ex))
    human = {
        "min_level": "the entitlement level required", "domain_rule": "whether the sender's email domain must be registered",
        "order": "whether authorization is checked before or after resolving the account",
        "implicit_account": "what to do when no account is named", "missing_asof": "what to do when no as-of date is given",
        "non_bday": "as-of dates on weekends or holidays", "qty_basis": "what a stated quantity is compared against",
        "tol": "the tolerance for a stated quantity", "accept_presplit": "stated quantities equal to the pre-split figure",
        "pending_min": "the threshold for reporting pending settlements", "big_escalate": "escalating large positions",
        "honor_opt_out": "clients who opted out of email confirmations", "drop_legal_hold": "accounts under legal hold",
        "drop_future_date": "as-of dates in the future",
    }
    (ROOT / "rule_kinds.md").write_text(
        "# Rules that procedures on similar desks most often got wrong\n\nThese came from reviews of other desks; this desk's "
        "rules may differ. Check each against the histories and feedback before changing anything.\n\n"
        + "\n".join(f"- {human[k]}" for k in sorted(kinds)) + "\n")
    print(len(ex), "examples;", len(kinds), "rule kinds")


def target():
    for pol in TARGETS:
        for rep in (1, 2):
            src = (HERE / "results" / "arms_v6" / f"{pol}_H25_r{rep}" / "procedure.py").read_text()
            build_repair_sandbox(pol, f"{pol}_C_r{rep}", src)
            build_repair_sandbox(pol, f"{pol}_X_r{rep}", src, {"repair_examples.md": (ROOT / "repair_examples.md").read_text()},
                                 "- `repair_examples.md` — worked examples of repairing procedures for other desks. Read it before you start.\n")
            build_repair_sandbox(pol, f"{pol}_K_r{rep}", src, {"rule_kinds.md": (ROOT / "rule_kinds.md").read_text()},
                                 "- `rule_kinds.md` — the kinds of rule that procedures on similar desks most often got wrong. Read it before you start.\n")
            print("built", pol, rep)


# --------------------------------------------------------------------------- scoring

def score():
    out = {}
    path = ROOT / "scores.json"
    if path.exists():
        out = json.loads(path.read_text())
    for sb in sorted(p for p in ROOT.iterdir() if p.is_dir() and (p / "procedure.py").exists() and not p.name.startswith("_")):
        pol = sb.name.split("_")[0]
        start_src = None
        tf = TRUTH / f"{sb.name}.json"
        if tf.exists():
            T = json.loads(tf.read_text())
            start_src = T["faulty"]
        else:
            rep = sb.name.rsplit("_r", 1)[1]
            start_src = (HERE / "results" / "arms_v6" / f"{pol}_H25_r{rep}" / "procedure.py").read_text()
        sys.path.insert(0, str(sb))
        try:
            m = load_src((sb / "procedure.py").read_text(), "s_" + sb.name)
            outs, ok = fresh_acc(m, pol)
        except Exception as e:  # noqa: BLE001
            out[sb.name] = {"error": repr(e)[:200]}
            continue
        m0 = load_src(start_src, "s0_" + sb.name)
        outs0, ok0 = fresh_acc(m0, pol)
        rec = {"fresh_start": round(sum(ok0) / len(ok0), 4), "fresh_end": round(sum(ok) / len(ok), 4),
               "changed": (sb / "procedure.py").read_text() != start_src, "note": (sb / "CHANGE.md").exists()}
        if tf.exists():
            aff = [i for i, k in enumerate(ok0) if not k]  # emails the planted faults break (reference is 1.000)
            rec["affected"] = len(aff)
            rec["restored"] = round(sum(ok[i] for i in aff) / len(aff), 3) if aff else None
            rec["new_breaks"] = sum(1 for i, k in enumerate(ok) if not k and ok0[i])
        out[sb.name] = rec
        print(sb.name, rec)
    path.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    {"screen": screen, "plant": plant, "localize": localize, "examples": examples, "target": target, "score": score}[sys.argv[1]]()
