"""Run AutomationBench with a harness addendum appended to every domain's system prompt.

The "harness" being compared is the text the agent gets on top of AutomationBench's own system prompt. Everything
else (model, tools, step cap, scorer) stays AutomationBench's. No AutomationBench file is edited: the prompt is
patched in memory before the CLI runs.

  uv run --project path/to/AutomationBench python run_arm.py --harness harnesses/stock.txt -- \
      --model claude-haiku-4-5-20251001 --domains operations --export-json runs/stock_s1.json

Everything after `--` is passed to AutomationBench's `auto-bench` unchanged.
"""
from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

DOMAINS = ["sales", "marketing", "operations", "support", "finance", "hr", "simple"]


def patch(addendum: str) -> list[str]:
    patched = []
    if not addendum.strip():
        return patched
    for d in DOMAINS:
        mod = importlib.import_module(f"automationbench.domains.{d}.tasks")
        base = getattr(mod, "SYSTEM_PROMPT")
        new = base + "\n\n" + addendum.strip()
        setattr(mod, "SYSTEM_PROMPT", new)
        # Task builders read the module global at call time; also replace any copies already built.
        for name in dir(mod):
            obj = getattr(mod, name)
            if isinstance(obj, (list, tuple)):
                for t in obj:
                    if isinstance(t, dict):
                        for m in t.get("prompt", []):
                            if m.get("role") == "system" and m.get("content") == base:
                                m["content"] = new
        patched.append(d)
    return patched


def main() -> None:
    if "--" not in sys.argv:
        sys.exit("usage: run_arm.py --harness FILE -- <auto-bench args>")
    i = sys.argv.index("--")
    ap = argparse.ArgumentParser()
    ap.add_argument("--harness", required=True)
    a = ap.parse_args(sys.argv[1:i])
    text = Path(a.harness).read_text()
    done = patch(text)
    print(f"[run_arm] harness {a.harness}: {len(text.split())} words appended to {done or 'no'} domains", file=sys.stderr)
    from automationbench.scripts import eval as ab_eval
    sys.argv = ["auto-bench"] + sys.argv[i + 1:]
    ab_eval.main()


if __name__ == "__main__":
    main()
