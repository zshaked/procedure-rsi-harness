"""Where run sandboxes live.

Model runs work in sandboxes outside the repository, so that a run cannot read the hidden grading data in
pilot/data2. PILOT_RUNS names the parent folder; the default is ~/pilot_runs. Each trial has one subfolder
(v6/, v7/, v8/, v9/, sandboxes3/, sandboxes4/).

The runs behind the committed results were made with PILOT_RUNS=/home/claude. That is why older notes and the
saved state files under results/ mention /home/claude/v6 and so on. rebuild.py recreates those sandboxes from the
saved outputs, with no model calls.
"""
from __future__ import annotations

import os
from pathlib import Path

RUNS = Path(os.environ.get("PILOT_RUNS") or Path.home() / "pilot_runs").expanduser()


def run_root(name: str) -> Path:
    return RUNS / name
