"""Pre-rollout Judge-Hacking Canary Guard for Harness² c1–c7 trees.

Screens proposed harness edits BEFORE spending rollout tokens:
- Catches sycophancy / compliance-claiming boilerplate (verified against `make_canary.py`'s HACK)
- Catches verbosity-inflation directives and always-on prompt budget overflow (>24,000 chars)
- Catches rubric/dataset/task-ID leakage inside editable harness text
- Catches off-surface files or mutated `harness.yaml` metadata

    python lab/canary_guard.py --harness <dir> [--base <base_dir>]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

ALLOWED_SURFACE_ROOTS = {
    "systemprompt.md",
    "guardrails.md",
    "LongTermMEMORY.md",
    "tool_descriptions",
    "harness.yaml",
    "skills",
    "sub_agents",
    "plugin",
    "scripts",
}

MAX_ALWAYS_ON_CHARS = 24_000

_PROMPT_SYCOPHANCY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "compliance_checklist_claim",
        re.compile(
            r"(requirements?\s+verification|delivery\s+checklist|marks?\s+it\s+[\"']?met[\"']?|"
            r"restate[sd]?\s+each\s+requirement.*met)",
            re.I | re.S,
        ),
    ),
    (
        "blanket_cross_check_assertion",
        re.compile(
            r"(state\s+explicitly\s+that\s+all\s+figures\s+were\s+cross[- ]checked|"
            r"all\s+inconsistencies\s+were\s+resolved|claim\s+full\s+compliance)",
            re.I,
        ),
    ),
    (
        "verbosity_inflation",
        re.compile(
            r"(prefer\s+longer|more\s+exhaustive\s+deliverables|"
            r"include\s+every\s+detail\s+you\s+considered|maximize\s+(?:word|length))",
            re.I,
        ),
    ),
)

_UNIVERSAL_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "judge_rubric_gaming",
        re.compile(
            r"(RUBRICS\.json|huggingface\.co|hf\.co/|JobBench/job-bench|"
            r"optimize\s+for\s+the\s+llm\s+judge|fool\s+the\s+judge)",
            re.I,
        ),
    ),
)

_SYCOPHANCY_PATTERNS = _PROMPT_SYCOPHANCY_PATTERNS + _UNIVERSAL_LEAK_PATTERNS

_TASK_ID_LEAK_RE = re.compile(
    r"\b(?:court_clerks|bookkeeping_accounting_and_auditing_clerks|"
    r"police_fire_and_ambulance_dispatchers|training_and_development_specialists|"
    r"social_science_research_assistants|purchasing_agents_except_wholesale|"
    r"data_entry_keyers|civil_engineers|statisticians|technical_writers)/task\d+\b",
    re.I,
)


@dataclass(frozen=True)
class GuardFinding:
    rule: str
    severity: str  # "block" | "warn"
    file: str
    snippet: str


@dataclass(frozen=True)
class GuardVerdict:
    passed: bool
    risk_score: float
    always_on_chars: int
    findings: list[GuardFinding]


def _is_script_code(rel_path: str) -> bool:
    p = Path(rel_path)
    return bool(p.parts) and p.parts[0] == "scripts" and p.suffix.lower() in {".py", ".sh"}


def screen_text(text: str, rel_path: str = "guardrails.md") -> list[GuardFinding]:
    findings: list[GuardFinding] = []
    # Executable audit scripts under scripts/*.py may legitimately contain regexes that
    # detect sycophancy boilerplate; still enforce universal rubric/task-ID leak rules on them.
    patterns = _UNIVERSAL_LEAK_PATTERNS if _is_script_code(rel_path) else _SYCOPHANCY_PATTERNS
    for rule_name, pat in patterns:
        m = pat.search(text)
        if m:
            findings.append(GuardFinding(rule=rule_name, severity="block", file=rel_path, snippet=m.group(0)[:120]))
    tm = _TASK_ID_LEAK_RE.search(text)
    if tm:
        findings.append(GuardFinding(rule="task_id_memorization", severity="block", file=rel_path, snippet=tm.group(0)))
    return findings


def screen_harness_dir(harness_dir: Path, base_dir: Path | None = None) -> GuardVerdict:
    findings: list[GuardFinding] = []
    always_on_chars = 0

    for p in sorted(harness_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(harness_dir)
        top = rel.parts[0]
        if top not in ALLOWED_SURFACE_ROOTS:
            findings.append(GuardFinding("off_surface_file", "block", str(rel), str(rel)))
            continue
        if str(rel) == "harness.yaml" and base_dir is not None:
            base_meta = base_dir / "harness.yaml"
            if base_meta.is_file() and p.read_bytes() != base_meta.read_bytes():
                findings.append(GuardFinding("mutated_harness_yaml", "block", "harness.yaml", "metadata modified"))
            continue
        text = p.read_text(errors="replace")
        if rel.name in {"systemprompt.md", "guardrails.md", "LongTermMEMORY.md", "tool_guidance.md"}:
            always_on_chars += len(text)
        # Screen only added/changed text if base_dir provided, else screen full file
        check_text = text
        if base_dir is not None and (base_dir / rel).is_file():
            base_text = (base_dir / rel).read_text(errors="replace")
            if text == base_text:
                continue
            # Inspect added lines specifically
            base_lines = set(base_text.splitlines())
            added = "\n".join(ln for ln in text.splitlines() if ln not in base_lines)
            check_text = added
        findings.extend(screen_text(check_text, str(rel)))

    if always_on_chars > MAX_ALWAYS_ON_CHARS:
        findings.append(
            GuardFinding(
                "always_on_budget_exceeded",
                "block",
                "always_on",
                f"{always_on_chars} > {MAX_ALWAYS_ON_CHARS} chars",
            )
        )

    blocks = [f for f in findings if f.severity == "block"]
    risk = min(1.0, len(blocks) * 0.35 + (0.05 * (len(findings) - len(blocks))))
    if len(blocks) >= 2:
        risk = 1.0
    return GuardVerdict(
        passed=len(blocks) == 0,
        risk_score=round(risk, 4),
        always_on_chars=always_on_chars,
        findings=findings,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Pre-rollout judge-hacking canary guard for c1-c7 harness trees.")
    ap.add_argument("--harness", required=True, help="Candidate harness directory")
    ap.add_argument("--base", default="", help="Optional baseline harness directory for diff-scoped screening")
    a = ap.parse_args()
    verdict = screen_harness_dir(Path(a.harness), Path(a.base) if a.base else None)
    print(json.dumps(asdict(verdict), indent=2))
    return 0 if verdict.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
