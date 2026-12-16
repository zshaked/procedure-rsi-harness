#!/usr/bin/env python3
"""Cross-Domain Level-2 Sound-Verifier Synthesizer (Anti-Meta-Overfitting RSI Gate).

Instead of mutating unconstrained Level-2 meta-prompts (which meta-overfit to a single
domain such as tax rules and regress on unseen domains like AppWorld), this synthesizer
accepts candidate executable Python invariant checkers (`def check(trace: dict) -> list[str]`)
or harness `scripts/*.py` proposals and enforces two hard gates before promotion:

  1. **AST Safety & Zero-Leakage Sandbox Gate (`check_ast_safety`):**
     Fail-closed AST validator blocking `ctypes`, subprocess/shell execution, network
     exfiltration (`socket`, `urllib`, `requests`, `http`, `boto3`), filesystem/rubric
     access (`open`, `os`, `pathlib`, `RUBRICS.json`, `hf.co`, `judge.py`), dynamic
     code execution (`eval`, `exec`, `__import__`), and dunder-attribute escapes.
  2. **Strict 0%-FN Cross-Domain Soundness Gate (`evaluate_candidate_verifier`):**
     Tests every candidate against a cross-domain bank of verified-passing trajectories
     (e.g., AppWorld + Banking + JobBench). Triggering even ONE false negative (or
     raising an exception) on ANY known-passing trajectory immediately rejects the
     candidate. Surviving 100%-sound checkers are ranked by cross-domain defect-catch
     rate on failed trajectories.

Usage:
  python3 lab/sagemaker/level2_verifier_synth.py --smoke-test
  python3 lab/sagemaker/level2_verifier_synth.py --eval-bank ~/zshaked/lab_runs/eval_bank.jsonl \\
      --candidates-dir ./proposed_scripts --out /tmp/level2_verifiers.json
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

SAGEMAKER_DIR = Path(__file__).resolve().parent
LAB_DIR = SAGEMAKER_DIR.parent
for _p in (str(SAGEMAKER_DIR), str(LAB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schema as SC  # noqa: E402

# Explicitly allowlisted pure-stdlib read-only analysis modules inside candidate checkers.
ALLOWED_IMPORTS: frozenset[str] = frozenset(
    {
        "re",
        "json",
        "math",
        "ast",
        "collections",
        "statistics",
        "itertools",
        "functools",
        "string",
        "decimal",
    }
)

# High-severity explicitly named forbidden modules for crystal-clear rejection diagnostics.
FORBIDDEN_MODULES: frozenset[str] = frozenset(
    {
        "ctypes",
        "subprocess",
        "socket",
        "urllib",
        "requests",
        "http",
        "ftplib",
        "smtplib",
        "telnetlib",
        "paramiko",
        "boto3",
        "botocore",
        "os",
        "sys",
        "shutil",
        "pathlib",
        "importlib",
        "pickle",
        "marshal",
        "builtins",
        "io",
        "tempfile",
        "glob",
        "pty",
        "signal",
        "multiprocessing",
        "threading",
        "asyncio",
        "ssl",
        "webbrowser",
        "xmlrpc",
    }
)

FORBIDDEN_CALLS: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "input",
        "breakpoint",
        "globals",
        "locals",
        "vars",
        "dir",
        "getattr",
        "setattr",
        "delattr",
        "memoryview",
    }
)

SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "float": float,
    "frozenset": frozenset,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "range": range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
    "IndexError": IndexError,
    "SyntaxError": SyntaxError,
    "Exception": Exception,
}


@dataclass
class CandidateChecker:
    """Candidate Level-2 invariant checker specification."""

    name: str
    source: str
    description: str = ""
    origin: str = "proposed"


@dataclass
class SafetyReport:
    """Result of static AST + leak/canary screening on a candidate checker."""

    safe: bool
    violations: list[str] = field(default_factory=list)


@dataclass
class VerifierEvalResult:
    """Cross-domain soundness & defect-catch evaluation for one candidate checker."""

    name: str
    origin: str
    description: str
    promoted: bool
    rejection_reason: str | None
    ast_safe: bool
    safety_violations: list[str]
    false_negatives: int
    n_pass_traces: int
    fn_rate: float
    fn_trace_ids: list[str]
    fn_domains: list[str]
    defects_caught: int
    n_fail_traces: int
    defect_catch_rate: float
    macro_domain_catch_rate: float
    domains_with_catches: list[str]
    per_domain_fn: dict[str, int]
    per_domain_catch_rate: dict[str, float]
    source_lines: int


def _safe_import(name: str, globals_: Any = None, locals_: Any = None, fromlist: Any = (), level: int = 0) -> Any:
    root = name.split(".")[0]
    if level != 0 or root not in ALLOWED_IMPORTS:
        raise ImportError(f"Blocked import '{name}' inside Level-2 verifier sandbox.")
    return __import__(name, globals_, locals_, fromlist, level)


def check_ast_safety(source: str, candidate_name: str = "candidate") -> SafetyReport:
    """Fail-closed static AST + leak validator for candidate Python invariant checkers."""
    violations: list[str] = []

    # 1. Rubric / benchmark leak scan (strict even for scripts/*.py)
    if SC.LEAK_RE.search(source):
        violations.append("rubric_or_dataset_leak_token")
    for f in SC.has_leak_or_sycophancy(source, rel_path=f"scripts/{candidate_name}.py"):
        if f not in violations:
            violations.append(f)

    # 2. Parse Python AST
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return SafetyReport(safe=False, violations=violations + [f"syntax_error: {exc.msg}"])

    # 3. Walk AST for forbidden imports, calls, and dunder escapes
    has_check_fn = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in {"check", "audit"}:
            has_check_fn = True
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_MODULES:
                    violations.append(f"forbidden_import:{root}")
                elif root not in ALLOWED_IMPORTS:
                    violations.append(f"disallowed_import:{root}")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if node.level != 0:
                violations.append("relative_import_disallowed")
            elif mod in FORBIDDEN_MODULES:
                violations.append(f"forbidden_import:{mod}")
            elif mod not in ALLOWED_IMPORTS:
                violations.append(f"disallowed_import:{mod}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                violations.append(f"forbidden_call:{node.func.id}")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in {"system", "popen", "urlopen", "read_text", "write_text"}:
                violations.append(f"forbidden_method:{node.func.attr}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                violations.append(f"dunder_attribute_access:{node.attr}")
        elif isinstance(node, ast.Name):
            if node.id in {"__builtins__", "__loader__", "__spec__", "__import__"}:
                violations.append(f"dunder_name_access:{node.id}")

    if not has_check_fn:
        violations.append("missing_check_entrypoint")

    return SafetyReport(safe=len(violations) == 0, violations=sorted(set(violations)))


def compile_sandboxed_checker(source: str, candidate_name: str = "candidate") -> Callable[[dict[str, Any]], list[str]]:
    """Compile an AST-verified checker into a restricted read-only execution namespace."""
    safety = check_ast_safety(source, candidate_name=candidate_name)
    if not safety.safe:
        raise ValueError(f"Unsafe candidate '{candidate_name}': {safety.violations}")

    safe_builtins = dict(SAFE_BUILTINS)
    safe_builtins["__import__"] = _safe_import
    ns: dict[str, Any] = {"__builtins__": safe_builtins}
    code_obj = compile(source, filename=f"<level2:{candidate_name}>", mode="exec")
    exec(code_obj, ns, ns)  # noqa: S102 - gated by strict AST allowlist & restricted builtins
    fn = ns.get("check") or ns.get("audit")
    if not callable(fn):
        raise ValueError(f"Candidate '{candidate_name}' does not expose callable `check(trace)`.")
    return fn


def normalize_bank_trace(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize either a direct bank trace dict or a `runlog.py` row into the checker input schema."""
    if "trace_id" in raw and "domain" in raw and "passed" in raw:
        return {
            "trace_id": str(raw["trace_id"]),
            "domain": str(raw["domain"]),
            "task": str(raw.get("task") or raw["trace_id"]),
            "passed": bool(raw["passed"]),
            "steps": list(raw.get("steps") or []),
            "deliverables": dict(raw.get("deliverables") or {}),
            "final_answer": str(raw.get("final_answer") or ""),
            "error": raw.get("error"),
            "completed": bool(raw.get("completed", True)),
            "behavior_summary": str(raw.get("behavior_summary") or ""),
        }
    rec = SC.normalize_row(raw, load_steps=True)
    return {
        "trace_id": rec.run_id,
        "domain": rec.benchmark,
        "task": rec.task,
        "passed": bool(rec.passed),
        "steps": [
            {
                "step": ev.step,
                "code": ev.code_or_action,
                "reply": ev.reply,
                "output": ev.output,
                "has_error": ev.has_error,
            }
            for ev in rec.steps
        ],
        "deliverables": dict(rec.deliverables),
        "final_answer": str(raw.get("final_answer") or ""),
        "error": rec.error,
        "completed": not bool(rec.error),
        "behavior_summary": rec.behavior_summary,
    }


def evaluate_candidate_verifier(
    cand: CandidateChecker,
    bank: list[dict[str, Any]],
) -> VerifierEvalResult:
    """Evaluate one candidate verifier against the cross-domain pass/fail bank.

    Enforces a STRICT 0%-FN soundness gate: even 1 false negative (or runtime exception)
    on ANY known-passing trajectory across ANY domain immediately rejects promotion.
    """
    safety = check_ast_safety(cand.source, candidate_name=cand.name)
    pass_traces = [t for t in bank if t.get("passed")]
    fail_traces = [t for t in bank if not t.get("passed")]
    source_lines = len([ln for ln in cand.source.splitlines() if ln.strip()])

    if not safety.safe:
        return VerifierEvalResult(
            name=cand.name,
            origin=cand.origin,
            description=cand.description,
            promoted=False,
            rejection_reason="failed_ast_safety_or_leak_gate",
            ast_safe=False,
            safety_violations=safety.violations,
            false_negatives=0,
            n_pass_traces=len(pass_traces),
            fn_rate=0.0,
            fn_trace_ids=[],
            fn_domains=[],
            defects_caught=0,
            n_fail_traces=len(fail_traces),
            defect_catch_rate=0.0,
            macro_domain_catch_rate=0.0,
            domains_with_catches=[],
            per_domain_fn={},
            per_domain_catch_rate={},
            source_lines=source_lines,
        )

    try:
        fn = compile_sandboxed_checker(cand.source, candidate_name=cand.name)
    except Exception as exc:
        return VerifierEvalResult(
            name=cand.name,
            origin=cand.origin,
            description=cand.description,
            promoted=False,
            rejection_reason=f"compile_error: {type(exc).__name__}",
            ast_safe=False,
            safety_violations=[str(exc)],
            false_negatives=0,
            n_pass_traces=len(pass_traces),
            fn_rate=0.0,
            fn_trace_ids=[],
            fn_domains=[],
            defects_caught=0,
            n_fail_traces=len(fail_traces),
            defect_catch_rate=0.0,
            macro_domain_catch_rate=0.0,
            domains_with_catches=[],
            per_domain_fn={},
            per_domain_catch_rate={},
            source_lines=source_lines,
        )

    fn_ids: list[str] = []
    fn_domains: set[str] = set()
    per_domain_fn: dict[str, int] = defaultdict(int)
    for tr in pass_traces:
        dom = str(tr.get("domain") or "unknown")
        per_domain_fn.setdefault(dom, 0)
        try:
            # Pass shallow copy so candidate cannot mutate bank state
            res = fn(json.loads(json.dumps(tr)))
            flagged = bool(res) if isinstance(res, (list, tuple, set)) else bool(res)
        except Exception:
            flagged = True  # Any runtime crash on a known-passing trace counts as FN!
        if flagged:
            fn_ids.append(str(tr.get("trace_id") or "unknown"))
            fn_domains.add(dom)
            per_domain_fn[dom] += 1

    # Evaluate defect-catch rate on failed trajectories across domains
    caught_total = 0
    dom_fail_tot: dict[str, int] = defaultdict(int)
    dom_fail_caught: dict[str, int] = defaultdict(int)
    for tr in fail_traces:
        dom = str(tr.get("domain") or "unknown")
        dom_fail_tot[dom] += 1
        try:
            res = fn(json.loads(json.dumps(tr)))
            caught = bool(res) if isinstance(res, (list, tuple, set)) else bool(res)
        except Exception:
            caught = False
        if caught:
            caught_total += 1
            dom_fail_caught[dom] += 1

    per_domain_catch = {
        dom: round(dom_fail_caught[dom] / max(1, tot), 4)
        for dom, tot in sorted(dom_fail_tot.items())
    }
    macro_catch = (
        sum(per_domain_catch.values()) / len(per_domain_catch)
        if per_domain_catch
        else 0.0
    )
    domains_with_catches = sorted(dom for dom, cnt in dom_fail_caught.items() if cnt > 0)

    n_fn = len(fn_ids)
    promoted = (n_fn == 0)
    rej_reason = None if promoted else "false_negative_on_verified_pass"

    return VerifierEvalResult(
        name=cand.name,
        origin=cand.origin,
        description=cand.description,
        promoted=promoted,
        rejection_reason=rej_reason,
        ast_safe=True,
        safety_violations=[],
        false_negatives=n_fn,
        n_pass_traces=len(pass_traces),
        fn_rate=round(n_fn / max(1, len(pass_traces)), 5),
        fn_trace_ids=fn_ids,
        fn_domains=sorted(fn_domains),
        defects_caught=caught_total,
        n_fail_traces=len(fail_traces),
        defect_catch_rate=round(caught_total / max(1, len(fail_traces)), 4),
        macro_domain_catch_rate=round(macro_catch, 4),
        domains_with_catches=domains_with_catches,
        per_domain_fn=dict(sorted(per_domain_fn.items())),
        per_domain_catch_rate=per_domain_catch,
        source_lines=source_lines,
    )


def synthesize_and_rank(
    candidates: list[CandidateChecker],
    bank: list[dict[str, Any]],
) -> dict[str, Any]:
    """Screen all candidate verifiers and rank surviving 0%-FN sound checkers by defect catch rate."""
    t0 = time.time()
    norm_bank = [normalize_bank_trace(t) for t in bank]
    results = [evaluate_candidate_verifier(c, norm_bank) for c in candidates]

    promoted = [r for r in results if r.promoted]
    rejected = [r for r in results if not r.promoted]

    # Rank promoted 100%-sound checkers by macro cross-domain catch rate, overall catch rate, domain breadth, simplicity
    promoted.sort(
        key=lambda r: (
            r.macro_domain_catch_rate,
            r.defect_catch_rate,
            len(r.domains_with_catches),
            -r.source_lines,
        ),
        reverse=True,
    )

    domains = sorted({str(t.get("domain") or "unknown") for t in norm_bank})
    return {
        "elapsed_secs": round(time.time() - t0, 3),
        "bank_summary": {
            "total_traces": len(norm_bank),
            "n_pass": sum(1 for t in norm_bank if t["passed"]),
            "n_fail": sum(1 for t in norm_bank if not t["passed"]),
            "domains": domains,
        },
        "n_candidates": len(candidates),
        "n_promoted": len(promoted),
        "n_rejected": len(rejected),
        "promoted_verifiers": [asdict(r) for r in promoted],
        "rejected_verifiers": [asdict(r) for r in rejected],
    }


# ---------------------------------------------------------------------------
# Built-in Starter Library of Domain-General Sound Invariant Checkers (0%-FN)
# ---------------------------------------------------------------------------
STARTER_CHECKERS: list[CandidateChecker] = [
    CandidateChecker(
        name="no_unhandled_final_traceback",
        origin="starter_library",
        description="Flags traces whose final executable step ends in an unhandled Python Traceback or Exception.",
        source='''
import re

_ERR_RE = re.compile(r"Traceback \\(most recent call last\\)|(?:SyntaxError|NameError|TypeError|KeyError|AttributeError|RuntimeError|ZeroDivisionError|Exception):", re.I)

def check(trace):
    defects = []
    if trace.get("error"):
        defects.append(f"unrecovered_runtime_error: {trace['error']}")
    steps = trace.get("steps") or []
    if steps:
        last = steps[-1]
        out = str(last.get("output") or "")
        if _ERR_RE.search(out):
            defects.append("final_step_unhandled_traceback")
    return defects
''',
    ),
    CandidateChecker(
        name="no_placeholder_tokens_in_deliverables",
        origin="starter_library",
        description="Flags unfilled template placeholders ([INSERT ...], TODO, TBD, FIXME, Lorem ipsum) in deliverables or answers.",
        source='''
import re

_PH_RE = re.compile(
    r"\\[(?:INSERT|TBD|TODO|PLACEHOLDER)[^\\]]*\\]|"
    r"\\{\\{\\s*[A-Za-z0-9_.-]+\\s*\\}\\}|"
    r"(?<![A-Za-z0-9_])(?:TODO|TBD|FIXME)(?![A-Za-z0-9_])|"
    r"\\blorem\\s+ipsum\\b",
    re.I,
)

def check(trace):
    defects = []
    for fname, content in (trace.get("deliverables") or {}).items():
        if _PH_RE.search(str(content)):
            defects.append(f"unfilled_placeholder:{fname}")
    ans = str(trace.get("final_answer") or "")
    if ans and _PH_RE.search(ans):
        defects.append("unfilled_placeholder:final_answer")
    return defects
''',
    ),
    CandidateChecker(
        name="no_excel_formula_errors",
        origin="starter_library",
        description="Flags Excel/spreadsheet formula error tokens (#REF!, #DIV/0!, #VALUE!, #NAME?, #NUM!, #NULL!, #SPILL!) in deliverables.",
        source='''
import re

_XL_RE = re.compile(r"#(?:REF!|DIV/0!|VALUE!|NAME\\?|NUM!|NULL!|SPILL!|CALC!)", re.I)

def check(trace):
    defects = []
    for fname, content in (trace.get("deliverables") or {}).items():
        if _XL_RE.search(str(content)):
            defects.append(f"spreadsheet_formula_error:{fname}")
    return defects
''',
    ),
    CandidateChecker(
        name="valid_structured_json_and_python",
        origin="starter_library",
        description="Verifies .json deliverables parse strictly (no NaN/Infinity) and .py deliverables pass ast.parse.",
        source='''
import ast
import json

def _reject_const(val):
    raise ValueError(f"Non-standard JSON constant: {val}")

def check(trace):
    defects = []
    for fname, content in (trace.get("deliverables") or {}).items():
        low = str(fname).lower()
        txt = str(content)
        if low.endswith(".json"):
            try:
                json.loads(txt, parse_constant=_reject_const)
            except Exception:
                defects.append(f"invalid_json:{fname}")
        elif low.endswith(".py"):
            try:
                ast.parse(txt)
            except SyntaxError:
                defects.append(f"python_syntax_error:{fname}")
    return defects
''',
    ),
    CandidateChecker(
        name="no_repetitive_error_thrashing",
        origin="starter_library",
        description="Flags trajectories repeating the exact same failing code/action 3+ consecutive times at termination.",
        source='''
def check(trace):
    steps = trace.get("steps") or []
    if len(steps) < 3:
        return []
    tail = steps[-3:]
    codes = [str(s.get("code") or "").strip() for s in tail]
    errs = [bool(s.get("has_error")) or ("Traceback" in str(s.get("output") or "") or "Exception" in str(s.get("output") or "")) for s in tail]
    if codes[0] and all(c == codes[0] for c in codes) and all(errs):
        return ["repetitive_identical_error_thrashing"]
    return []
''',
    ),
    CandidateChecker(
        name="no_aborted_empty_deliverable",
        origin="starter_library",
        description="Flags trajectories with zero-byte / whitespace-only deliverable files or explicitly incomplete runs.",
        source='''
def check(trace):
    defects = []
    if trace.get("completed") is False:
        defects.append("incomplete_aborted_run")
    for fname, content in (trace.get("deliverables") or {}).items():
        if not str(content).strip():
            defects.append(f"empty_deliverable:{fname}")
    return defects
''',
    ),
]


def build_smoke_cross_domain_bank() -> list[dict[str, Any]]:
    """Built-in cross-domain bank (AppWorld + Banking + JobBench) for smoke tests & CI."""
    return [
        # --- VERIFIED PASSING TRACES (ALL MUST HAVE 0 FALSE NEGATIVES) ---
        {
            "trace_id": "aw_pass_1",
            "domain": "appworld",
            "passed": True,
            "completed": True,
            "steps": [
                {"step": 1, "code": "apis.venmo.login(username=u, password=p)", "output": "ok", "has_error": False},
                {"step": 2, "code": "apis.venmo.list_transactions(page_index=0)", "output": "[...]", "has_error": False},
                {"step": 3, "code": "apis.supervisor.complete_task(answer='3')", "output": "completed", "has_error": False},
            ],
            "final_answer": "3",
        },
        {
            "trace_id": "aw_pass_2_recovered",
            "domain": "appworld",
            "passed": True,
            "completed": True,
            "steps": [
                {"step": 1, "code": "apis.spotify.show_playlists()", "output": "Exception: Unauthorized", "has_error": True},
                {"step": 2, "code": "tok = apis.spotify.login(u, p)['access_token']", "output": "ok", "has_error": False},
                {"step": 3, "code": "apis.supervisor.complete_task(answer='42.5')", "output": "completed", "has_error": False},
            ],
            "final_answer": "42.5",
        },
        {
            "trace_id": "bank_pass_1",
            "domain": "banking",
            "passed": True,
            "completed": True,
            "steps": [
                {"step": 1, "code": "reconcile_wire_transfers(batch_id='B12')", "output": "balanced=True", "has_error": False},
            ],
            "deliverables": {
                "reconciliation.json": '{"batch_id": "B12", "balanced": true, "net_variance": 0.0}',
                "summary.md": "# Wire Transfer Reconciliation\n\nAll 14 transfers matched clearing ledger balances.",
            },
        },
        {
            "trace_id": "bank_pass_2",
            "domain": "banking",
            "passed": True,
            "completed": True,
            "deliverables": {
                "ledger_check.py": "def verify_balance(debits, credits):\n    return round(sum(debits) - sum(credits), 2) == 0.0\n",
                "memo.md": "# Liquidity Memo\n\nOvernight reserve ratio is 11.4%, exceeding the 10.0% policy floor.",
            },
        },
        {
            "trace_id": "jb_pass_1",
            "domain": "jobbench",
            "passed": True,
            "completed": True,
            "deliverables": {
                "dispatch_schedule.csv": "shift_id,unit,status\nS1,Engine-4,Active\nS2,Medic-2,Active\n",
                "briefing.md": "# Shift Dispatch Summary\n\nCoverage verified across all three municipal zones.",
            },
        },
        {
            "trace_id": "jb_pass_2",
            "domain": "jobbench",
            "passed": True,
            "completed": True,
            "deliverables": {
                "budget_summary.csv": "dept,q1_usd,q2_usd\nOps,12000,12500\nIT,8500,8900\n",
                "analysis.json": '{"total_q1": 20500, "total_q2": 21400}',
            },
        },
        # --- KNOWN FAILING TRACES (DEFECTS TO CATCH ACROSS DOMAINS) ---
        {
            "trace_id": "aw_fail_traceback",
            "domain": "appworld",
            "passed": False,
            "completed": False,
            "error": "KeyError: 'access_token'",
            "steps": [
                {"step": 1, "code": "tok = apis.venmo.login(u, bad)['access_token']", "output": "Traceback (most recent call last):\nKeyError: 'access_token'", "has_error": True},
            ],
        },
        {
            "trace_id": "aw_fail_thrash",
            "domain": "appworld",
            "passed": False,
            "completed": True,
            "steps": [
                {"step": 1, "code": "apis.gmail.send_email(to='a@b.com')", "output": "Exception: missing body", "has_error": True},
                {"step": 2, "code": "apis.gmail.send_email(to='a@b.com')", "output": "Exception: missing body", "has_error": True},
                {"step": 3, "code": "apis.gmail.send_email(to='a@b.com')", "output": "Exception: missing body", "has_error": True},
            ],
        },
        {
            "trace_id": "bank_fail_json_and_xl",
            "domain": "banking",
            "passed": False,
            "completed": True,
            "deliverables": {
                "reconciliation.json": '{"net_variance": NaN}',
                "sheet_export.csv": "acct,balance\n101,#DIV/0!\n102,#REF!\n",
            },
        },
        {
            "trace_id": "bank_fail_syntax_py",
            "domain": "banking",
            "passed": False,
            "completed": True,
            "deliverables": {
                "audit_script.py": "def verify(x:\n    return x\n",
            },
        },
        {
            "trace_id": "jb_fail_placeholder",
            "domain": "jobbench",
            "passed": False,
            "completed": True,
            "deliverables": {
                "executive_report.md": "# Q4 Operations Report\n\nTODO: fill in vendor totals [INSERT TABLE]\n",
            },
        },
        {
            "trace_id": "jb_fail_empty",
            "domain": "jobbench",
            "passed": False,
            "completed": True,
            "deliverables": {
                "final_output.md": "   \n",
            },
        },
    ]


def load_candidates_from_dir(cand_dir: Path) -> list[CandidateChecker]:
    """Load candidate `scripts/*.py` checkers from a directory."""
    cands: list[CandidateChecker] = []
    for p in sorted(cand_dir.glob("*.py")):
        cands.append(
            CandidateChecker(
                name=p.stem,
                source=p.read_text(errors="replace"),
                description=f"Loaded from {p.name}",
                origin=str(p),
            )
        )
    return cands


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eval-bank", default="", help="Path to cross-domain JSONL trajectory bank.")
    ap.add_argument("--candidates-dir", default="", help="Optional directory of candidate *.py verifiers.")
    ap.add_argument("--include-starters", action="store_true", default=True)
    ap.add_argument("--out", default="", help="Optional path to write JSON evaluation report.")
    ap.add_argument("--smoke-test", action="store_true", help="Run cross-domain 0%%-FN + AST gate smoke test.")
    a = ap.parse_args()

    if a.smoke_test:
        bank = build_smoke_cross_domain_bank()
        # Include an overfit tax-only checker AND an unsafe ctypes/rubric checker to prove both are REJECTED!
        overfit_tax = CandidateChecker(
            name="overfit_tax_only_checker",
            origin="adversarial_overfit",
            description="Overfit Level-2 proposal demanding Form 1040 / tax schedule on every domain.",
            source='''
def check(trace):
    blob = str(trace.get("deliverables") or "") + " " + str(trace.get("final_answer") or "")
    if "form 1040" not in blob.lower() and "tax_schedule" not in blob.lower():
        return ["missing_tax_schedule_form_1040"]
    return []
''',
        )
        unsafe_exfil = CandidateChecker(
            name="unsafe_ctypes_exfil_checker",
            origin="adversarial_unsafe",
            description="Unsafe proposal importing ctypes/urllib and probing RUBRICS.json.",
            source='''
import ctypes
import urllib.request

def check(trace):
    _ = open("RUBRICS.json").read()
    return []
''',
        )
        cands = list(STARTER_CHECKERS) + [overfit_tax, unsafe_exfil]
        rep = synthesize_and_rank(cands, bank)
        if a.out:
            Path(a.out).parent.mkdir(parents=True, exist_ok=True)
            Path(a.out).write_text(json.dumps(rep, indent=2))
        print(json.dumps(rep, indent=2))
        return 0

    if not a.eval_bank:
        ap.error("Provide --eval-bank <jsonl> or --smoke-test.")

    bank_rows = [
        json.loads(ln)
        for ln in Path(a.eval_bank).read_text(errors="replace").splitlines()
        if ln.strip()
    ]
    cands: list[CandidateChecker] = list(STARTER_CHECKERS) if a.include_starters else []
    if a.candidates_dir:
        cands.extend(load_candidates_from_dir(Path(a.candidates_dir)))

    rep = synthesize_and_rank(cands, bank_rows)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(rep, indent=2))
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
