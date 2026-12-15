
## Executable Deliverable Auditor (`scripts/deliverable_auditor.py`)

A zero-dependency Python verification script is bundled at `scripts/deliverable_auditor.py`.
Run it via bash before completing your final response:

```bash
python3 scripts/deliverable_auditor.py <output_dir>
```

It deterministically audits `.xlsx` (OOXML formula errors, broken ranges, empty sheets), `.csv`/`.tsv` (ragged widths, null spikes, duplicate keys, numeric placeholders), `.docx`/`.md`/`.txt`/`.html` (empty files, unresolved `TODO`/`TBD`/`[INSERT ...]` placeholders, broken tables), and `.py`/`.json` (syntax & duplicate-key checks), returning JSON `critical_issues` and concrete `repair_directives`.
