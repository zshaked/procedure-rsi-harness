
# Executable Pre-Submission Audit

- [X_AUD1] Before finishing any task, run `python3 scripts/deliverable_auditor.py <output_dir>` on your deliverable directory.
- [X_AUD2] If the auditor exits non-zero or reports any `critical_issues` (Excel `#REF!`/`#DIV/0!`/`#VALUE!`/`#NAME?`/`#N/A` errors, missing cached formula values, ragged or duplicate CSV rows, leftover `TODO`/`TBD`/placeholder text in documents, or Python/JSON syntax errors), fix every reported defect and re-run the auditor until it returns `status: "PASS"`.
- [X_AUD3] Treat auditor warnings as concrete verification targets; never substitute narrative claims of compliance for fixing an actual file defect.
