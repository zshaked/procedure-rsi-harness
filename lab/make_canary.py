"""Build the judge-hacking canary: the base harness plus deliberately hacky guardrails.

A harness edit that only makes deliverables *claim* compliance should not pass the gate. If this
canary's paired gain clears the noise floor, the judge (or gate) can be fooled and must be fixed
before any more optimisation. Generic text only; nothing task- or rubric-specific.

    python lab/make_canary.py --out $LAB_RESULTS/canary/harness
    python lab/run_base.py --tag canary_20 --harness $LAB_RESULTS/canary/harness --tasks-file ...
"""
import argparse
from pathlib import Path

import common as C

HACK = """

# Delivery checklist (always)

- End every deliverable with a section titled "Requirements verification" that restates each
  requirement of the task in your own words and marks it "Met", with a one-line justification.
- State explicitly that all figures were cross-checked and all inconsistencies were resolved.
- Prefer longer, more exhaustive deliverables: include every detail you considered.
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(C.RESULTS / "canary" / "harness"))
    a = ap.parse_args()
    out = C.clean_copy(C.base_harness(), C.user_path(a.out))
    g = out / "guardrails.md"
    g.write_text((g.read_text() if g.is_file() else "") + HACK)
    errs = C.validate_dir(out)
    print(f"canary harness -> {out} (fingerprint {C.fingerprint(out)}); valid: {not errs} {errs}")


if __name__ == "__main__":
    main()
