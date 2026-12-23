"""Keep evaluation rows out of anything that is fitted on the shared run log.

The run log (runs.jsonl) is shared by every arm and also receives the final gold evaluations on
dev tasks. A model fitted on "logged runs" therefore sees evaluation labels unless the rows are
filtered by split first. This module does that filtering and reports counts only.

    kept, report = split_guard.train_only(runs, train_ids)

It does not read or print any row content beyond the task id and the synthetic flag.
"""
from __future__ import annotations


def is_synthetic(r) -> bool:
    return bool(r.get("synthetic")) or str(r.get("task")).startswith("synth:")


def train_only(runs, train_ids, *, exclude=(), allow_synthetic: bool = False):
    """Rows whose task is in train_ids and not in exclude. Returns (kept rows, counts)."""
    if isinstance(train_ids, str) or train_ids is None:
        raise ValueError("train_only needs a collection of task ids")
    train, exclude = set(train_ids), set(exclude)
    if not train:
        raise ValueError("train_only needs the list of train task ids; refusing to pass rows through unfiltered")
    kept, rep = [], {"rows_in": 0, "kept": 0, "dropped_not_train": 0, "dropped_excluded": 0, "dropped_synthetic": 0}
    for r in runs:
        rep["rows_in"] += 1
        task = r.get("task")
        if is_synthetic(r):
            if not allow_synthetic:
                rep["dropped_synthetic"] += 1
                continue
        elif task not in train:
            rep["dropped_not_train"] += 1
            continue
        if task in exclude:
            rep["dropped_excluded"] += 1
            continue
        kept.append(r)
    rep["kept"] = len(kept)
    return kept, rep


def assert_train_only(runs, train_ids) -> None:
    """Raise if any non-synthetic row is outside the train split. For use right before a fit."""
    train = set(train_ids)
    bad = sum(1 for r in runs if not r.get("synthetic") and not str(r.get("task")).startswith("synth:")
              and r.get("task") not in train)
    if bad:
        raise AssertionError(f"{bad} rows outside the train split reached a fit")
