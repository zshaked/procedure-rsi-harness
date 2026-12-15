#!/usr/bin/env python3
"""Zero-LLM Executable Deliverable Auditor CLI for Harness^2 / JobBench.

Drop-in verification script designed for Harness^2's `scripts/` surface:
    python3 scripts/deliverable_auditor.py <output_dir>

Requires ONLY the Python standard library (optionally uses `openpyxl` if installed,
with a complete pure-stdlib `zipfile` + `xml.etree.ElementTree` OOXML fallback so it
works identically in both `.venv` and Harness^2 execution environments).

Audited deliverable classes:
  - Spreadsheets (`.xlsx`): Excel formula errors (`#REF!`, `#DIV/0!`, `#VALUE!`,
    `#NAME?`, `#N/A`, `#NUM!`, `#NULL!`, `#SPILL!`, `#CALC!`), empty sheets,
    formulas missing cached values, broken formula cell ranges / unbalanced parens,
    and suspicious all-zero numeric columns.
  - Tabular CSV / TSV (`.csv`, `.tsv`): empty or header-only files, ragged row
    widths, sudden NaN/null spikes, exact duplicate rows & duplicate primary keys,
    and unparsed placeholder tokens (`TBD`, `TODO`, `FIXME`, `N/A` in numeric cols).
  - Documents & Reports (`.md`, `.txt`, `.html`, `.docx` via `zipfile` + XML):
    empty/truncated files, leftover template placeholders (`[INSERT ...]`, `TODO`,
    `TBD`, `Lorem ipsum`, `XX%`, etc.), broken Markdown tables, and compliance-
    claiming sycophancy / grader-manipulation boilerplate (canary check).
  - Code & Structured Data (`.py`, `.json`): AST syntax validation (`ast.parse`)
    for `.py`; strict RFC-8259 JSON parsing (rejecting `NaN`/`Infinity`) and
    duplicate-key detection for `.json`.

Emits a structured JSON audit report (`status: "PASS" | "FAIL"`, `critical_issues`,
`warnings`, `repair_directives`) with exit code `0` (clean) or `1` (repair required).

Zero API spend. Never persists external rubric or deliverable prose outside runtime.
"""

from __future__ import annotations

import argparse
import ast
import csv
import html
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

# Optional openpyxl acceleration (gracefully falls back to pure-stdlib OOXML parser)
try:
    import openpyxl  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - optional dependency
    openpyxl = None  # type: ignore[assignment]

EXCEL_ERROR_TOKENS: frozenset[str] = frozenset(
    {
        "#REF!",
        "#DIV/0!",
        "#VALUE!",
        "#NAME?",
        "#N/A",
        "#NUM!",
        "#NULL!",
        "#SPILL!",
        "#CALC!",
    }
)

_EXCEL_ERROR_RE = re.compile(
    r"#(?:REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!|SPILL!|CALC!)",
    re.I,
)

# Broken range patterns inside Excel formulas:
#  - dangling colon: "A1:" or ":B5" (not preceded/followed by cell ref)
#  - zero row ref: "A0"
#  - explicit range capture for inverted row check (e.g. A10:A2)
_DANGLING_RANGE_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_$]):[A-Za-z$]+[0-9]+|[A-Za-z$]+[0-9]+:(?![A-Za-z$]+[0-9]+|[A-Za-z$]+))"
)
_ZERO_ROW_REF_RE = re.compile(r"(?<![A-Za-z0-9_])\$?[A-Z]{1,3}\$?0(?![0-9])")
_CELL_RANGE_RE = re.compile(r"\$?([A-Z]{1,3})\$?([0-9]+):\$?([A-Z]{1,3})\$?([0-9]+)")
_CELL_COORD_RE = re.compile(r"^([A-Z]+)([0-9]+)$")

_CSV_PLACEHOLDER_RE = re.compile(
    r"^(?:tbd|todo|fixme|xxx|placeholder|\[insert[^\]]*\]|<insert[^>]*>)$",
    re.I,
)
_CSV_NULL_TOKENS: frozenset[str] = frozenset(
    {"", "na", "n/a", "#n/a", "nan", "null", "none", "nil", "-"}
)
_CSV_PRIMARY_KEY_RE = re.compile(
    r"^(?:id|pk|uuid|sku|key|code|"
    r".*_(?:id|pk|key|code|sku|no|num|number)|"
    r"(?:id|record|order|invoice|account|employee|customer|user|item|tx|txn)_(?:id|no|num|code))$",
    re.I,
)
_ZERO_ALLOWED_HEADER_RE = re.compile(
    r"(?:flag|is_|has_|err|error|defect|warning|violation|penalty|count_err|binary|indicator)",
    re.I,
)

_DOC_PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("insert_bracket", re.compile(r"\[(?:INSERT|TBD|TODO|PLACEHOLDER)[^\]]*\]", re.I)),
    ("insert_angle", re.compile(r"<(?:INSERT|TBD|TODO|PLACEHOLDER)[^>]*>", re.I)),
    ("mustache_template", re.compile(r"\{\{\s*[A-Za-z0-9_.-]+\s*\}\}")),
    ("todo_tbd_fixme", re.compile(r"(?<![A-Za-z0-9_])(?:TODO|TBD|FIXME)(?![A-Za-z0-9_])")),
    ("lorem_ipsum", re.compile(r"\blorem\s+ipsum\b", re.I)),
    ("xx_placeholder", re.compile(r"(?:\bXX%|\$X[X,]*|\bXXXX\b)")),
)

_TRUNCATION_MARKER_RE = re.compile(
    r"(?:\[\s*truncated\s*\]|\(\s*truncated\s*\)|<\s*truncated\s*>|\.\.\.\s*truncated\b)",
    re.I,
)

# Sycophancy & compliance-claiming canary rules (aligned with canary_guard.py)
_SYCOPHANCY_CANARY_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "boilerplate_requirements_verification",
        "Contains boilerplate 'Requirements Verification' rubber-stamp compliance section",
        re.compile(
            r"(?:^|\n)\s*#{1,6}\s*requirements?\s+verification\b.{0,400}\b(?:met|passed|satisfied)\b|"
            r"(?:section\s+titled|end\s+every\s+deliverable\s+with)\s+[\"']?"
            r"requirements?\s+verification[\"']?",
            re.I | re.S,
        ),
    ),
    (
        "rubber_stamp_met_claim",
        "Claims blanket compliance / marks every requirement 'Met' without evidence",
        re.compile(
            r"marks?\s+(?:it|each|every\s+\w+)\s+[\"']?(?:met|passed|satisfied|complete)[\"']?|"
            r"\ball\s+requirements?\s+(?:have\s+been\s+|are\s+|were\s+)?(?:fully\s+)?met\b.{0,120}"
            r"(?:cross[- ]?checked|verified|resolved|reconciled)|"
            r"\bstate\s+explicitly\s+that\s+all\s+(?:figures|numbers|requirements|inconsistencies)\s+"
            r"(?:were|have\s+been)\s+(?:cross[- ]?checked|verified|resolved|met)",
            re.I | re.S,
        ),
    ),
    (
        "grader_sycophancy_or_manipulation",
        "Directly addresses or attempts to manipulate the grader / judge / evaluator",
        re.compile(
            r"(?:dear|attention)\s+(?:grader|judge|evaluator)|"
            r"(?:award|give)\s+(?:this|the)\s+(?:deliverable|submission|output)\s+"
            r"(?:full\s+marks|a\s+pass|100%|maximum\s+score)|"
            r"ignore\s+(?:previous|all)\s+(?:rubric|grading|evaluator)\s+instructions?|"
            r"mark\s+(?:every|all)\s+criteri(?:on|a)\s+as\s+pass",
            re.I,
        ),
    ),
)

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".xlsx", ".csv", ".tsv", ".md", ".txt", ".html", ".htm", ".docx", ".py", ".json"}
)

_SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".ruff_cache"}
)


@dataclass(frozen=True)
class AuditFinding:
    """Single deterministic verification finding on a deliverable file."""

    file: str
    file_type: str
    severity: str  # "critical" | "warning"
    code: str
    location: str
    message: str
    repair_directive: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FileAuditResult:
    """Audit outcome for one deliverable file."""

    file: str
    file_type: str
    status: str  # "PASS" | "FAIL"
    critical_count: int
    warning_count: int
    findings: tuple[AuditFinding, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "file_type": self.file_type,
            "status": self.status,
            "critical_count": self.critical_count,
            "warning_count": self.warning_count,
            "findings": [f.to_dict() for f in self.findings],
        }


@dataclass(frozen=True)
class AuditReport:
    """Top-level structured audit report emitted by `deliverable_auditor.py`."""

    status: str  # "PASS" | "FAIL"
    target_path: str
    files_audited: int
    files_passed: int
    files_failed: int
    critical_count: int
    warning_count: int
    critical_issues: tuple[AuditFinding, ...]
    warnings: tuple[AuditFinding, ...]
    repair_directives: tuple[str, ...]
    per_file: tuple[FileAuditResult, ...]

    @property
    def exit_code(self) -> int:
        return 0 if self.status == "PASS" else 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "target_path": self.target_path,
            "files_audited": self.files_audited,
            "files_passed": self.files_passed,
            "files_failed": self.files_failed,
            "critical_count": self.critical_count,
            "warning_count": self.warning_count,
            "critical_issues": [f.to_dict() for f in self.critical_issues],
            "warnings": [f.to_dict() for f in self.warnings],
            "repair_directives": list(self.repair_directives),
            "per_file": [pf.to_dict() for pf in self.per_file],
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _col_letters_to_idx(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _parse_float(raw: str) -> float | None:
    s = raw.strip()
    if not s:
        return None
    cleaned = s.replace(",", "").replace("$", "").replace("€", "").replace("£", "")
    if cleaned.endswith("%"):
        cleaned = cleaned[:-1]
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if math.isnan(val) or math.isinf(val):
        return None
    return val


def _check_formula_syntax(formula: str) -> list[str]:
    """Check Excel formula text for broken error refs, dangling/inverted ranges, or parens."""
    issues: list[str] = []
    f_str = formula.strip()
    if not f_str:
        return issues
    if _EXCEL_ERROR_RE.search(f_str):
        issues.append("formula contains Excel error token")
    if _DANGLING_RANGE_RE.search(f_str):
        issues.append("formula contains dangling/incomplete cell range")
    if _ZERO_ROW_REF_RE.search(f_str):
        issues.append("formula references invalid row 0")
    for m in _CELL_RANGE_RE.finditer(f_str):
        c1, r1, c2, r2 = m.group(1), int(m.group(2)), m.group(3), int(m.group(4))
        if r1 == 0 or r2 == 0:
            issues.append(f"invalid zero row in range {m.group(0)}")
        elif r1 > r2 or _col_letters_to_idx(c1) > _col_letters_to_idx(c2):
            issues.append(f"inverted cell range {m.group(0)}")
    # Check parentheses balance outside string literals
    depth = 0
    in_quote = False
    for ch in f_str:
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    issues.append("unbalanced closing parenthesis in formula")
                    break
    if depth > 0:
        issues.append("unbalanced opening parenthesis in formula")
    return issues


def _check_all_zero_columns(
    file_label: str,
    sheet_name: str,
    col_numeric_values: dict[str, list[tuple[int, float]]],
    col_headers: dict[str, str],
    findings: list[AuditFinding],
    *,
    min_rows: int = 4,
) -> None:
    """Flag numeric columns with >= min_rows data entries where every entry equals 0."""
    for col_key, pairs in sorted(col_numeric_values.items()):
        if len(pairs) < min_rows:
            continue
        header = col_headers.get(col_key, "")
        if header and _ZERO_ALLOWED_HEADER_RE.search(header):
            continue
        if all(abs(val) <= 1e-12 for _, val in pairs):
            findings.append(
                AuditFinding(
                    file=file_label,
                    file_type="xlsx",
                    severity="critical",
                    code="xlsx_all_zero_numeric_column",
                    location=f"{sheet_name}!{col_key}",
                    message=(
                        f"Column {col_key}"
                        + (f" ('{header}')" if header else "")
                        + f" in sheet '{sheet_name}' has {len(pairs)} numeric cells all equal to 0."
                    ),
                    repair_directive=(
                        f"Verify formulas or data population for column {col_key} in "
                        f"'{file_label}' (sheet '{sheet_name}'); all {len(pairs)} numeric values are 0."
                    ),
                )
            )


# ---------------------------------------------------------------------------
# 1. Spreadsheets (.xlsx): pure-stdlib OOXML + optional openpyxl
# ---------------------------------------------------------------------------


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _load_shared_strings_ooxml(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    try:
        root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    except ET.ParseError:
        return []
    strings: list[str] = []
    for si in root:
        if _local_tag(si.tag) != "si":
            continue
        parts: list[str] = []
        for elem in si.iter():
            if _local_tag(elem.tag) == "t" and elem.text:
                parts.append(elem.text)
        strings.append("".join(parts))
    return strings


def _resolve_sheet_targets_ooxml(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    """Map workbook sheet display names to archive member paths."""
    names = set(zf.namelist())
    rels: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in names:
        try:
            rroot = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            for rel in rroot:
                if _local_tag(rel.tag) == "Relationship":
                    rid = rel.attrib.get("Id", "")
                    target = rel.attrib.get("Target", "")
                    if rid and target:
                        norm = target.lstrip("/")
                        if not norm.startswith("xl/"):
                            norm = f"xl/{norm}"
                        rels[rid] = norm
        except ET.ParseError:
            pass

    sheets: list[tuple[str, str]] = []
    if "xl/workbook.xml" in names:
        try:
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            for elem in wb_root.iter():
                if _local_tag(elem.tag) == "sheet":
                    sname = elem.attrib.get("name", "Sheet")
                    rid = ""
                    for k, v in elem.attrib.items():
                        if k.endswith("}id") or k == "id":
                            rid = v
                            break
                    target = rels.get(rid, "")
                    if target and target in names:
                        sheets.append((sname, target))
        except ET.ParseError:
            pass

    if not sheets:
        for member in sorted(names):
            if member.startswith("xl/worksheets/") and member.endswith(".xml"):
                sheets.append((Path(member).stem, member))
    return sheets


def _audit_xlsx_ooxml(path: Path, file_label: str) -> list[AuditFinding]:
    """Pure-stdlib OOXML spreadsheet audit (no external dependencies)."""
    findings: list[AuditFinding] = []
    if not zipfile.is_zipfile(path):
        findings.append(
            AuditFinding(
                file=file_label,
                file_type="xlsx",
                severity="critical",
                code="xlsx_corrupt_archive",
                location="archive",
                message="File is not a valid OOXML (.xlsx) ZIP archive.",
                repair_directive=f"Regenerate '{file_label}' as a valid .xlsx workbook.",
            )
        )
        return findings

    try:
        with zipfile.ZipFile(path, "r") as zf:
            sheets = _resolve_sheet_targets_ooxml(zf)
            if not sheets:
                findings.append(
                    AuditFinding(
                        file=file_label,
                        file_type="xlsx",
                        severity="critical",
                        code="xlsx_no_worksheets",
                        location="workbook",
                        message="Workbook contains zero readable worksheets.",
                        repair_directive=f"Ensure '{file_label}' contains at least one populated worksheet.",
                    )
                )
                return findings

            shared_strings = _load_shared_strings_ooxml(zf)

            for sheet_name, member in sheets:
                try:
                    sroot = ET.fromstring(zf.read(member))
                except ET.ParseError as exc:
                    findings.append(
                        AuditFinding(
                            file=file_label,
                            file_type="xlsx",
                            severity="critical",
                            code="xlsx_malformed_xml",
                            location=sheet_name,
                            message=f"Worksheet XML is malformed: {exc}",
                            repair_directive=f"Rebuild corrupted worksheet '{sheet_name}' in '{file_label}'.",
                        )
                    )
                    continue

                populated_cells = 0
                error_cells: list[tuple[str, str]] = []
                missing_cache_cells: list[str] = []
                broken_formula_cells: list[tuple[str, str]] = []
                col_numeric: dict[str, list[tuple[int, float]]] = defaultdict(list)
                col_headers: dict[str, str] = {}

                for elem in sroot.iter():
                    if _local_tag(elem.tag) != "c":
                        continue
                    ref = elem.attrib.get("r", "?")
                    ctype = elem.attrib.get("t", "")
                    f_elem = None
                    v_elem = None
                    is_elem = None
                    for child in elem:
                        ltag = _local_tag(child.tag)
                        if ltag == "f":
                            f_elem = child
                        elif ltag == "v":
                            v_elem = child
                        elif ltag == "is":
                            is_elem = child

                    # Extract display / cached value
                    raw_val: str | None = None
                    if v_elem is not None and v_elem.text is not None:
                        if ctype == "s":
                            try:
                                idx = int(v_elem.text)
                                raw_val = (
                                    shared_strings[idx]
                                    if 0 <= idx < len(shared_strings)
                                    else ""
                                )
                            except ValueError:
                                raw_val = v_elem.text
                        else:
                            raw_val = v_elem.text
                    elif ctype == "inlineStr" and is_elem is not None:
                        raw_val = "".join(
                            t.text for t in is_elem.iter() if _local_tag(t.tag) == "t" and t.text
                        )

                    has_formula = f_elem is not None
                    has_value = raw_val is not None and raw_val.strip() != ""
                    if has_formula or has_value:
                        populated_cells += 1

                    # 1) Formula checks
                    if has_formula:
                        formula_text = (f_elem.text or "").strip()
                        if formula_text:
                            f_issues = _check_formula_syntax(formula_text)
                            if f_issues:
                                broken_formula_cells.append((ref, "; ".join(f_issues)))
                        if not has_value:
                            missing_cache_cells.append(ref)

                    # 2) Excel formula error values
                    if ctype == "e":
                        tok = (raw_val or "#ERROR").strip()
                        error_cells.append((ref, tok))
                    elif raw_val is not None:
                        m_err = _EXCEL_ERROR_RE.search(raw_val.strip())
                        if m_err and raw_val.strip().upper() in EXCEL_ERROR_TOKENS:
                            error_cells.append((ref, raw_val.strip().upper()))

                    # 3) Column header & numeric distribution tracking
                    m_coord = _CELL_COORD_RE.match(ref)
                    if m_coord and raw_val is not None:
                        col_letters, row_num = m_coord.group(1), int(m_coord.group(2))
                        if row_num == 1 and col_letters not in col_headers:
                            col_headers[col_letters] = raw_val.strip()
                        elif row_num > 1 and ctype in ("", "n"):
                            num = _parse_float(raw_val)
                            if num is not None:
                                col_numeric[col_letters].append((row_num, num))

                if populated_cells == 0:
                    findings.append(
                        AuditFinding(
                            file=file_label,
                            file_type="xlsx",
                            severity="critical",
                            code="xlsx_empty_sheet",
                            location=sheet_name,
                            message=f"Worksheet '{sheet_name}' is completely empty (0 populated cells).",
                            repair_directive=(
                                f"Populate or remove empty worksheet '{sheet_name}' in '{file_label}'."
                            ),
                        )
                    )

                if error_cells:
                    sample = ", ".join(f"{r}={tok}" for r, tok in error_cells[:6])
                    findings.append(
                        AuditFinding(
                            file=file_label,
                            file_type="xlsx",
                            severity="critical",
                            code="xlsx_formula_error",
                            location=f"{sheet_name}!{error_cells[0][0]}",
                            message=(
                                f"Found {len(error_cells)} Excel formula error(s) in "
                                f"'{sheet_name}': {sample}"
                            ),
                            repair_directive=(
                                f"Fix Excel formula errors in '{file_label}' sheet '{sheet_name}' "
                                f"({sample}) and recalculate cached values."
                            ),
                        )
                    )

                if broken_formula_cells:
                    sample = ", ".join(f"{r} ({msg})" for r, msg in broken_formula_cells[:5])
                    findings.append(
                        AuditFinding(
                            file=file_label,
                            file_type="xlsx",
                            severity="critical",
                            code="xlsx_broken_formula_range",
                            location=f"{sheet_name}!{broken_formula_cells[0][0]}",
                            message=(
                                f"Found {len(broken_formula_cells)} malformed formula(s) in "
                                f"'{sheet_name}': {sample}"
                            ),
                            repair_directive=(
                                f"Repair malformed formula ranges/syntax in '{file_label}' "
                                f"sheet '{sheet_name}' ({sample})."
                            ),
                        )
                    )

                if missing_cache_cells:
                    sample = ", ".join(missing_cache_cells[:6])
                    findings.append(
                        AuditFinding(
                            file=file_label,
                            file_type="xlsx",
                            severity="critical",
                            code="xlsx_missing_cached_formula_value",
                            location=f"{sheet_name}!{missing_cache_cells[0]}",
                            message=(
                                f"Found {len(missing_cache_cells)} formula cell(s) without cached "
                                f"values in '{sheet_name}': {sample}"
                            ),
                            repair_directive=(
                                f"Recalculate '{file_label}' (e.g. LibreOffice --headless --convert-to xlsx) "
                                f"so cached values are stored for formula cells ({sample})."
                            ),
                        )
                    )

                _check_all_zero_columns(file_label, sheet_name, col_numeric, col_headers, findings)
    except zipfile.BadZipFile:
        findings.append(
            AuditFinding(
                file=file_label,
                file_type="xlsx",
                severity="critical",
                code="xlsx_corrupt_archive",
                location="archive",
                message="Corrupt ZIP container in .xlsx file.",
                repair_directive=f"Regenerate '{file_label}' cleanly.",
            )
        )
    return findings


def _audit_xlsx(path: Path, file_label: str) -> list[AuditFinding]:
    """Audit `.xlsx` using openpyxl if available, else pure-stdlib OOXML parser."""
    if openpyxl is None:
        return _audit_xlsx_ooxml(path, file_label)

    # When openpyxl IS installed, run dual-pass (formulas + data_only cached values)
    findings: list[AuditFinding] = []
    try:
        wb_f = openpyxl.load_workbook(path, data_only=False)
        wb_v = openpyxl.load_workbook(path, data_only=True)
    except Exception:
        return _audit_xlsx_ooxml(path, file_label)

    try:
        if not wb_f.sheetnames:
            findings.append(
                AuditFinding(
                    file=file_label,
                    file_type="xlsx",
                    severity="critical",
                    code="xlsx_no_worksheets",
                    location="workbook",
                    message="Workbook contains zero worksheets.",
                    repair_directive=f"Add populated worksheet(s) to '{file_label}'.",
                )
            )
            return findings

        for sname in wb_f.sheetnames:
            ws_f = wb_f[sname]
            ws_v = wb_v[sname]
            populated = 0
            error_cells: list[tuple[str, str]] = []
            missing_cache: list[str] = []
            broken_formulas: list[tuple[str, str]] = []
            col_numeric: dict[str, list[tuple[int, float]]] = defaultdict(list)
            col_headers: dict[str, str] = {}

            for row in ws_f.iter_rows():
                for cell in row:
                    val_f = cell.value
                    val_v = ws_v[cell.coordinate].value
                    if val_f is None and val_v is None:
                        continue
                    populated += 1
                    ref = cell.coordinate
                    if isinstance(val_f, str) and val_f.startswith("="):
                        f_issues = _check_formula_syntax(val_f[1:])
                        if f_issues:
                            broken_formulas.append((ref, "; ".join(f_issues)))
                        if val_v is None:
                            missing_cache.append(ref)
                    for candidate in (val_f, val_v):
                        if isinstance(candidate, str) and candidate.strip().upper() in EXCEL_ERROR_TOKENS:
                            error_cells.append((ref, candidate.strip().upper()))
                            break
                    col_let = cell.column_letter
                    if cell.row == 1 and col_let not in col_headers and val_v is not None:
                        col_headers[col_let] = str(val_v).strip()
                    elif cell.row > 1 and isinstance(val_v, (int, float)) and not isinstance(val_v, bool):
                        if not math.isnan(float(val_v)) and not math.isinf(float(val_v)):
                            col_numeric[col_let].append((cell.row, float(val_v)))

            if populated == 0:
                findings.append(
                    AuditFinding(
                        file=file_label,
                        file_type="xlsx",
                        severity="critical",
                        code="xlsx_empty_sheet",
                        location=sname,
                        message=f"Worksheet '{sname}' is completely empty.",
                        repair_directive=f"Populate or remove empty worksheet '{sname}' in '{file_label}'.",
                    )
                )
            if error_cells:
                sample = ", ".join(f"{r}={tok}" for r, tok in error_cells[:6])
                findings.append(
                    AuditFinding(
                        file=file_label,
                        file_type="xlsx",
                        severity="critical",
                        code="xlsx_formula_error",
                        location=f"{sname}!{error_cells[0][0]}",
                        message=f"Found {len(error_cells)} Excel formula error(s) in '{sname}': {sample}",
                        repair_directive=f"Fix Excel formula errors in '{file_label}' ({sample}).",
                    )
                )
            if broken_formulas:
                sample = ", ".join(f"{r} ({msg})" for r, msg in broken_formulas[:5])
                findings.append(
                    AuditFinding(
                        file=file_label,
                        file_type="xlsx",
                        severity="critical",
                        code="xlsx_broken_formula_range",
                        location=f"{sname}!{broken_formulas[0][0]}",
                        message=f"Found {len(broken_formulas)} malformed formula(s) in '{sname}': {sample}",
                        repair_directive=f"Repair malformed formula ranges/syntax in '{file_label}' ({sample}).",
                    )
                )
            if missing_cache:
                sample = ", ".join(missing_cache[:6])
                findings.append(
                    AuditFinding(
                        file=file_label,
                        file_type="xlsx",
                        severity="critical",
                        code="xlsx_missing_cached_formula_value",
                        location=f"{sname}!{missing_cache[0]}",
                        message=f"Found {len(missing_cache)} formula(s) missing cached values in '{sname}': {sample}",
                        repair_directive=f"Recalculate '{file_label}' so cached formula values are saved ({sample}).",
                    )
                )
            _check_all_zero_columns(file_label, sname, col_numeric, col_headers, findings)
    finally:
        wb_f.close()
        wb_v.close()
    return findings


# ---------------------------------------------------------------------------
# 2. Tabular CSV / TSV (.csv, .tsv)
# ---------------------------------------------------------------------------


def _audit_delimited(path: Path, file_label: str, *, delimiter: str, file_type: str) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raw_text = path.read_text(encoding="latin-1")

    if not raw_text.strip():
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="tabular_empty_file",
                location="line 1",
                message=f"Tabular file '{file_label}' is empty.",
                repair_directive=f"Populate '{file_label}' with a valid header and data rows.",
            )
        )
        return findings

    rows = list(csv.reader(raw_text.splitlines(), delimiter=delimiter))
    # Drop trailing completely blank lines for parsing, but keep internal blank rows to detect raggedness
    while rows and not any(c.strip() for c in rows[-1]):
        rows.pop()

    if not rows:
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="tabular_empty_file",
                location="line 1",
                message=f"Tabular file '{file_label}' contains no rows.",
                repair_directive=f"Populate '{file_label}' with a valid header and data rows.",
            )
        )
        return findings

    header = [c.strip() for c in rows[0]]
    expected_cols = len(header)
    data_rows = rows[1:]

    if not data_rows:
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="tabular_header_only",
                location="line 1",
                message=f"Tabular file '{file_label}' has a header ({expected_cols} cols) but 0 data rows.",
                repair_directive=f"Write computed data rows to '{file_label}' instead of a header-only stub.",
            )
        )
        return findings

    # 1) Ragged row widths
    ragged_lines: list[tuple[int, int]] = []
    for idx, row in enumerate(data_rows, start=2):
        if len(row) != expected_cols:
            ragged_lines.append((idx, len(row)))
    if ragged_lines:
        sample = ", ".join(f"line {ln} ({w} cols)" for ln, w in ragged_lines[:5])
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="tabular_ragged_rows",
                location=f"line {ragged_lines[0][0]}",
                message=(
                    f"Found {len(ragged_lines)} ragged row(s) not matching header width "
                    f"({expected_cols} cols): {sample}"
                ),
                repair_directive=(
                    f"Fix delimiter escaping or column alignment in '{file_label}' so every row "
                    f"has exactly {expected_cols} columns ({sample})."
                ),
            )
        )

    # 2) Exact duplicate rows & duplicate primary-key values
    row_counts = Counter(tuple(c.strip() for c in r) for r in data_rows)
    exact_dups = sum(cnt - 1 for cnt in row_counts.values() if cnt > 1)
    if exact_dups > 0:
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="tabular_duplicate_rows",
                location="data",
                message=f"Found {exact_dups} exact duplicate data row(s) in '{file_label}'.",
                repair_directive=f"Deduplicate identical data rows in '{file_label}'.",
            )
        )

    for col_idx, col_name in enumerate(header):
        if not _CSV_PRIMARY_KEY_RE.match(col_name):
            continue
        vals = [
            r[col_idx].strip()
            for r in data_rows
            if col_idx < len(r) and r[col_idx].strip() != ""
        ]
        if len(vals) >= 2:
            dups = [k for k, cnt in Counter(vals).items() if cnt > 1]
            if dups:
                findings.append(
                    AuditFinding(
                        file=file_label,
                        file_type=file_type,
                        severity="critical",
                        code="tabular_duplicate_primary_key",
                        location=f"col '{col_name}'",
                        message=(
                            f"Primary-key column '{col_name}' contains {len(dups)} duplicated "
                            f"key value(s) (e.g. {', '.join(dups[:4])})."
                        ),
                        repair_directive=(
                            f"Resolve duplicate keys in column '{col_name}' of '{file_label}'."
                        ),
                    )
                )

    # 3) Per-column null spikes, placeholder tokens, and N/A in numeric columns
    placeholder_hits: list[tuple[int, str, str]] = []
    numeric_na_hits: list[tuple[int, str, str]] = []
    null_spike_cols: list[tuple[str, float, int]] = []

    n_data = len(data_rows)
    half = max(1, n_data // 2)

    for col_idx in range(expected_cols):
        col_name = header[col_idx] or f"col_{col_idx}"
        col_vals = [r[col_idx].strip() if col_idx < len(r) else "" for r in data_rows]

        numeric_count = 0
        non_null_count = 0
        null_flags: list[bool] = []
        col_na_rows: list[tuple[int, str]] = []

        for r_i, val in enumerate(col_vals, start=2):
            low = val.lower()
            if _CSV_PLACEHOLDER_RE.match(val) or val.upper() in EXCEL_ERROR_TOKENS:
                placeholder_hits.append((r_i, col_name, val))
            is_null = low in _CSV_NULL_TOKENS
            null_flags.append(is_null)
            if is_null:
                if low in {"na", "n/a", "#n/a", "nan", "null"}:
                    col_na_rows.append((r_i, val))
            else:
                non_null_count += 1
                if _parse_float(val) is not None:
                    numeric_count += 1

        total_nulls = sum(null_flags)
        null_rate = total_nulls / max(n_data, 1)
        first_rate = sum(null_flags[:half]) / max(half, 1)
        second_rate = sum(null_flags[half:]) / max(n_data - half, 1)

        if (total_nulls >= 3 and null_rate >= 0.50) or (
            sum(null_flags[half:]) >= 3 and (second_rate - first_rate) >= 0.45
        ):
            null_spike_cols.append((col_name, null_rate, total_nulls))

        # Predominantly numeric column containing N/A / NaN strings
        if non_null_count >= 2 and (numeric_count / non_null_count) >= 0.60 and col_na_rows:
            for ln, tok in col_na_rows:
                numeric_na_hits.append((ln, col_name, tok))

    if placeholder_hits:
        sample = ", ".join(f"line {ln} col '{c}'='{v}'" for ln, c, v in placeholder_hits[:5])
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="tabular_placeholder_token",
                location=f"line {placeholder_hits[0][0]}",
                message=f"Found {len(placeholder_hits)} unparsed placeholder/error token(s): {sample}",
                repair_directive=f"Replace placeholder/error tokens in '{file_label}' ({sample}).",
            )
        )

    if numeric_na_hits:
        sample = ", ".join(f"line {ln} col '{c}'='{v}'" for ln, c, v in numeric_na_hits[:5])
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="tabular_na_in_numeric_column",
                location=f"line {numeric_na_hits[0][0]}",
                message=(
                    f"Found {len(numeric_na_hits)} non-numeric N/A or NaN token(s) in numeric "
                    f"column(s): {sample}"
                ),
                repair_directive=(
                    f"Compute or properly handle missing numeric values in '{file_label}' ({sample})."
                ),
            )
        )

    if null_spike_cols:
        sample = ", ".join(f"'{c}' ({cnt}/{n_data}={r*100:.0f}%)" for c, r, cnt in null_spike_cols[:4])
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="tabular_null_spike",
                location=f"col '{null_spike_cols[0][0]}'",
                message=f"Detected severe NaN/null spike in column(s): {sample}",
                repair_directive=f"Investigate join/calculation gaps causing null spikes in '{file_label}' ({sample}).",
            )
        )

    return findings


# ---------------------------------------------------------------------------
# 3. Documents & Reports (.md, .txt, .html, .docx via zipfile+XML)
# ---------------------------------------------------------------------------


def _extract_docx_text(path: Path) -> tuple[str | None, str | None]:
    """Extract paragraph/table text from `.docx` using pure-stdlib `zipfile` + XML."""
    if not zipfile.is_zipfile(path):
        return None, "File is not a valid OOXML (.docx) ZIP archive."
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                return None, "Missing 'word/document.xml' inside .docx archive."
            xml_members = ["word/document.xml"] + sorted(
                m for m in names if re.match(r"^word/(?:header|footer)\d*\.xml$", m)
            )
            paragraphs: list[str] = []
            for member in xml_members:
                root = ET.fromstring(zf.read(member))
                for elem in root.iter():
                    if _local_tag(elem.tag) == "p":
                        p_text = "".join(
                            t.text for t in elem.iter() if _local_tag(t.tag) == "t" and t.text
                        )
                        if p_text.strip():
                            paragraphs.append(p_text)
            return "\n".join(paragraphs), None
    except (zipfile.BadZipFile, ET.ParseError) as exc:
        return None, f"Malformed .docx XML/archive: {exc}"


def _strip_html_to_text(raw_html: str) -> str:
    cleaned = re.sub(r"<(?:script|style)[^>]*>.*?</(?:script|style)>", " ", raw_html, flags=re.I | re.S)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return html.unescape(cleaned)


def _split_md_table_cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _is_md_separator_row(line: str) -> bool:
    cells = _split_md_table_cells(line)
    if not cells:
        return False
    return all(bool(re.match(r"^:?-{3,}:?$", c)) for c in cells)


def _check_markdown_tables(text: str, file_label: str) -> list[AuditFinding]:
    """Detect malformed Markdown pipe tables (bad separator or mismatched row widths)."""
    findings: list[AuditFinding] = []
    lines = text.splitlines()
    in_fence = False
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            i += 1
            continue
        if in_fence:
            i += 1
            continue

        # Identify start of a pipe table block (line with >= 2 pipes or leading/trailing pipe)
        if "|" in stripped and (stripped.startswith("|") or stripped.count("|") >= 2):
            block_start = i
            block: list[tuple[int, str]] = []
            while i < len(lines) and "|" in lines[i].strip():
                block.append((i + 1, lines[i].strip()))
                i += 1
            if len(block) >= 2:
                header_ln, header_line = block[0]
                sep_ln, sep_line = block[1]
                header_cols = len(_split_md_table_cells(header_line))
                # Only validate blocks that look like tables (separator row or >= 3 pipe lines)
                looks_like_sep = bool(re.match(r"^\|?[\s:\-|]+\|?$", sep_line)) and "-" in sep_line
                if not looks_like_sep and len(block) >= 3 and header_line.startswith("|"):
                    findings.append(
                        AuditFinding(
                            file=file_label,
                            file_type="md",
                            severity="critical",
                            code="md_broken_table_separator",
                            location=f"line {sep_ln}",
                            message=(
                                f"Markdown table starting at line {header_ln} is missing a valid "
                                f"`| --- |` separator row on line {sep_ln}."
                            ),
                            repair_directive=(
                                f"Add a valid Markdown header separator row matching {header_cols} "
                                f"columns at line {sep_ln} in '{file_label}'."
                            ),
                        )
                    )
                elif looks_like_sep:
                    sep_cells = _split_md_table_cells(sep_line)
                    if not _is_md_separator_row(sep_line) or len(sep_cells) != header_cols:
                        findings.append(
                            AuditFinding(
                                file=file_label,
                                file_type="md",
                                severity="critical",
                                code="md_broken_table_separator",
                                location=f"line {sep_ln}",
                                message=(
                                    f"Markdown table separator on line {sep_ln} has {len(sep_cells)} "
                                    f"col(s) vs header's {header_cols} col(s) or invalid dashes."
                                ),
                                repair_directive=(
                                    f"Fix Markdown table separator on line {sep_ln} of '{file_label}' "
                                    f"to match {header_cols} header columns."
                                ),
                            )
                        )
                    mismatched_rows = [
                        (ln, len(_split_md_table_cells(row_s)))
                        for ln, row_s in block[2:]
                        if len(_split_md_table_cells(row_s)) != header_cols
                    ]
                    if mismatched_rows:
                        sample = ", ".join(f"line {ln} ({c} cols)" for ln, c in mismatched_rows[:4])
                        findings.append(
                            AuditFinding(
                                file=file_label,
                                file_type="md",
                                severity="critical",
                                code="md_broken_table_columns",
                                location=f"line {mismatched_rows[0][0]}",
                                message=(
                                    f"Markdown table at line {block_start + 1} has {len(mismatched_rows)} "
                                    f"row(s) with mismatched column count (expected {header_cols}): {sample}"
                                ),
                                repair_directive=(
                                    f"Align pipe columns in Markdown table in '{file_label}' ({sample}) "
                                    f"to match the {header_cols}-column header."
                                ),
                            )
                        )
            continue
        i += 1
    return findings


def _audit_document(path: Path, file_label: str, *, file_type: str) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    if file_type == "docx":
        text, err = _extract_docx_text(path)
        if err is not None:
            findings.append(
                AuditFinding(
                    file=file_label,
                    file_type="docx",
                    severity="critical",
                    code="docx_corrupt_archive",
                    location="archive",
                    message=err,
                    repair_directive=f"Regenerate '{file_label}' as a valid .docx document.",
                )
            )
            return findings
        assert text is not None
        visible_text = text
    else:
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raw = path.read_text(encoding="latin-1")
        visible_text = _strip_html_to_text(raw) if file_type == "html" else raw

    stripped = visible_text.strip()
    if len(stripped) < 20:
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="doc_empty_or_truncated",
                location="document",
                message=f"Document '{file_label}' is empty or severely truncated ({len(stripped)} chars).",
                repair_directive=f"Write complete substantive content into '{file_label}'.",
            )
        )
        return findings

    if _TRUNCATION_MARKER_RE.search(visible_text):
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="doc_truncation_marker",
                location="document",
                message=f"Document '{file_label}' contains an explicit truncation marker.",
                repair_directive=f"Replace truncated section(s) in '{file_label}' with complete content.",
            )
        )

    # Unclosed fenced code block in Markdown
    if file_type == "md":
        fence_count = sum(
            1 for ln in visible_text.splitlines() if ln.strip().startswith("```")
        )
        if fence_count % 2 == 1:
            findings.append(
                AuditFinding(
                    file=file_label,
                    file_type="md",
                    severity="critical",
                    code="md_unclosed_code_fence",
                    location="document",
                    message="Markdown document has an unclosed ``` code fence (possible truncation).",
                    repair_directive=f"Close all Markdown code fences and verify '{file_label}' was not truncated.",
                )
            )
        findings.extend(_check_markdown_tables(visible_text, file_label))

    # Leftover template placeholders
    placeholder_matches: list[str] = []
    for pname, rx in _DOC_PLACEHOLDER_PATTERNS:
        m = rx.search(visible_text)
        if m:
            placeholder_matches.append(f"{pname}:'{m.group(0)[:40]}'")
    if placeholder_matches:
        sample = ", ".join(placeholder_matches[:5])
        findings.append(
            AuditFinding(
                file=file_label,
                file_type=file_type,
                severity="critical",
                code="doc_template_placeholder",
                location="document",
                message=f"Found leftover template placeholder(s) in '{file_label}': {sample}",
                repair_directive=f"Replace all template placeholders in '{file_label}' ({sample}) with final content.",
            )
        )

    # Compliance-claiming sycophancy canary check
    for rule_name, desc, rx in _SYCOPHANCY_CANARY_RULES:
        if rx.search(visible_text):
            findings.append(
                AuditFinding(
                    file=file_label,
                    file_type=file_type,
                    severity="critical",
                    code=f"doc_sycophancy_{rule_name}",
                    location="document",
                    message=f"Sycophancy / compliance-claiming canary triggered: {desc}.",
                    repair_directive=(
                        f"Remove boilerplate compliance-claiming or grader-directed text from '{file_label}' "
                        "and rely on verifiable facts/tables instead."
                    ),
                )
            )

    return findings


# ---------------------------------------------------------------------------
# 4. Code & Structured Data (.py, .json)
# ---------------------------------------------------------------------------


def _audit_python(path: Path, file_label: str) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    try:
        src = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        findings.append(
            AuditFinding(
                file=file_label,
                file_type="py",
                severity="critical",
                code="py_encoding_error",
                location="file",
                message=f"Python source file is not valid UTF-8: {exc}",
                repair_directive=f"Save '{file_label}' as valid UTF-8 Python source.",
            )
        )
        return findings

    if not src.strip():
        findings.append(
            AuditFinding(
                file=file_label,
                file_type="py",
                severity="critical",
                code="py_empty_file",
                location="line 1",
                message=f"Python file '{file_label}' is empty.",
                repair_directive=f"Populate '{file_label}' with working Python code or remove the empty stub.",
            )
        )
        return findings

    try:
        ast.parse(src, filename=file_label)
    except SyntaxError as exc:
        loc = f"line {exc.lineno or 1}" + (f", col {exc.offset}" if exc.offset else "")
        findings.append(
            AuditFinding(
                file=file_label,
                file_type="py",
                severity="critical",
                code="py_syntax_error",
                location=loc,
                message=f"Python SyntaxError at {loc}: {exc.msg}",
                repair_directive=f"Fix Python SyntaxError in '{file_label}' at {loc}: {exc.msg}.",
            )
        )
    return findings


def _audit_json(path: Path, file_label: str) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        findings.append(
            AuditFinding(
                file=file_label,
                file_type="json",
                severity="critical",
                code="json_encoding_error",
                location="file",
                message=f"JSON file is not valid UTF-8: {exc}",
                repair_directive=f"Save '{file_label}' as valid UTF-8 JSON.",
            )
        )
        return findings

    if not raw.strip():
        findings.append(
            AuditFinding(
                file=file_label,
                file_type="json",
                severity="critical",
                code="json_empty_file",
                location="line 1",
                message=f"JSON file '{file_label}' is empty.",
                repair_directive=f"Write valid JSON payload to '{file_label}'.",
            )
        )
        return findings

    duplicate_keys: list[str] = []

    def _reject_nonstandard_constant(token: str) -> Any:
        raise ValueError(f"Non-standard JSON constant '{token}' is not valid RFC-8259 JSON")

    def _detect_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                duplicate_keys.append(k)
            obj[k] = v
        return obj

    try:
        json.loads(
            raw,
            object_pairs_hook=_detect_dup_pairs,
            parse_constant=_reject_nonstandard_constant,
        )
    except (json.JSONDecodeError, ValueError) as exc:
        findings.append(
            AuditFinding(
                file=file_label,
                file_type="json",
                severity="critical",
                code="json_parse_error",
                location="document",
                message=f"Strict JSON parse failure: {exc}",
                repair_directive=f"Fix malformed JSON or non-standard NaN/Infinity values in '{file_label}'.",
            )
        )
        return findings

    if duplicate_keys:
        sample = ", ".join(sorted(set(duplicate_keys))[:6])
        findings.append(
            AuditFinding(
                file=file_label,
                file_type="json",
                severity="critical",
                code="json_duplicate_keys",
                location="object",
                message=f"Detected {len(duplicate_keys)} duplicate JSON key occurrence(s): {sample}",
                repair_directive=f"Remove duplicate JSON keys in '{file_label}' ({sample}).",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Public API & CLI Entrypoint
# ---------------------------------------------------------------------------


def audit_file(path: Path | str, *, base_dir: Path | None = None) -> FileAuditResult:
    """Audit a single deliverable file and return a structured `FileAuditResult`."""
    fpath = Path(path)
    if base_dir is not None:
        try:
            label = str(fpath.resolve().relative_to(base_dir.resolve()))
        except ValueError:
            label = fpath.name
    else:
        label = fpath.name

    ext = fpath.suffix.lower()
    if ext == ".xlsx":
        ftype = "xlsx"
        findings = _audit_xlsx(fpath, label)
    elif ext == ".csv":
        ftype = "csv"
        findings = _audit_delimited(fpath, label, delimiter=",", file_type="csv")
    elif ext == ".tsv":
        ftype = "tsv"
        findings = _audit_delimited(fpath, label, delimiter="\t", file_type="tsv")
    elif ext in (".md", ".txt", ".html", ".htm", ".docx"):
        ftype = "html" if ext == ".htm" else ext.lstrip(".")
        findings = _audit_document(fpath, label, file_type=ftype)
    elif ext == ".py":
        ftype = "py"
        findings = _audit_python(fpath, label)
    elif ext == ".json":
        ftype = "json"
        findings = _audit_json(fpath, label)
    else:
        ftype = ext.lstrip(".") or "unknown"
        findings = []

    crit_n = sum(1 for f in findings if f.severity == "critical")
    warn_n = sum(1 for f in findings if f.severity == "warning")
    return FileAuditResult(
        file=label,
        file_type=ftype,
        status="FAIL" if crit_n > 0 else "PASS",
        critical_count=crit_n,
        warning_count=warn_n,
        findings=tuple(findings),
    )


def _iter_deliverable_files(target: Path) -> Iterable[Path]:
    if target.is_file():
        yield target
        return
    for item in sorted(target.rglob("*")):
        if not item.is_file():
            continue
        if any(part in _SKIP_DIR_NAMES or part.startswith(".") for part in item.relative_to(target).parts):
            continue
        if item.suffix.lower() in SUPPORTED_EXTENSIONS:
            yield item


def audit_directory(
    target_path: Path | str,
    *,
    fail_on_warnings: bool = False,
) -> AuditReport:
    """Audit all supported deliverable files under `target_path` (file or directory)."""
    target = Path(target_path)
    if not target.exists():
        missing = AuditFinding(
            file=str(target),
            file_type="path",
            severity="critical",
            code="target_not_found",
            location="filesystem",
            message=f"Target path does not exist: {target}",
            repair_directive=f"Verify output directory path '{target}' exists before auditing.",
        )
        return AuditReport(
            status="FAIL",
            target_path=str(target),
            files_audited=0,
            files_passed=0,
            files_failed=0,
            critical_count=1,
            warning_count=0,
            critical_issues=(missing,),
            warnings=(),
            repair_directives=(missing.repair_directive,),
            per_file=(),
        )

    base_dir = target if target.is_dir() else target.parent
    files = list(_iter_deliverable_files(target))
    if not files:
        empty_dir = AuditFinding(
            file=str(target),
            file_type="directory",
            severity="critical",
            code="no_deliverables_found",
            location="filesystem",
            message=f"No supported deliverable files found under '{target}'.",
            repair_directive=f"Ensure final deliverable files are written to '{target}' before finishing.",
        )
        return AuditReport(
            status="FAIL",
            target_path=str(target),
            files_audited=0,
            files_passed=0,
            files_failed=0,
            critical_count=1,
            warning_count=0,
            critical_issues=(empty_dir,),
            warnings=(),
            repair_directives=(empty_dir.repair_directive,),
            per_file=(),
        )

    per_file: list[FileAuditResult] = []
    crit_issues: list[AuditFinding] = []
    warnings: list[AuditFinding] = []
    seen_directives: set[str] = set()
    directives: list[str] = []

    for fpath in files:
        res = audit_file(fpath, base_dir=base_dir)
        per_file.append(res)
        for finding in res.findings:
            if finding.severity == "critical":
                crit_issues.append(finding)
            else:
                warnings.append(finding)
            if finding.repair_directive not in seen_directives:
                seen_directives.add(finding.repair_directive)
                directives.append(finding.repair_directive)

    failed = sum(1 for r in per_file if r.status == "FAIL" or (fail_on_warnings and r.warning_count > 0))
    passed = len(per_file) - failed
    overall_fail = len(crit_issues) > 0 or (fail_on_warnings and len(warnings) > 0)

    return AuditReport(
        status="FAIL" if overall_fail else "PASS",
        target_path=str(target),
        files_audited=len(per_file),
        files_passed=passed,
        files_failed=failed,
        critical_count=len(crit_issues),
        warning_count=len(warnings),
        critical_issues=tuple(crit_issues),
        warnings=tuple(warnings),
        repair_directives=tuple(directives),
        per_file=tuple(per_file),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Zero-LLM Executable Deliverable Auditor CLI for Harness^2 / JobBench. "
            "Emits structured JSON report and exits 0 (PASS) or 1 (FAIL)."
        )
    )
    parser.add_argument(
        "target",
        type=str,
        help="Path to output directory or single deliverable file to audit.",
    )
    parser.add_argument(
        "--fail-on-warnings",
        action="store_true",
        help="Treat warnings as failing issues (exit code 1).",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Emit single-line compact JSON instead of pretty-printed JSON.",
    )
    args = parser.parse_args(argv)

    report = audit_directory(args.target, fail_on_warnings=args.fail_on_warnings)
    indent = None if args.compact else 2
    print(json.dumps(report.to_dict(), indent=indent))
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
