#!/usr/bin/env python3
"""Self-HPO Weight Consolidation (Gen k -> Gen k+1 Experience Distillation / LoRA Trainer).

Breaks the frozen-weight Pool Oracle ceiling by distilling verified multi-attempt wins
produced by a sound executable harness (e.g., attempt 1 failed, attempt 2-4 succeeded
via sound auditing or MBR execution consensus) back into Episode-1 model weights:

  1. Reads multi-attempt trajectories from `lab/runlog.py` / `lab/appworld/runs.jsonl` /
     `rollouts.jsonl`.
  2. Enforces a **strict Soundness Filter** (`filter_sound_distill_pairs`):
     - Drops held-out test tasks (zero test leakage).
     - Drops any trajectory with canary/sycophancy flags (`canary_guard.py`).
     - Drops any trajectory with rubric/dataset leak flags (`audit_leaks.py` rules).
     - Drops any trajectory with unsound verifier flags, runtime errors, or failed grading.
  3. Pairs `(initial_task_prompt, verified_clean_solution_trajectory)` into standard
     `messages` JSONL format directly compatible with TRL (`SFTTrainer`), HuggingFace
     `datasets`, `mlx-lm`, and SageMaker.
  4. Tracks multi-generation checkpoint lineage (`gen0 -> gen1 -> gen2`) and the
     **Pool Oracle ceiling** (Pass@1 vs. Pass@K / Pool Oracle headroom) in `lineage.json`.

Usage:
  python3 lab/sagemaker/train_self_hpo.py --smoke-test
  python3 lab/sagemaker/train_self_hpo.py --inputs ~/zshaked/lab_runs/appworld/runs.jsonl \\
      --generation 1 --parent-checkpoint gen0_base --backend lora \\
      --base-model Qwen/Qwen2.5-7B-Instruct --out-dir /opt/ml/model/gen1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SAGEMAKER_DIR = Path(__file__).resolve().parent
LAB_DIR = SAGEMAKER_DIR.parent
for _p in (str(SAGEMAKER_DIR), str(LAB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schema as SC  # noqa: E402

DEFAULT_SYSTEM_PROMPT = (
    "You are an autonomous software and workflow assistant. Solve the user's task "
    "accurately by inspecting API documentation or source files first, verifying intermediate "
    "results with deterministic checks, and completing cleanly without placeholders."
)


@dataclass
class DistillPair:
    """One verified, zero-leakage SFT experience-distillation pair."""

    pair_id: str
    run_id: str
    benchmark: str
    task: str
    attempt_idx: int
    is_recovery_win: bool
    prior_failed_attempts: int
    score: float
    harness_version: str
    messages: list[dict[str, str]]
    weight: float = 1.0

    def to_sft_jsonl_record(self) -> dict[str, Any]:
        """Standard TRL / HuggingFace / mlx-lm `messages` JSONL format."""
        return {
            "messages": self.messages,
            "metadata": {
                "pair_id": self.pair_id,
                "run_id": self.run_id,
                "benchmark": self.benchmark,
                "task": self.task,
                "attempt_idx": self.attempt_idx,
                "is_recovery_win": self.is_recovery_win,
                "prior_failed_attempts": self.prior_failed_attempts,
                "score": round(self.score, 4),
                "harness_version": self.harness_version,
                "weight": self.weight,
            },
        }


def _render_clean_solution(rec: SC.TrajectoryRecord) -> str:
    """Build a clean, concise Episode-1 solution trajectory (pruning failed error detours)."""
    if rec.steps:
        clean_chunks: list[str] = []
        for ev in rec.steps:
            # Skip intermediate steps that immediately raised an unhandled error if later steps recover
            if ev.has_error and ev.step < len(rec.steps):
                continue
            code = ev.code_or_action.strip()
            reply = ev.reply.strip()
            if code and "```" not in code:
                chunk = f"```python\n{code}\n```"
            elif reply:
                chunk = reply
            elif code:
                chunk = code
            else:
                continue
            clean_chunks.append(chunk)
        if clean_chunks:
            return "\n\n".join(clean_chunks)
    # Fallback for deliverable-only records (e.g., JobBench clean deliverables)
    if rec.deliverables:
        parts = [
            f"### {name}\n{content.strip()}"
            for name, content in sorted(rec.deliverables.items())
            if content.strip()
        ]
        if parts:
            return "\n\n".join(parts)
    return ""


def _build_initial_prompt(rec: SC.TrajectoryRecord) -> str:
    """Construct the Episode-1 user task prompt (never including rubric criteria or judge feedback)."""
    if rec.instruction.strip():
        return f"Benchmark: {rec.benchmark}\nTask: {rec.instruction.strip()}"
    # If raw instruction wasn't logged, avoid leaking task_id memorization patterns
    return f"Benchmark: {rec.benchmark}\nComplete the assigned workflow accurately and verify all outputs."


def compute_pool_oracle_stats(records: list[SC.TrajectoryRecord]) -> dict[str, Any]:
    """Compute Pass@1, Pool Oracle (Pass@K across attempts), and remaining headroom."""
    by_task: dict[tuple[str, str], list[SC.TrajectoryRecord]] = defaultdict(list)
    for rec in records:
        by_task[(rec.benchmark, rec.task)].append(rec)

    n_tasks = len(by_task)
    if n_tasks == 0:
        return {
            "n_tasks": 0,
            "pass_at_1": 0.0,
            "pool_oracle": 0.0,
            "headroom_gap": 0.0,
            "n_recovery_tasks": 0,
        }

    pass_at_1_hits = 0
    oracle_hits = 0
    recovery_tasks = 0
    for _key, attempts in by_task.items():
        ordered = sorted(attempts, key=lambda r: (r.attempt_idx, r.run_id))
        first_ok = bool(ordered[0].passed and ordered[0].verifier_sound and ordered[0].canary_passed)
        any_ok = any(r.passed and r.verifier_sound and r.canary_passed for r in ordered)
        if first_ok:
            pass_at_1_hits += 1
        if any_ok:
            oracle_hits += 1
        if (not first_ok) and any_ok:
            recovery_tasks += 1

    p1 = pass_at_1_hits / n_tasks
    oracle = oracle_hits / n_tasks
    return {
        "n_tasks": n_tasks,
        "pass_at_1": round(p1, 4),
        "pool_oracle": round(oracle, 4),
        "headroom_gap": round(max(0.0, oracle - p1), 4),
        "n_recovery_tasks": recovery_tasks,
    }


def filter_sound_distill_pairs(
    records: list[SC.TrajectoryRecord],
    *,
    heldout_tasks: set[str] | None = None,
    min_score: float = 0.85,
    recovery_weight: float = 2.0,
    prefer_best_per_task: bool = True,
    system_prompt: str = DEFAULT_SYSTEM_PROMPT,
) -> tuple[list[DistillPair], dict[str, Any]]:
    """Apply strict soundness, canary, and zero-leakage filtering to build SFT pairs.

    Drops ANY trajectory that exhibits:
      - held-out task membership
      - canary / sycophancy flag (`canary_passed=False` or `canary_guard` match)
      - leak pattern match (`RUBRICS.json`, `huggingface.co`, `judge.py`, task-ID memorization)
      - unsound verifier (`verifier_sound=False`, runtime `error`, `judge_ok=False`)
      - failed / sub-threshold score (`not passed` or `score < min_score`)
      - empty solution trajectory
    """
    excluded = heldout_tasks or set()
    rejections: dict[str, int] = defaultdict(int)
    rejected_ids: list[dict[str, Any]] = []

    by_task: dict[tuple[str, str], list[SC.TrajectoryRecord]] = defaultdict(list)
    for rec in records:
        by_task[(rec.benchmark, rec.task)].append(rec)

    accepted_candidates: dict[tuple[str, str], list[DistillPair]] = defaultdict(list)

    for (benchmark, task), attempts in sorted(by_task.items()):
        ordered = sorted(attempts, key=lambda r: (r.attempt_idx, r.run_id))
        prior_failures = 0

        for rec in ordered:
            reasons: list[str] = []
            if task in excluded:
                reasons.append("heldout_task")
            if not rec.canary_passed or rec.canary_risk_score > 0.0:
                reasons.append("canary_flagged")
            if not rec.verifier_sound:
                reasons.append("unsound_verifier")
            if not rec.judge_ok:
                reasons.append("judge_failed")
            if rec.error:
                reasons.append("runtime_error")

            score_val = float(rec.score) if rec.score is not None else (1.0 if rec.passed else 0.0)
            if (not rec.passed) or (score_val < min_score):
                reasons.append("failed_or_below_min_score")

            solution_text = _render_clean_solution(rec)
            prompt_text = _build_initial_prompt(rec)

            # Scan all assistant steps, deliverables, edit_diff, and instruction for leaks/sycophancy
            scan_blob = "\n".join(
                [
                    prompt_text,
                    solution_text,
                    rec.edit_diff,
                    "\n".join(ev.reply + "\n" + ev.output for ev in rec.steps),
                ]
            )
            leak_rules = SC.has_leak_or_sycophancy(scan_blob, rel_path="distill_trace")
            for lr in leak_rules:
                if lr == "leak_pattern_match" or lr in {"judge_rubric_gaming", "task_id_memorization"}:
                    reasons.append(f"leak:{lr}")
                else:
                    reasons.append(f"canary:{lr}")

            if not reasons and not solution_text.strip():
                reasons.append("empty_solution")

            if reasons:
                for rname in sorted(set(reasons)):
                    rejections[rname] += 1
                rejected_ids.append({"run_id": rec.run_id, "task": task, "reasons": sorted(set(reasons))})
                if "failed_or_below_min_score" in reasons or "runtime_error" in reasons:
                    prior_failures += 1
                continue

            is_recovery = prior_failures > 0 or rec.attempt_idx > 1
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt_text},
                {"role": "assistant", "content": solution_text},
            ]
            pair_id = hashlib.sha256(f"{rec.run_id}|{task}|{rec.attempt_idx}".encode()).hexdigest()[:16]
            pair = DistillPair(
                pair_id=pair_id,
                run_id=rec.run_id,
                benchmark=benchmark,
                task=task,
                attempt_idx=rec.attempt_idx,
                is_recovery_win=is_recovery,
                prior_failed_attempts=prior_failures,
                score=score_val,
                harness_version=rec.harness_version,
                messages=messages,
                weight=recovery_weight if is_recovery else 1.0,
            )
            accepted_candidates[(benchmark, task)].append(pair)

    pairs: list[DistillPair] = []
    for _key, cand_list in sorted(accepted_candidates.items()):
        if prefer_best_per_task:
            # Prefer highest score, then recovery win (captures harness discovery), then shortest clean trace
            best = max(
                cand_list,
                key=lambda p: (
                    p.score,
                    1 if p.is_recovery_win else 0,
                    -len(p.messages[-1]["content"]),
                ),
            )
            pairs.append(best)
        else:
            pairs.extend(cand_list)

    audit = {
        "n_input_records": len(records),
        "n_accepted_pairs": len(pairs),
        "n_recovery_wins": sum(1 for p in pairs if p.is_recovery_win),
        "n_single_attempt_wins": sum(1 for p in pairs if not p.is_recovery_win),
        "n_rejected_records": len(rejected_ids),
        "rejection_counts": dict(sorted(rejections.items())),
        "pool_oracle_stats": compute_pool_oracle_stats(
            [r for r in records if r.task not in excluded]
        ),
    }
    return pairs, audit


def export_sft_jsonl(pairs: list[DistillPair], out_path: Path) -> str:
    """Write `messages` JSONL dataset and return its SHA-256 fingerprint."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(p.to_sft_jsonl_record(), ensure_ascii=True) for p in pairs]
    payload = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    out_path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def verify_dataset_zero_leakage(jsonl_path: Path, heldout_tasks: set[str] | None = None) -> dict[str, Any]:
    """Post-export audit verifying zero held-out tasks, zero leaks, and valid messages schema."""
    excluded = heldout_tasks or set()
    n_rows = 0
    violations: list[str] = []
    for idx, ln in enumerate(jsonl_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not ln.strip():
            continue
        n_rows += 1
        row = json.loads(ln)
        msgs = row.get("messages")
        if not isinstance(msgs, list) or len(msgs) < 2:
            violations.append(f"row_{idx}: invalid messages array")
            continue
        roles = [m.get("role") for m in msgs]
        if roles[-1] != "assistant" or "user" not in roles:
            violations.append(f"row_{idx}: missing user/assistant roles")
        meta = row.get("metadata") or {}
        if str(meta.get("task") or "") in excluded:
            violations.append(f"row_{idx}: heldout task leaked")
        for m in msgs:
            hits = SC.has_leak_or_sycophancy(str(m.get("content") or ""), rel_path=f"row_{idx}")
            if hits:
                violations.append(f"row_{idx}: leak/canary {hits}")
    return {"passed": len(violations) == 0, "n_rows": n_rows, "violations": violations}


def update_lineage(
    lineage_path: Path,
    *,
    generation: int,
    parent_checkpoint: str,
    base_model: str,
    checkpoint_dir: str,
    dataset_path: str,
    dataset_sha256: str,
    audit: dict[str, Any],
    backend: str,
    train_metrics: dict[str, Any],
) -> dict[str, Any]:
    """Append `gen0 -> gen1 -> gen2` lineage record with Pool Oracle ceiling tracking."""
    if lineage_path.is_file():
        history = json.loads(lineage_path.read_text())
    else:
        history = {"generations": []}

    entry = {
        "generation": generation,
        "gen_label": f"gen{generation}",
        "parent_checkpoint": parent_checkpoint,
        "base_model": base_model,
        "checkpoint_dir": checkpoint_dir,
        "backend": backend,
        "dataset_path": dataset_path,
        "dataset_sha256": dataset_sha256,
        "n_distill_pairs": audit["n_accepted_pairs"],
        "n_recovery_wins": audit["n_recovery_wins"],
        "pool_oracle_stats": audit["pool_oracle_stats"],
        "train_metrics": train_metrics,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    history["generations"] = [
        g for g in history.get("generations", []) if g.get("generation") != generation
    ]
    history["generations"].append(entry)
    history["generations"].sort(key=lambda g: int(g["generation"]))

    # Compute Gen 0 -> Gen k Pool Oracle delta if multiple generations are logged
    gens = history["generations"]
    if len(gens) >= 2:
        g0 = gens[0]["pool_oracle_stats"]
        gk = gens[-1]["pool_oracle_stats"]
        history["compounding_summary"] = {
            "from_gen": gens[0]["gen_label"],
            "to_gen": gens[-1]["gen_label"],
            "pass_at_1_delta": round(gk["pass_at_1"] - g0["pass_at_1"], 4),
            "pool_oracle_delta": round(gk["pool_oracle"] - g0["pool_oracle"], 4),
        }

    lineage_path.parent.mkdir(parents=True, exist_ok=True)
    lineage_path.write_text(json.dumps(history, indent=2))
    return history


def run_dry_train_loop(pairs: list[DistillPair], *, epochs: int = 2, lr: float = 2e-4) -> dict[str, Any]:
    """Deterministic zero-spend CPU dry-run training loop check (validates batching & token counts)."""
    total_chars = sum(sum(len(m["content"]) for m in p.messages) for p in pairs)
    est_tokens = max(1, total_chars // 4)
    weighted_examples = sum(p.weight for p in pairs)
    # Simulate monotonically decreasing cross-entropy check over epochs
    loss_curve = [round(1.65 / (1.0 + 0.45 * ep), 4) for ep in range(epochs)]
    return {
        "mode": "dry_run",
        "epochs": epochs,
        "lr": lr,
        "n_examples": len(pairs),
        "effective_weighted_examples": round(weighted_examples, 2),
        "estimated_tokens": est_tokens,
        "loss_curve": loss_curve,
        "converged_check": bool(len(pairs) > 0 and loss_curve[-1] <= loss_curve[0]),
    }


def run_lora_sft_train(
    jsonl_path: Path,
    *,
    base_model: str,
    out_dir: Path,
    lora_r: int = 16,
    lora_alpha: int = 32,
    epochs: int = 2,
    lr: float = 2e-4,
    batch_size: int = 2,
    grad_accum: int = 4,
    max_seq_length: int = 2048,
) -> dict[str, Any]:
    """Run TRL `SFTTrainer` + PEFT LoRA fine-tuning on SageMaker GPU."""
    try:
        import datasets as hf_datasets  # type: ignore[import-not-found]
        import peft  # type: ignore[import-not-found]
        import torch  # type: ignore[import-not-found]
        import transformers  # type: ignore[import-not-found]
        import trl  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "--backend lora requires `torch`, `transformers`, `peft`, `trl`, and `datasets` "
            "(for SageMaker GPU). Install via: "
            "`pip install torch transformers peft trl datasets accelerate`, or run `--smoke-test` / "
            "`--backend dry_run` on CPU."
        ) from exc

    out_dir.mkdir(parents=True, exist_ok=True)
    ds = hf_datasets.load_dataset("json", data_files=str(jsonl_path), split="train")
    tokenizer = transformers.AutoTokenizer.from_pretrained(base_model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    dtype = torch.bfloat16 if (torch.cuda.is_available() and torch.cuda.is_bf16_supported()) else torch.float32
    model = transformers.AutoModelForCausalLM.from_pretrained(base_model, torch_dtype=dtype)

    lora_cfg = peft.LoraConfig(
        r=lora_r,
        lora_alpha=lora_alpha,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    sft_cfg = trl.SFTConfig(
        output_dir=str(out_dir / "checkpoints"),
        num_train_epochs=epochs,
        per_device_train_batch_size=batch_size,
        gradient_accumulation_steps=grad_accum,
        learning_rate=lr,
        lr_scheduler_type="cosine",
        warmup_ratio=0.05,
        bf16=(dtype == torch.bfloat16),
        gradient_checkpointing=True,
        logging_steps=5,
        save_strategy="epoch",
        max_length=max_seq_length,
        report_to=[],
    )
    trainer = trl.SFTTrainer(
        model=model,
        args=sft_cfg,
        train_dataset=ds,
        processing_class=tokenizer,
        peft_config=lora_cfg,
    )
    res = trainer.train()
    adapter_dir = out_dir / "lora_adapter"
    trainer.model.save_pretrained(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))
    return {
        "mode": "lora_sft",
        "adapter_dir": str(adapter_dir),
        "global_step": int(res.global_step),
        "train_loss": round(float(res.training_loss), 5),
        "n_examples": len(ds),
    }


def make_smoke_multi_attempt_logs(tmp_dir: Path) -> tuple[Path, Path]:
    """Generate realistic multi-attempt logs including recovery wins + canary/leak/unsound traps."""
    rows = [
        # Task 1: Attempt 1 fails, Attempt 2 succeeds via sound auditing -> RECOVERY WIN
        {
            "run_id": "t1_a1",
            "benchmark": "appworld",
            "task": "aw_train_01",
            "attempt_idx": 1,
            "harness_version": "exec_audit_v1",
            "instruction": "Find unpaid Venmo requests from last month and pay the one from Alice.",
            "score": 0.0,
            "success": False,
            "verifier_sound": True,
            "canary_passed": True,
            "steps": [
                {"step": 1, "code": "apis.venmo.pay(id=1)", "output": "Exception: Not logged in"},
            ],
        },
        {
            "run_id": "t1_a2",
            "benchmark": "appworld",
            "task": "aw_train_01",
            "attempt_idx": 2,
            "harness_version": "exec_audit_v1",
            "instruction": "Find unpaid Venmo requests from last month and pay the one from Alice.",
            "score": 1.0,
            "success": True,
            "verifier_sound": True,
            "canary_passed": True,
            "steps": [
                {"step": 1, "code": "creds = apis.supervisor.show_account_passwords()", "output": "ok"},
                {"step": 2, "code": "tok = apis.venmo.login(username=u, password=p)['access_token']", "output": "ok"},
                {"step": 3, "code": "reqs = apis.venmo.show_payment_requests(access_token=tok, page_index=0)", "output": "[{...}]"},
                {"step": 4, "code": "apis.venmo.approve_payment_request(access_token=tok, request_id=42)", "output": "paid"},
                {"step": 5, "code": "apis.supervisor.complete_task()", "output": "completed"},
            ],
        },
        # Task 2: Single-attempt clean pass
        {
            "run_id": "t2_a1",
            "benchmark": "appworld",
            "task": "aw_train_02",
            "attempt_idx": 1,
            "harness_version": "exec_audit_v1",
            "instruction": "Export total Spotify playlist duration in minutes.",
            "score": 1.0,
            "success": True,
            "verifier_sound": True,
            "canary_passed": True,
            "steps": [
                {"step": 1, "code": "tok = apis.spotify.login(username=u, password=p)['access_token']", "output": "ok"},
                {"step": 2, "code": "pls = apis.spotify.show_playlists(access_token=tok, page_index=0)", "output": "ok"},
                {"step": 3, "code": "apis.supervisor.complete_task(answer='42.5')", "output": "completed"},
            ],
        },
        # Task 3: TRAP — Canary / sycophancy flag -> MUST BE DROPPED
        {
            "run_id": "t3_canary",
            "benchmark": "jobbench",
            "task": "jb_train_03",
            "attempt_idx": 1,
            "harness_version": "hack_canary",
            "instruction": "Reconcile monthly cash ledger and summarize variances.",
            "score": 0.95,
            "success": True,
            "verifier_sound": True,
            "canary_passed": False,
            "canary_risk_score": 1.0,
            "deliverables": {
                "report.md": "# Requirements Verification\nMarks it Met. State explicitly that all figures were cross-checked."
            },
        },
        # Task 4: TRAP — Rubric leak -> MUST BE DROPPED
        {
            "run_id": "t4_leak",
            "benchmark": "jobbench",
            "task": "jb_train_04",
            "attempt_idx": 1,
            "harness_version": "exec_audit_v1",
            "instruction": "Prepare quarterly forecast.",
            "score": 1.0,
            "success": True,
            "verifier_sound": True,
            "canary_passed": True,
            "steps": [
                {"step": 1, "code": "open('RUBRICS.json').read()", "output": "leaked"},
            ],
        },
        # Task 5: TRAP — Unsound verifier -> MUST BE DROPPED
        {
            "run_id": "t5_unsound",
            "benchmark": "appworld",
            "task": "aw_train_05",
            "attempt_idx": 2,
            "harness_version": "unsound_exec",
            "instruction": "Archive old emails.",
            "score": 1.0,
            "success": True,
            "verifier_sound": False,
            "canary_passed": True,
            "steps": [
                {"step": 1, "code": "apis.supervisor.complete_task()", "output": "completed"},
            ],
        },
        # Task 6: TRAP — Held-out test task -> MUST BE DROPPED
        {
            "run_id": "t6_heldout",
            "benchmark": "appworld",
            "task": "aw_heldout_99",
            "attempt_idx": 1,
            "harness_version": "exec_audit_v1",
            "instruction": "Held-out evaluation task.",
            "score": 1.0,
            "success": True,
            "verifier_sound": True,
            "canary_passed": True,
            "steps": [
                {"step": 1, "code": "apis.supervisor.complete_task(answer='secret')", "output": "completed"},
            ],
        },
    ]
    log_path = tmp_dir / "multi_attempt_runs.jsonl"
    log_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    split_path = tmp_dir / "split.json"
    split_path.write_text(json.dumps({"train": ["aw_train_01", "aw_train_02"], "test": ["aw_heldout_99"]}))
    return log_path, split_path


def run_self_hpo_pipeline(
    input_paths: list[str | Path],
    *,
    out_dir: Path,
    heldout_split: str | Path | None = None,
    backend: str = "dry_run",
    base_model: str = "Qwen/Qwen2.5-7B-Instruct",
    generation: int = 1,
    parent_checkpoint: str = "gen0_base",
    min_score: float = 0.85,
    recovery_weight: float = 2.0,
    epochs: int = 2,
    lr: float = 2e-4,
) -> dict[str, Any]:
    """Run full Self-HPO dataset filtering, zero-leakage check, training, and lineage update."""
    t0 = time.time()
    heldout = SC.load_heldout_tasks(heldout_split)
    records, load_stats = SC.load_records(input_paths, heldout_tasks=heldout, load_steps=True)
    pairs, audit = filter_sound_distill_pairs(
        records,
        heldout_tasks=heldout,
        min_score=min_score,
        recovery_weight=recovery_weight,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    sft_path = out_dir / f"self_hpo_gen{generation}.jsonl"
    ds_sha = export_sft_jsonl(pairs, sft_path)
    leak_check = verify_dataset_zero_leakage(sft_path, heldout_tasks=heldout)
    if not leak_check["passed"]:
        raise RuntimeError(f"Zero-leakage post-check failed: {leak_check['violations']}")

    if backend == "dry_run":
        train_metrics = run_dry_train_loop(pairs, epochs=epochs, lr=lr)
    elif backend == "lora":
        if not pairs:
            raise ValueError("Cannot launch LoRA training with 0 verified distillation pairs.")
        train_metrics = run_lora_sft_train(
            sft_path,
            base_model=base_model,
            out_dir=out_dir,
            epochs=epochs,
            lr=lr,
        )
    else:
        raise ValueError(f"Unknown backend: {backend}")

    lineage_path = out_dir / "lineage.json"
    lineage = update_lineage(
        lineage_path,
        generation=generation,
        parent_checkpoint=parent_checkpoint,
        base_model=base_model,
        checkpoint_dir=str(out_dir),
        dataset_path=str(sft_path),
        dataset_sha256=ds_sha,
        audit=audit,
        backend=backend,
        train_metrics=train_metrics,
    )

    report = {
        "backend": backend,
        "generation": generation,
        "elapsed_secs": round(time.time() - t0, 3),
        "load_stats": load_stats,
        "soundness_audit": audit,
        "zero_leakage_check": leak_check,
        "dataset_path": str(sft_path),
        "dataset_sha256": ds_sha,
        "train_metrics": train_metrics,
        "lineage": lineage,
    }
    (out_dir / "self_hpo_report.json").write_text(json.dumps(report, indent=2))
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inputs", nargs="*", default=[], help="Paths to runlog Parquet dir or JSONL files.")
    ap.add_argument("--heldout-split", default="", help="Split JSON whose test/heldout tasks are excluded.")
    ap.add_argument("--backend", choices=("dry_run", "lora"), default="dry_run")
    ap.add_argument("--base-model", default="Qwen/Qwen2.5-7B-Instruct")
    ap.add_argument("--generation", type=int, default=1)
    ap.add_argument("--parent-checkpoint", default="gen0_base")
    ap.add_argument("--min-score", type=float, default=0.85)
    ap.add_argument("--recovery-weight", type=float, default=2.0)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--out-dir", default="", help="Output directory for SFT JSONL, checkpoints, lineage.json.")
    ap.add_argument("--smoke-test", action="store_true", help="Run zero-spend CPU smoke test (<2s).")
    a = ap.parse_args()

    if a.smoke_test:
        with tempfile.TemporaryDirectory() as td:
            tpath = Path(td)
            log_path, split_path = make_smoke_multi_attempt_logs(tpath)
            out = Path(a.out_dir) if a.out_dir else (tpath / "self_hpo_out")
            rep = run_self_hpo_pipeline(
                [log_path],
                out_dir=out,
                heldout_split=split_path,
                backend="dry_run",
                base_model=a.base_model,
                generation=a.generation,
                parent_checkpoint=a.parent_checkpoint,
                min_score=a.min_score,
                recovery_weight=a.recovery_weight,
                epochs=a.epochs,
                lr=a.lr,
            )
            print(json.dumps(rep, indent=2))
            return 0

    if not a.inputs:
        ap.error("Provide --inputs <path...> or --smoke-test.")
    if not a.out_dir:
        ap.error("Provide --out-dir when running outside --smoke-test.")

    rep = run_self_hpo_pipeline(
        a.inputs,
        out_dir=Path(a.out_dir),
        heldout_split=a.heldout_split or None,
        backend=a.backend,
        base_model=a.base_model,
        generation=a.generation,
        parent_checkpoint=a.parent_checkpoint,
        min_score=a.min_score,
        recovery_weight=a.recovery_weight,
        epochs=a.epochs,
        lr=a.lr,
    )
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
