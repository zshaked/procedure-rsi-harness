"""X1 step 0 smoke test (PREREG_X1_draft.md §3): can a small open-weights model write a runnable procedure.py
for env2 from 25 histories, and can it improve its own procedure from harness feedback?

Runs on Apple silicon with MLX (the Mac mini). No paid calls. Grading is exact and local.

  ./run_x1_smoke.sh                                  default: two models, Q0-Q4, 4 samples each
  python3 x1_smoke.py --backend reference            pipeline self-test, no model (expect accuracy 1.000)
  python3 x1_smoke.py --model mlx-community/Qwen2.5-Coder-7B-Instruct-4bit --samples 4

Per sample it records:
  stage A  write procedure.py from README + tools.py + 25 histories
  stage B  one edit: the model sees its procedure and the harness report, returns a revised procedure
  runnable  procedure loads and answers >= 95% of fresh emails without an exception
  fresh     exact accuracy on the 2,000 fresh emails of bench2.evaluate (same as v6-v10)

Decision (pre-registered in PREREG_X1_draft.md §3): a model is usable for X1 if stage A is runnable in at least
50% of samples. Stage B gain is reported, not gated: it is the untrained baseline U for X1.

Output: results/x1_smoke_<model>.json and a summary table on stdout.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

POLICIES = ["Q0", "Q1", "Q2", "Q3", "Q4"]
DEFAULT_MODELS = ["mlx-community/Qwen2.5-Coder-1.5B-Instruct-4bit", "mlx-community/Qwen2.5-Coder-7B-Instruct-4bit"]
GRADE_TIMEOUT = 600

SYSTEM = ("You are an expert Python engineer. You write complete, runnable Python files. "
          "Reply with exactly one ```python code block containing the whole file and nothing else.")


# --------------------------------------------------------------------------- sandbox and prompts

def build_sandbox(policy: str, root: Path) -> Path:
    from bench2 import export
    sb = root / f"{policy}_H25"
    export(policy, sb, 25, 0)
    return sb


def prompt_write(sb: Path) -> str:
    return (f"{(sb / 'README.md').read_text()}\n\n"
            f"## tools.py\n```python\n{(sb / 'tools.py').read_text()}\n```\n\n"
            f"## histories.jsonl\n```\n{(sb / 'histories.jsonl').read_text()}\n```\n\n"
            "Write `procedure.py` now. It must define `respond(request: dict, tools) -> dict` and use only the "
            "standard library and the `tools` argument. Reply with the complete file in one ```python block.")


def prompt_edit(sb: Path, src: str, report: str) -> str:
    return (prompt_write(sb).rsplit("Write `procedure.py` now.", 1)[0]
            + f"## Your current procedure.py\n```python\n{src}\n```\n\n"
            + f"## Output of `python3 harness.py procedure.py`\n```\n{report}\n```\n\n"
            + "Revise `procedure.py` to agree with the operators more often, without copying their mistakes. "
              "Reply with the complete revised file in one ```python block.")


def extract_code(text: str) -> str:
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
    if blocks:
        return max(blocks, key=len)
    return text


def harness_report(sb: Path, src: str) -> str:
    (sb / "procedure.py").write_text(src)
    try:
        r = subprocess.run([sys.executable, "harness.py", "procedure.py"], cwd=sb, capture_output=True, text=True,
                           timeout=GRADE_TIMEOUT)
        out = (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        out = "harness timed out"
    return out[-6000:]


# --------------------------------------------------------------------------- grading (in a subprocess)

def grade_worker(policy: str, path: str) -> None:
    import v9_build as V9
    from bench import grade
    try:
        mod = V9.load_src(Path(path).read_text(), "cand")
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"loads": False, "error": repr(e)[:200]}))
        return
    fr = V9.fresh(policy)
    outs = V9.run(mod, [q for q, _ in fr], V9.tools_for(policy))
    errs = sum(1 for o in outs if str(o.get("outcome", "")).startswith("ERROR"))
    acc = sum(grade(o, g)[0] for o, (_, g) in zip(outs, fr)) / len(fr)
    print(json.dumps({"loads": True, "error_rate": errs / len(fr), "fresh": acc}))


def grade(policy: str, src: str) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(src)
    try:
        r = subprocess.run([sys.executable, __file__, "--grade", policy, f.name], capture_output=True, text=True,
                           timeout=GRADE_TIMEOUT, cwd=HERE)
        line = (r.stdout.strip().splitlines() or ["{}"])[-1]
        g = json.loads(line) if line.startswith("{") else {"loads": False, "error": r.stderr[-300:]}
    except subprocess.TimeoutExpired:
        g = {"loads": True, "error": "timeout", "error_rate": 1.0, "fresh": 0.0}
    finally:
        os.unlink(f.name)
    g["runnable"] = bool(g.get("loads")) and g.get("error_rate", 1.0) <= 0.05
    g.setdefault("fresh", 0.0)
    return g


# --------------------------------------------------------------------------- backends

class Reference:
    name = "reference"

    def __call__(self, user: str, seed: int) -> str:
        import v9_build as V9
        pol = re.search(r"\[\[policy=(Q\d)\]\]", user).group(1)
        return "```python\n" + V9.render(V9.POL[pol]) + "\n```"


class MLX:
    def __init__(self, model_id: str, max_tokens: int, temp: float):
        from mlx_lm import load
        self.name = model_id
        self.model, self.tok = load(model_id)
        self.max_tokens, self.temp = max_tokens, temp

    def __call__(self, user: str, seed: int) -> str:
        import mlx.core as mx
        from mlx_lm import generate
        mx.random.seed(seed)
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
        prompt = self.tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)
        try:
            from mlx_lm.sample_utils import make_sampler
            return generate(self.model, self.tok, prompt=prompt, max_tokens=self.max_tokens,
                            sampler=make_sampler(temp=self.temp))
        except ImportError:
            return generate(self.model, self.tok, prompt=prompt, max_tokens=self.max_tokens, temp=self.temp)


# --------------------------------------------------------------------------- main

def run_model(gen, policies, samples, out_dir: Path) -> dict:
    rows = []
    with tempfile.TemporaryDirectory() as td:
        for pol in policies:
            sb = build_sandbox(pol, Path(td))
            for s in range(samples):
                seed = 1000 * int(pol[1:]) + s
                t0 = time.time()
                user = prompt_write(sb) + (f"\n[[policy={pol}]]" if gen.name == "reference" else "")
                a_src = extract_code(gen(user, seed))
                a = grade(pol, a_src)
                t1 = time.time()
                report = harness_report(sb, a_src)
                user_b = prompt_edit(sb, a_src, report) + (f"\n[[policy={pol}]]" if gen.name == "reference" else "")
                b_src = extract_code(gen(user_b, seed + 500))
                b = grade(pol, b_src)
                row = {"policy": pol, "sample": s, "A": a, "B": b, "gain_B_minus_A": round(100 * (b["fresh"] - a["fresh"]), 2),
                       "seconds": {"A": round(t1 - t0, 1), "B": round(time.time() - t1, 1)},
                       "chars": {"A": len(a_src), "B": len(b_src)}}
                rows.append(row)
                (out_dir / "x1_smoke_src").mkdir(exist_ok=True)
                tag = re.sub(r"[^A-Za-z0-9._-]", "_", gen.name)
                (out_dir / "x1_smoke_src" / f"{tag}_{pol}_s{s}_A.py").write_text(a_src)
                (out_dir / "x1_smoke_src" / f"{tag}_{pol}_s{s}_B.py").write_text(b_src)
                print(f"{gen.name} {pol} s{s}: A runnable={a['runnable']} fresh={a['fresh']:.3f} | "
                      f"B runnable={b['runnable']} fresh={b['fresh']:.3f} ({row['seconds']})", flush=True)
    n = len(rows)
    summ = {
        "model": gen.name, "samples": n,
        "A_runnable_rate": sum(r["A"]["runnable"] for r in rows) / n,
        "B_runnable_rate": sum(r["B"]["runnable"] for r in rows) / n,
        "A_mean_fresh": sum(r["A"]["fresh"] for r in rows) / n,
        "B_mean_fresh": sum(r["B"]["fresh"] for r in rows) / n,
        "mean_gain_pts": sum(r["gain_B_minus_A"] for r in rows) / n,
        "edits_that_helped": sum(r["gain_B_minus_A"] > 0 for r in rows),
        "edits_that_hurt": sum(r["gain_B_minus_A"] < 0 for r in rows),
    }
    summ["usable_for_X1"] = summ["A_runnable_rate"] >= 0.5
    return {"summary": summ, "rows": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--grade", nargs=2, metavar=("POLICY", "PATH"))
    ap.add_argument("--backend", choices=["mlx", "reference"], default="mlx")
    ap.add_argument("--model", action="append")
    ap.add_argument("--policies", default=",".join(POLICIES))
    ap.add_argument("--samples", type=int, default=4)
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--temp", type=float, default=0.7)
    a = ap.parse_args()
    if a.grade:
        grade_worker(*a.grade)
        return
    out_dir = HERE / "results"
    pols = a.policies.split(",")
    gens = [Reference()] if a.backend == "reference" else None
    results = []
    for m in (["reference"] if gens else (a.model or DEFAULT_MODELS)):
        gen = gens[0] if gens else MLX(m, a.max_tokens, a.temp)
        res = run_model(gen, pols, a.samples, out_dir)
        tag = re.sub(r"[^A-Za-z0-9._-]", "_", gen.name)
        (out_dir / f"x1_smoke_{tag}.json").write_text(json.dumps(res, indent=1))
        results.append(res["summary"])
        del gen
    print("\n| model | A runnable | A fresh | B runnable | B fresh | mean gain (pts) | helped/hurt | usable for X1 |")
    print("|---|---|---|---|---|---|---|---|")
    for s in results:
        print(f"| {s['model']} | {s['A_runnable_rate']:.2f} | {s['A_mean_fresh']:.3f} | {s['B_runnable_rate']:.2f} | "
              f"{s['B_mean_fresh']:.3f} | {s['mean_gain_pts']:+.1f} | {s['edits_that_helped']}/{s['edits_that_hurt']} | "
              f"{'YES' if s['usable_for_X1'] else 'NO'} |")


if __name__ == "__main__":
    main()
