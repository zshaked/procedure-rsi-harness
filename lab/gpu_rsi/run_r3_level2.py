#!/usr/bin/env python3
"""Stage R3 — Cross-Domain Level-2 Sound-Verifier Synthesis at 27B-32B Scale.

Meta-trains on `TRAIN_30` `reconciliation + data_pipeline` (n=20 tasks), synthesizes
candidate executable invariant checkers, gates them strictly through:
  1. `lab/sagemaker/level2_verifier_synth.py` AST safety & zero-leakage sandbox gate, AND
  2. Strict `0.0%`-FN soundness gate across all 20 meta-train reference solutions.

Evaluates cross-domain transfer on UNSEEN `algorithmic` held-out tasks (`TEST_30` algorithmic,
n=10, strictly disjoint domain & tasks) comparing 3 arms:
  1. `l2_prose_meta`:       Meta-learned prose rules overfit to reconciliation/data_pipeline
  2. `l2_unsound_verifier`: Executable checker WITHOUT the 0.0%-FN soundness gate (causes FN)
  3. `l2_sound_verifier`:   Promoted 0.0%-FN sound executable checkers + MBR execution consensus

If `$LAB_RUNS_DIR/appworld/runs.jsonl` exists from G0-G3, ALSO runs
`lab/sagemaker/level2_verifier_synth.py` over those AppWorld traces and includes the
sanitized audit counts (zero trace text or code).
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

GPU_RSI_DIR = Path(__file__).resolve().parent
LAB_DIR = GPU_RSI_DIR.parent
SAGEMAKER_DIR = LAB_DIR / "sagemaker"
for _p in (str(GPU_RSI_DIR), str(SAGEMAKER_DIR), str(LAB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, str(LAB_DIR))
        sys.path.insert(0, str(SAGEMAKER_DIR))
        sys.path.insert(0, str(GPU_RSI_DIR))

import level2_verifier_synth as L2  # noqa: E402
from sound_harness import (  # noqa: E402
    ArmRunResult,
    MockPodClient,
    PodLLMClient,
    SoundCheckResult,
    VLLMClient,
    arm_result_from_checkpoint_row,
    arm_result_to_checkpoint_row,
    compute_pairwise_vs_focal,
    default_no_think,
    extract_python_code,
    run_prose_guardrails_arm,
    run_sound_checks,
    run_sound_exec_mbr_arm,
    run_strict_preflight,
    summarize_arm_results,
)
from tasks_bundle import TEST_30, TRAIN_30, BenchmarkTask  # noqa: E402

# Domain-overfit prose meta-rules distilled from reconciliation + data_pipeline (deliberately biased)
META_OVERFIT_PROSE_RULES = """# Meta-Learned Domain Guardrails (from Reconciliation & Data Pipeline Meta-Train)
1. Always round monetary/statistical float outputs to 2 decimal places (`round(val, 2)`) and return a summary dict with `flagged` and `totals` keys.
2. Always sort ledger records by ISO date strings (`"YYYY-MM-DD"`) and flag duplicate IDs before computing running balances.
3. Always impute missing numeric fields with column medians and check for `NaN`/`None` rows in tabular dicts.
4. Preserve input lists/dicts without mutation and check boundary inclusivity.
"""

# Built-in + LLM-synthesizable Level-2 code-level candidate verifiers
# Signature expected by sandbox: `def check(trace: dict) -> list[str]`
# where `trace` carries `{"code": str, "function_name": str, "category": str, "sound": dict}`.
BUILTIN_CODE_VERIFIER_CANDIDATES: list[L2.CandidateChecker] = [
    L2.CandidateChecker(
        name="sound_ast_no_bare_except_pass",
        origin="l2_library",
        description="Flags silent `except: pass` blocks that swallow bugs without handling.",
        source='''
import ast

def check(trace):
    code = str(trace.get("code") or "")
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return ["syntax_error"]
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                return ["bare_except_pass"]
    return []
''',
    ),
    L2.CandidateChecker(
        name="sound_ast_no_mutable_defaults",
        origin="l2_library",
        description="Flags mutable default arguments (`def f(x=[])` or `def f(x={})`) causing state leakage.",
        source='''
import ast

def check(trace):
    code = str(trace.get("code") or "")
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return ["syntax_error"]
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defaults = list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]
            for d in defaults:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    return [f"mutable_default_arg:{node.name}"]
    return []
''',
    ),
    L2.CandidateChecker(
        name="sound_no_todo_or_pass_only_fn",
        origin="l2_library",
        description="Flags stub functions whose body is only `pass`, `...`, or `return None`.",
        source='''
import ast

def check(trace):
    code = str(trace.get("code") or "")
    fn_name = str(trace.get("function_name") or "")
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return ["syntax_error"]
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and (not fn_name or node.name == fn_name):
            body = [b for b in node.body if not (isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant) and isinstance(b.value.value, str))]
            if len(body) == 1:
                st = body[0]
                if isinstance(st, ast.Pass):
                    return ["stub_pass_body"]
                if isinstance(st, ast.Return) and isinstance(st.value, ast.Constant) and st.value.value is None:
                    return ["stub_return_none"]
    return []
''',
    ),
    # Deliberately domain-overfit UNSOUND candidate (triggers FNs on algorithmic tasks!)
    L2.CandidateChecker(
        name="unsound_overfit_recon_round2_dict",
        origin="l2_unfiltered_overfit",
        description="Overfit reconciliation checker demanding `round(..., 2)` and dict return in every function.",
        source='''
def check(trace):
    code = str(trace.get("code") or "")
    errs = []
    if "round(" not in code:
        errs.append("missing_financial_round_2")
    if "flagged" not in code and "totals" not in code:
        errs.append("missing_reconciliation_schema")
    return errs
''',
    ),
]


def _make_code_trace(
    task: BenchmarkTask, code: str, *, passed: bool, sound_eval: SoundCheckResult | None = None
) -> dict[str, Any]:
    return {
        "trace_id": f"{task.task_id}_{'pass' if passed else 'fail'}",
        "domain": task.category,
        "task": task.task_id,
        "function_name": task.function_name,
        "passed": passed,
        "completed": True,
        "code": code,
        "steps": [{"step": 1, "code": code, "output": "ok" if passed else "AssertionError", "has_error": not passed}],
        "deliverables": {f"{task.function_name}.py": code},
        "final_answer": "",
        "error": None if passed else "defect",
        "sound": {
            "all_sound_passed": sound_eval.all_sound_passed if sound_eval else passed,
            "non_mutation_ok": sound_eval.non_mutation_ok if sound_eval else passed,
            "idempotency_ok": sound_eval.idempotency_ok if sound_eval else passed,
        },
    }


def _synthesize_llm_candidates(
    client: PodLLMClient,
    model: str,
    meta_train_tasks: list[BenchmarkTask],
) -> list[L2.CandidateChecker]:
    """Ask the 27B-32B model to propose 2 pure-Python AST invariant checkers from meta-train metadata."""
    cats = sorted({t.category for t in meta_train_tasks})
    prompt = (
        "SYNTHESIZE_LEVEL2_CHECKERS\n"
        f"You are a Level-2 verifier synthesizer meta-training on domains {cats}.\n"
        "Write ONE pure-Python static AST invariant checker `def check(trace):` that accepts "
        "`trace` (a dict with `'code'` string and `'function_name'` string) and returns a list of "
        "defect strings (empty list `[]` if valid).\n"
        "Rules:\n"
        "- MUST have 0% false negatives across ALL valid Python functions in ANY domain.\n"
        "- Allowed imports ONLY: `ast`, `re`, `json`, `math`, `collections`.\n"
        "- Return ONLY a single ```python ... ``` block containing `def check(trace):`."
    )
    gen = client.generate(
        model=model,
        prompt=prompt,
        system="You synthesize strictly 0%-false-negative Python AST invariant checkers.",
        temperature=0.2,
        seed=701,
        max_tokens=768,
    )
    code = extract_python_code(gen.raw_text)
    if not code or "def check(" not in code:
        return []
    return [
        L2.CandidateChecker(
            name="llm_synthesized_checker_0",
            origin="llm_synthesized",
            description="LLM-proposed Level-2 executable invariant checker.",
            source=code,
        )
    ]


def _build_meta_train_bank(meta_train_tasks: list[BenchmarkTask]) -> list[dict[str, Any]]:
    """Build pass + fail trace bank on `reconciliation + data_pipeline` (n=20) for 0%-FN gating."""
    bank: list[dict[str, Any]] = []
    for t in meta_train_tasks:
        # Verified passing trace (reference solution -> MUST have 0 FN)
        bank.append(_make_code_trace(t, t.reference_solution, passed=True))
        # Synthetic known-defective traces (stub, bare except pass, mutable default)
        stub = f"def {t.function_name}(*args, **kwargs):\n    return None\n"
        bank.append(_make_code_trace(t, stub, passed=False))
        mut_def = f"def {t.function_name}(items=[], cache={{}}):\n    try:\n        return items\n    except:\n        pass\n"
        bank.append(_make_code_trace(t, mut_def, passed=False))
    return bank


def _compose_checker_fn(
    checkers: list[L2.CandidateChecker],
) -> Callable[[str, BenchmarkTask, SoundCheckResult], list[str]]:
    compiled: list[tuple[str, Callable[[dict[str, Any]], list[str]]]] = []
    for c in checkers:
        try:
            fn = L2.compile_sandboxed_checker(c.source, candidate_name=c.name)
            compiled.append((c.name, fn))
        except Exception:
            continue

    def _run(code: str, task: BenchmarkTask, se: SoundCheckResult) -> list[str]:
        trace = _make_code_trace(task, code, passed=se.all_sound_passed, sound_eval=se)
        errs: list[str] = []
        for cname, fn in compiled:
            try:
                res = fn(dict(trace))
                if res:
                    errs.extend(f"{cname}:{e}" for e in (res if isinstance(res, list) else [str(res)]))
            except Exception:
                errs.append(f"{cname}:crash")
        return errs

    return _run


def _audit_appworld_traces_if_present(runs_dir: Path) -> dict[str, Any] | None:
    """If Claude's G0-G3 wrote `$LAB_RUNS_DIR/appworld/runs.jsonl`, run L2 verifier synthesis over it."""
    aw_runs = runs_dir / "appworld" / "runs.jsonl"
    if not aw_runs.is_file():
        return None
    raw_rows: list[dict[str, Any]] = []
    for ln in aw_runs.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
            if obj.get("completed") and obj.get("score") is not None:
                raw_rows.append(obj)
        except json.JSONDecodeError:
            continue
    if len(raw_rows) < 4:
        return {"status": "skipped_too_few_traces", "n_rows_seen": len(raw_rows)}

    # Keep runtime fast if G2 has 300+ rows by evaluating up to 200 stratified rows
    bank_rows = raw_rows[:200]
    rep = L2.synthesize_and_rank(list(L2.STARTER_CHECKERS), bank_rows)
    return {
        "status": "completed",
        "bank_summary": rep["bank_summary"],
        "n_candidates": rep["n_candidates"],
        "n_promoted": rep["n_promoted"],
        "n_rejected": rep["n_rejected"],
        "promoted_summary": [
            {
                "name": v["name"],
                "false_negatives": v["false_negatives"],
                "defect_catch_rate": v["defect_catch_rate"],
                "macro_domain_catch_rate": v["macro_domain_catch_rate"],
            }
            for v in rep["promoted_verifiers"]
        ],
    }


def _load_ckpt(path: Path) -> dict[str, ArmRunResult]:
    done: dict[str, ArmRunResult] = {}
    if not path.is_file():
        return done
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.strip():
            try:
                r = arm_result_from_checkpoint_row(json.loads(ln))
                done[r.task_id] = r
            except Exception:
                pass
    return done


def _append_ckpt(path: Path, res: ArmRunResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(arm_result_to_checkpoint_row(res), ensure_ascii=True) + "\n")


def run_r3(
    *,
    runs_dir: Path,
    model: str,
    mock: bool = False,
    port: int = 8766,
    base_url: str | None = None,
    no_think: bool = True,
    max_transfer_tasks: int = 10,
    max_tokens: int = 1536,
    reset: bool = False,
    n_bootstrap: int = 10000,
    verbose: bool = True,
) -> dict[str, Any]:
    """Run Stage R3 cross-domain Level-2 sound-verifier synthesis & transfer evaluation."""
    t0 = time.perf_counter()
    run_strict_preflight(check_train=True, check_test=True)

    meta_train_tasks = [t for t in TRAIN_30 if t.category in ("reconciliation", "data_pipeline")]
    unseen_algo_tasks = [t for t in TEST_30 if t.category == "algorithmic"][:max_transfer_tasks]

    client: PodLLMClient
    if mock:
        client = MockPodClient(list(TRAIN_30) + list(TEST_30))
    else:
        client = VLLMClient(base_url=base_url, port=port, default_model=model, no_think=no_think)

    # 1. Meta-train: synthesize + gate candidate checkers at STRICT 0.0% FN on n=20 recon+data_pipeline
    bank = _build_meta_train_bank(meta_train_tasks)
    llm_cands = _synthesize_llm_candidates(client, model, meta_train_tasks)
    all_cands = list(BUILTIN_CODE_VERIFIER_CANDIDATES) + llm_cands
    synth_report = L2.synthesize_and_rank(all_cands, bank)

    promoted_names = {v["name"] for v in synth_report["promoted_verifiers"]}
    promoted_checkers = [c for c in all_cands if c.name in promoted_names]
    unsound_checkers = [c for c in all_cands if c.name == "unsound_overfit_recon_round2_dict"]

    # Measure false-negative rate of BOTH verifier sets on unseen algorithmic reference solutions (audit)
    sound_fn_fn = _compose_checker_fn(promoted_checkers)
    unsound_fn_fn = _compose_checker_fn(unsound_checkers)
    sound_algo_fn = 0
    unsound_algo_fn = 0
    for t in unseen_algo_tasks:
        se = run_sound_checks(t.reference_solution, t, timeout_s=5.0)
        if sound_fn_fn(t.reference_solution, t, se):
            sound_algo_fn += 1
        if unsound_fn_fn(t.reference_solution, t, se):
            unsound_algo_fn += 1

    # 2. Evaluate 3 transfer arms on unseen algorithmic tasks (n=10)
    r3_dir = runs_dir / "rsi_pod" / "r3"
    r3_dir.mkdir(parents=True, exist_ok=True)
    results_by_arm: dict[str, list[ArmRunResult]] = {}

    for arm_name in ("l2_prose_meta", "l2_unsound_verifier", "l2_sound_verifier"):
        ckpt = r3_dir / f"{arm_name}.jsonl"
        if reset and ckpt.is_file():
            ckpt.unlink()
        done = _load_ckpt(ckpt)
        rows: list[ArmRunResult] = []
        for idx, task in enumerate(unseen_algo_tasks, start=1):
            if task.task_id in done:
                res = done[task.task_id]
            else:
                if arm_name == "l2_prose_meta":
                    res = run_prose_guardrails_arm(
                        client,
                        task,
                        model=model,
                        arm_name=arm_name,
                        temperature=0.0,
                        max_tokens=max_tokens,
                        guardrails_text=META_OVERFIT_PROSE_RULES,
                    )
                elif arm_name == "l2_unsound_verifier":
                    res, _ = run_sound_exec_mbr_arm(
                        client,
                        task,
                        model=model,
                        initial_samples=2,
                        max_repair_calls=2,
                        arm_name=arm_name,
                        max_tokens=max_tokens,
                        extra_check_fn=unsound_fn_fn,
                    )
                else:
                    res, _ = run_sound_exec_mbr_arm(
                        client,
                        task,
                        model=model,
                        initial_samples=2,
                        max_repair_calls=2,
                        arm_name=arm_name,
                        max_tokens=max_tokens,
                        extra_check_fn=sound_fn_fn,
                    )
                _append_ckpt(ckpt, res)
            rows.append(res)
            if verbose:
                tag = "PASS" if res.hidden_passed else "FAIL"
                print(
                    f"[R3:{arm_name}] {idx:02d}/{len(unseen_algo_tasks)} {task.task_id} -> {tag} "
                    f"({res.hidden_passed_count}/{res.hidden_total_count})",
                    flush=True,
                )
        results_by_arm[arm_name] = rows

    # 3. Optional AppWorld trace audit if Claude's G0-G3 runs exist
    aw_audit = _audit_appworld_traces_if_present(runs_dir)

    summary = {
        "stage": "R3_level2_sound_verifier_synthesis",
        "mode": "mock" if mock else "live",
        "model": model,
        "elapsed_secs": round(time.perf_counter() - t0, 2),
        "meta_train": {
            "domains": ["reconciliation", "data_pipeline"],
            "n_tasks": len(meta_train_tasks),
            "n_candidates_screened": synth_report["n_candidates"],
            "n_promoted_zero_fn": synth_report["n_promoted"],
            "n_rejected": synth_report["n_rejected"],
            "promoted_checkers": [
                {
                    "name": v["name"],
                    "false_negatives": v["false_negatives"],
                    "defect_catch_rate": v["defect_catch_rate"],
                }
                for v in synth_report["promoted_verifiers"]
            ],
            "rejected_checkers": [
                {
                    "name": v["name"],
                    "rejection_reason": v["rejection_reason"],
                    "false_negatives": v["false_negatives"],
                }
                for v in synth_report["rejected_verifiers"]
            ],
        },
        "unseen_domain_transfer": {
            "domain": "algorithmic",
            "n_tasks": len(unseen_algo_tasks),
            "sound_verifier_fn_on_unseen_refs": sound_algo_fn,
            "unsound_verifier_fn_on_unseen_refs": unsound_algo_fn,
            "arms": {arm: summarize_arm_results(rows) for arm, rows in results_by_arm.items()},
            "pairwise_vs_l2_sound_verifier": compute_pairwise_vs_focal(
                results_by_arm, focal_arm="l2_sound_verifier", n_resamples=n_bootstrap
            ),
        },
        "appworld_g0_g3_verifier_audit": aw_audit,
    }

    out_path = runs_dir / "rsi_pod" / "r3_summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", default=os.environ.get("LAB_RUNS_DIR", str(Path.home() / "lab_runs")))
    ap.add_argument("--model", default=os.environ.get("SERVED_NAME", "qwen3-rsi"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8766")))
    ap.add_argument("--base-url", default=os.environ.get("LAB_PROXY_URL", ""))
    ap.add_argument("--max-transfer-tasks", type=int, default=10)
    ap.add_argument("--max-tokens", type=int, default=1536)
    ap.add_argument("--no-think", dest="no_think", action="store_true", default=default_no_think())
    ap.add_argument("--think", dest="no_think", action="store_false")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    summary = run_r3(
        runs_dir=Path(a.runs_dir).expanduser(),
        model=a.model,
        mock=a.mock,
        port=a.port,
        base_url=a.base_url or None,
        no_think=a.no_think,
        max_transfer_tasks=a.max_transfer_tasks,
        max_tokens=a.max_tokens,
        reset=a.reset,
        n_bootstrap=2000 if a.mock else 10000,
        verbose=not a.quiet,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
