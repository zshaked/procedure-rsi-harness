"""Run GEPA (github.com/gepa-ai/gepa) on the pilot benchmark, so its result sits in the same table as ours.

The candidate GEPA evolves is the procedure itself: {"procedure.py": <source>}. Data are the same 25 histories and
100 labeled cases the v8 loop and the H125 one-shot arm used: GEPA trains on the 25 histories + 50 feedback cases and
selects on the 50 gate cases. The winner is graded on the same 2,000 fresh emails as every other arm.

  pip install gepa                       # or: pip install -e path/to/gepa
  export ANTHROPIC_API_KEY=...           # or any provider litellm supports
  python3 compare/gepa_adapter.py Q1 1 --reflection-lm anthropic/claude-haiku-4-5 --budget 1500
  python3 compare/gepa_adapter.py Q1 1 --dry-run     # no model: checks the adapter on the seed procedure

Budget: --budget is GEPA's max_metric_calls (one call = one procedure run on one case). For a compute-matched
comparison report the reflection-model tokens next to the Haiku tokens of the v8 arms (RESULTS_v8.md).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from bench import grade  # noqa: E402
from bench2 import export, load2  # noqa: E402

FIELDS = ("account_id", "instrument_id", "as_of", "as_of_assumed", "settled", "pending", "pending_date")


def load_tools(policy: str):
    sb = Path(tempfile.mkdtemp(prefix="gepa_")) / policy
    export(policy, sb, 25, 0)
    sys.path.insert(0, str(sb))
    spec = importlib.util.spec_from_file_location("tools_gepa", sb / "tools.py")
    t = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(t)
    return sb, t


def cases(policy: str):
    rows = load2(policy)
    learn = [r for r in rows if r["role"] == "learning"][:25]
    val = [r for r in rows if r["role"] == "search_validation"]
    as_case = lambda r: {"case_id": r["case_id"], "request": r["request"], "label": r["hidden"]["operator_reply"]}
    return [as_case(r) for r in learn + val[:50]], [as_case(r) for r in val[50:]]


class ProcedureAdapter:
    """GEPAAdapter for a procedure.py candidate (duck-typed; gepa is imported only by main)."""

    def __init__(self, tools):
        self.tools = tools

    def _compile(self, src: str):
        mod = types.ModuleType("candidate_procedure")
        exec(compile(src, "procedure.py", "exec"), mod.__dict__)  # noqa: S102 - the candidate is the program under test
        return mod

    def evaluate(self, batch, candidate, capture_traces=False):
        from gepa.core.adapter import EvaluationBatch
        outs, scores, traces = self._run(batch, candidate)
        return EvaluationBatch(outputs=outs, scores=scores, trajectories=traces if capture_traces else None)

    def _run(self, batch, candidate):
        try:
            mod = self._compile(candidate["procedure.py"])
        except Exception as e:  # noqa: BLE001
            err = {"outcome": "ERROR", "error": repr(e)[:200]}
            return [err] * len(batch), [0.0] * len(batch), [{"case": c, "response": err} for c in batch]
        outs, scores, traces = [], [], []
        for c in batch:
            try:
                r = mod.respond(c["request"], self.tools)
            except Exception as e:  # noqa: BLE001
                r = {"outcome": "ERROR", "error": repr(e)[:200]}
            ok = grade(r, c["label"])[0]
            outs.append(r)
            scores.append(float(ok))
            traces.append({"case": c, "response": r})
        return outs, scores, traces

    def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
        rows = []
        for t, s in zip(eval_batch.trajectories, eval_batch.scores):
            if s < 1.0:
                c = t["case"]
                rows.append({"Inputs": {"email": c["request"]},
                             "Generated Outputs": t["response"],
                             "Feedback": "The operator replied: " + json.dumps({k: c["label"].get(k) for k in ("outcome",) + FIELDS})
                                         + ". Operators are occasionally wrong; fix general rules, not single emails."})
        return {"procedure.py": rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("policy"); ap.add_argument("rep", type=int)
    ap.add_argument("--reflection-lm", default=None); ap.add_argument("--budget", type=int, default=1500)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    _, tools = load_tools(a.policy)
    train, val = cases(a.policy)
    seed_path = HERE / "results" / "arms_v6" / f"{a.policy}_H25_r{a.rep}" / "procedure.py"
    seed = {"procedure.py": seed_path.read_text()}
    ad = ProcedureAdapter(tools)
    if a.dry_run:
        _, s_tr, _ = ad._run(train, seed)
        _, s_va, _ = ad._run(val, seed)
        print(f"seed {seed_path.parent.name}: train agreement {sum(s_tr)}/{len(s_tr)}, gate agreement {sum(s_va)}/{len(s_va)}")
        return
    import gepa
    res = gepa.optimize(seed_candidate=seed, trainset=train, valset=val, adapter=ad,
                        reflection_lm=a.reflection_lm, max_metric_calls=a.budget)
    out = HERE / "results" / "gepa" / f"{a.policy}_GEPA_r{a.rep}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "procedure.py").write_text(res.best_candidate["procedure.py"])
    (out / "NOTES.md").write_text(f"GEPA, reflection_lm={a.reflection_lm}, budget={a.budget}\n")
    print("best candidate written to", out, "- grade it with: python3 v6_eval.py", out)


if __name__ == "__main__":
    main()
