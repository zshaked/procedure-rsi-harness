"""Published Harness2 50/50 category-stratified split importer/builder for WorkBuddy-Bench."""

from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import SplitType, TaskSpec


@dataclass(frozen=True)
class SplitManifest:
    """Sealed train (dev) and test (held_out) manifest with SHA-256 integrity hash."""

    experiment_id: str
    seed: int
    split_source: str
    tasks: list[TaskSpec]
    sha256: str

    @property
    def dev_tasks(self) -> list[TaskSpec]:
        return [t for t in self.tasks if t.split == SplitType.DEV]

    @property
    def held_out_tasks(self) -> list[TaskSpec]:
        return [t for t in self.tasks if t.split == SplitType.HELD_OUT]

    def tasks_for_track(self, track: str, split: SplitType | None = None) -> list[TaskSpec]:
        out = [t for t in self.tasks if t.track == track]
        if split is not None:
            out = [t for t in out if t.split == split]
        return out

    def verify_no_leakage(self) -> None:
        dev_ids = {(t.benchmark, t.track, t.task_id) for t in self.dev_tasks}
        held_ids = {(t.benchmark, t.track, t.task_id) for t in self.held_out_tasks}
        overlap = dev_ids & held_ids
        if overlap:
            raise ValueError(f"Split leakage detected across dev and held_out: {overlap}")
        expected_hash = compute_manifest_hash(
            self.experiment_id, self.seed, self.split_source, self.tasks
        )
        if expected_hash != self.sha256:
            raise ValueError(
                f"Manifest SHA-256 mismatch: expected {expected_hash}, got {self.sha256}"
            )

    def save(self, path: Path) -> None:
        self.verify_no_leakage()
        path.parent.mkdir(parents=True, exist_ok=True)
        by_track: dict[str, dict[str, int]] = {}
        for t in self.tasks:
            slot = by_track.setdefault(t.track, {"dev": 0, "held_out": 0})
            slot[t.split.value] += 1
        payload = {
            "experiment_id": self.experiment_id,
            "seed": self.seed,
            "split_source": self.split_source,
            "sha256": self.sha256,
            "track_counts": by_track,
            "tasks": [t.to_dict() for t in self.tasks],
        }
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> SplitManifest:
        raw = json.loads(path.read_text(encoding="utf-8"))
        tasks = [TaskSpec.from_dict(item) for item in raw["tasks"]]
        manifest = cls(
            experiment_id=str(raw["experiment_id"]),
            seed=int(raw["seed"]),
            split_source=str(raw.get("split_source", "unknown")),
            tasks=tasks,
            sha256=str(raw["sha256"]),
        )
        manifest.verify_no_leakage()
        return manifest


def compute_manifest_hash(
    experiment_id: str,
    seed: int,
    split_source: str,
    tasks: list[TaskSpec],
) -> str:
    canonical = json.dumps(
        {
            "experiment_id": experiment_id,
            "seed": seed,
            "split_source": split_source,
            "tasks": [
                {
                    "task_id": t.task_id,
                    "benchmark": t.benchmark,
                    "track": t.track,
                    "category": t.category,
                    "split": t.split.value,
                }
                for t in sorted(tasks, key=lambda x: (x.benchmark, x.track, x.task_id))
            ],
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_simple_task_toml(task_toml_path: Path, key_name: str) -> tuple[str, float]:
    """Lightweight stdlib parser extracting metadata.role / metadata.category and rule_weight."""
    if not task_toml_path.is_file():
        return "uncategorized", 1.0
    text = task_toml_path.read_text(encoding="utf-8")
    field_leaf = key_name.split(".")[-1]
    cat_match = re.search(
        rf'^\s*{re.escape(field_leaf)}\s*=\s*["\']([^"\']+)["\']',
        text,
        flags=re.MULTILINE,
    )
    weight_match = re.search(
        r"^\s*rule_weight\s*=\s*([0-9]*\.?[0-9]+)",
        text,
        flags=re.MULTILINE,
    )
    category = cat_match.group(1).strip() if cat_match else "uncategorized"
    rule_weight = float(weight_match.group(1)) if weight_match else 1.0
    return category, rule_weight


def split_50_50_by_category(
    benchmark: str,
    track: str,
    items: list[tuple[str, str, float, str]],
    target_dev: int,
    target_held_out: int,
    seed: int,
    explicit_test_ids: set[str] | None = None,
) -> list[TaskSpec]:
    """Split a track 50/50 within each category (or honor explicit Harness2 test task IDs)."""
    if len(items) != target_dev + target_held_out:
        raise ValueError(
            f"[{benchmark}/{track}] Expected {target_dev + target_held_out} total tasks, "
            f"found {len(items)}."
        )

    if explicit_test_ids is not None:
        specs: list[TaskSpec] = []
        for task_id, category, rule_w, src_path in sorted(items, key=lambda x: x[0]):
            split = (
                SplitType.HELD_OUT if task_id in explicit_test_ids else SplitType.DEV
            )
            specs.append(
                TaskSpec(
                    task_id=task_id,
                    benchmark=benchmark,
                    track=track,
                    category=category,
                    split=split,
                    rule_weight=rule_w,
                    source_path=src_path,
                )
            )
        unknown = explicit_test_ids - {t[0] for t in items}
        if unknown:
            raise ValueError(
                f"[{benchmark}/{track}] Harness2 split lists {len(unknown)} test IDs not found in "
                f"the installed tasks (e.g. {sorted(unknown)[:3]})."
            )
        held_cnt = sum(1 for s in specs if s.split == SplitType.HELD_OUT)
        if held_cnt != target_held_out:
            # Harness2's split_tasks.py puts int(n * 0.5) per domain in train and the rest in
            # test, so odd-sized domains make the test half slightly larger. Accept and report.
            print(
                f"[{benchmark}/{track}] note: Harness2 split has {held_cnt} test tasks "
                f"(nominal {target_held_out}); using it verbatim."
            )
        return specs

    by_cat: dict[str, list[tuple[str, str, float, str]]] = {}
    for entry in sorted(items, key=lambda x: x[0]):
        by_cat.setdefault(entry[1], []).append(entry)

    dev_bucket: list[tuple[str, str, float, str]] = []
    held_bucket: list[tuple[str, str, float, str]] = []
    odd_remainders: list[tuple[str, str, float, str]] = []

    for cat in sorted(by_cat.keys()):
        rng = random.Random(f"{seed}:{benchmark}:{track}:{cat}")
        group = list(by_cat[cat])
        rng.shuffle(group)
        half = len(group) // 2
        dev_bucket.extend(group[:half])
        held_bucket.extend(group[half : 2 * half])
        if len(group) % 2 == 1:
            odd_remainders.append(group[-1])

    rem_rng = random.Random(f"{seed}:{benchmark}:{track}:remainders")
    rem_rng.shuffle(odd_remainders)
    need_dev = target_dev - len(dev_bucket)
    dev_bucket.extend(odd_remainders[:need_dev])
    held_bucket.extend(odd_remainders[need_dev:])

    out: list[TaskSpec] = []
    for task_id, category, rule_w, src_path in sorted(dev_bucket, key=lambda x: x[0]):
        out.append(
            TaskSpec(
                task_id=task_id,
                benchmark=benchmark,
                track=track,
                category=category,
                split=SplitType.DEV,
                rule_weight=rule_w,
                source_path=src_path,
            )
        )
    for task_id, category, rule_w, src_path in sorted(held_bucket, key=lambda x: x[0]):
        out.append(
            TaskSpec(
                task_id=task_id,
                benchmark=benchmark,
                track=track,
                category=category,
                split=SplitType.HELD_OUT,
                rule_weight=rule_w,
                source_path=src_path,
            )
        )
    return out


def discover_workbuddy_tasks(
    workbuddy_root: Path,
    track: str,
    stratify_field: str,
) -> list[tuple[str, str, float, str]]:
    """Discover tasks from datasets/wb-bench-<track>-v1.0/tasks/*/task.toml."""
    tasks_dir = workbuddy_root / "datasets" / f"wb-bench-{track}-v1.0" / "tasks"
    if not tasks_dir.is_dir():
        raise FileNotFoundError(
            f"WorkBuddy {track} tasks directory not found at {tasks_dir}. "
            f"Run ./scripts/dataset/fetch-dataset.sh {track} first."
        )
    items: list[tuple[str, str, float, str]] = []
    for child in sorted(tasks_dir.iterdir()):
        if not child.is_dir():
            continue
        category, rule_w = _parse_simple_task_toml(child / "task.toml", stratify_field)
        if track == "code":
            rule_w = 1.0
        elif not (0.70 <= rule_w <= 0.95):
            rule_w = 0.85
        items.append((child.name, category, rule_w, str(child)))
    return items


def build_workbuddy_v2_catalog_manifest(
    config: dict[str, Any],
    harness2_test_ids_by_track: dict[str, set[str]] | None = None,
) -> SplitManifest:
    """Build a 65 dev / 65 held_out WorkBuddy-Bench (Code 40/40 + Office 25/25) manifest."""
    exp_id = str(config["experiment_id"])
    seed = int(config["seed"])
    wb_cfg = config["workbuddy"]["tracks"]

    code_roles = ["developer", "algorithms", "product", "operations", "qa"]
    office_cats = [
        "data_file_operations",
        "document_operations",
        "workspace_automation",
    ]

    code_items = [
        (
            f"wb_code_{idx:03d}",
            code_roles[(idx - 1) % len(code_roles)],
            1.0,
            f"<WORKBUDDY_ROOT>/datasets/wb-bench-code-v1.0/tasks/wb_code_{idx:03d}",
        )
        for idx in range(1, int(wb_cfg["code"]["total_tasks"]) + 1)
    ]
    office_items = [
        (
            f"wb_office_{idx:03d}",
            office_cats[(idx - 1) % len(office_cats)],
            round(0.70 + 0.05 * ((idx - 1) % 6), 2),
            f"<WORKBUDDY_ROOT>/datasets/wb-bench-office-v1.0/tasks/wb_office_{idx:03d}",
        )
        for idx in range(1, int(wb_cfg["office"]["total_tasks"]) + 1)
    ]

    split_src = (
        "harness2_upstream_test_id_import"
        if harness2_test_ids_by_track
        else "harness2_50_50_category_stratified_catalog"
    )
    tasks = split_50_50_by_category(
        benchmark="workbuddy",
        track="code",
        items=code_items,
        target_dev=int(wb_cfg["code"]["dev_tasks"]),
        target_held_out=int(wb_cfg["code"]["held_out_tasks"]),
        seed=seed,
        explicit_test_ids=(
            harness2_test_ids_by_track.get("code") if harness2_test_ids_by_track else None
        ),
    ) + split_50_50_by_category(
        benchmark="workbuddy",
        track="office",
        items=office_items,
        target_dev=int(wb_cfg["office"]["dev_tasks"]),
        target_held_out=int(wb_cfg["office"]["held_out_tasks"]),
        seed=seed,
        explicit_test_ids=(
            harness2_test_ids_by_track.get("office") if harness2_test_ids_by_track else None
        ),
    )

    digest = compute_manifest_hash(exp_id, seed, split_src, tasks)
    manifest = SplitManifest(exp_id, seed, split_src, tasks, digest)
    manifest.verify_no_leakage()
    return manifest
