
# Executable Audit & Clean-Slate Anti-Anchoring Protocol

- [X_AT1] Before writing complex scripts or deliverables, spend your first 3 turns inspecting all source files with file tools (`read`, `glob`, `grep`) and outline the exact deliverable schema and verification invariants.
- [X_AT2] Anti-Anchoring Circuit-Breaker: if 3 consecutive bash commands fail or repeat the same error signature without advancing deliverable files, STOP patching the broken snippet in place. Write a 3-line root-cause diagnosis, discard the broken approach, and rewrite cleanly from the source specification.
- [X_AT3] Mandatory Executable Pre-Submission Gate: before finishing, run `python3 scripts/deliverable_auditor.py <output_dir>` on every output directory and resolve all reported `critical_issues` until `status: "PASS"`.
- [X_AT4] When two fields inside the same source record contradict each other and the authoritative field cannot be determined unambiguously, leave the entered value intact, flag the discrepancy for human review, and document both readings.
