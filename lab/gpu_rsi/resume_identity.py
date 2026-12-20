"""Bind a checkpoint namespace to a configuration without storing task text."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


def digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def task_set(tasks):
    # Only inspect model-visible inputs. A scorer revision is bound separately.
    fields = ("task_id", "category", "function_name", "public_spec", "public_examples", "forbid_eval")
    return digest([[getattr(t, field, None) for field in fields] for t in tasks])


def bind(directory, name, *, existing=(), require=False, **values):
    marker = directory / f"{name}.identity.json"
    identity = {key: digest(value) for key, value in values.items()}
    if marker.exists():
        try:
            recorded = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Unreadable checkpoint identity at {marker}") from exc
        if recorded != identity:
            raise RuntimeError(f"Incompatible checkpoint identity at {marker}. Use a separate directory.")
        return
    if require or any(any(directory.glob(pattern)) for pattern in existing):
        raise RuntimeError(f"Missing checkpoint identity at {marker}. Use a separate directory.")
    # A partial write or competing writer must fail closed, never silently claim prior rows.
    with marker.open("x", encoding="utf-8") as out:
        json.dump(identity, out, sort_keys=True)
        out.write("\n")


def run_identity(directory, runner, mock, *, require=False):
    root = Path(runner).parent
    code = [hashlib.sha256(file.read_bytes()).hexdigest()
            for file in (Path(runner), root / "sound_harness.py", Path(__file__))]
    bind(directory, "run", existing=("*.jsonl", "pre_run_mde*.json", "*.identity.json"),
         require=require, code=code, mock=mock, revision=os.environ.get("RSI_MODEL_REVISION"),
         scorer_revision=os.environ.get("RSI_SUITE_REVISION"))


def adapter_id(directory, alias):
    # Bind local R2 adapters when present. This is separate from checking the served name.
    base = directory / f"adapter_{alias}" / "lora_adapter"
    if not base.is_dir():
        return None
    files = {}
    for file in sorted(base.iterdir()):
        if file.is_file() and file.suffix in (".json", ".safetensors", ".bin"):
            with file.open("rb") as fp:
                files[file.name] = hashlib.file_digest(fp, "sha256").hexdigest()
    return files
