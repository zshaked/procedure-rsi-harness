"""v9 extra (not pre-registered, reported as such in RESULTS_v9.md): blame only the line a failing case
returned from and the condition guarding it, instead of every executed line. Needs the Part A truth files
under $PILOT_RUNS/v9 (python3 v9_build.py screen && python3 v9_build.py plant, or rebuild.py v9).

  python3 v9_blame_return.py      -> $PILOT_RUNS/v9/blame_return.json  (saved copy: results/v9/blame_return.json)
"""
import sys, json, math, difflib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import v9_build as v
from bench import grade
out = {}
for tf in sorted(v.TRUTH.glob("*_A1_*.json")):
    T = json.loads(tf.read_text()); pol, src, ref = T["policy"], T["faulty"], T["ref"]
    m = v.load_src(src, f"<b:{tf.stem}>"); fn = m.respond.__code__.co_filename
    learn, fb = v.labeled(pol); t = v.tools_for(pol)
    lines = src.splitlines()
    spect = []
    for r in learn + fb:
        trace = []
        def tr(f, ev, a):
            if f.f_code.co_filename == fn and ev == "line" and f.f_code.co_name == "respond":
                trace.append(f.f_lineno)
            return tr
        sys.settrace(tr)
        try: o = m.respond(r["request"], t)
        except Exception: o = None
        finally: sys.settrace(None)
        last = trace[-1] if trace else None
        # guarding condition: nearest preceding executed 'if' line
        guard = next((ln for ln in reversed(trace[:-1]) if lines[ln-1].strip().startswith("if ")), None)
        spect.append(({last, guard} - {None}, grade(o, r["hidden"]["operator_reply"])[0]))
    nf = sum(not p for _, p in spect)
    sc = {}
    for ln in set().union(*(s for s, _ in spect)):
        ef = sum(1 for s, p in spect if ln in s and not p); ep = sum(1 for s, p in spect if ln in s and p)
        sc[ln] = ef / math.sqrt(nf * (ef + ep)) if nf and ef + ep else 0
    sm = difflib.SequenceMatcher(None, ref.splitlines(), lines); fl = set()
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op in ("replace", "insert"): fl |= set(range(j1 + 1, j2 + 1))
        elif op == "delete": fl |= {j1, j1 + 1}
    best = max((sc.get(l, 0) for l in fl), default=0)
    rank = sum(1 for l in sc if sc[l] >= best) if best > 0 else None
    ranked = sorted(sc, key=lambda l: -sc[l])[:3]
    out[tf.stem] = {"rank": rank, "candidates": len(sc), "fault_lines": sorted(fl), "top3": [(l, round(sc[l], 2), lines[l-1].strip()[:60]) for l in ranked]}
    print(tf.stem, "rank", rank, "of", len(sc), "| fault", sorted(fl), [lines[l-1].strip()[:50] for l in sorted(fl) if l <= len(lines)])
json.dump(out, open(v.ROOT / 'blame_return.json', 'w'), indent=1)
