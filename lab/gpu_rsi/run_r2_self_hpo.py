#!/usr/bin/env python3
"""Stage R2 — Real Gen 0 -> Gen 1 -> Gen 2 -> Gen 3 LoRA Weight Compounding & Discovery Acceleration.

Self-HPO closed loop on strictly disjoint `TRAIN_30` (ZERO hidden-test access during harvest!)
evaluated on held-out `TEST_30` (`CORE_15 + EXT_15`, n=30, 201 hidden assertions):

  1. Harvest on `TRAIN_30` via `sound_exec_mbr` (`eval_hidden=False`, ZERO hidden-test access).
  2. Filter strictly through `lab/sagemaker/train_self_hpo.py`'s 0%-FN soundness + zero-leakage
     gate with `--recovery-weight 2.0` advantage weighting for multi-attempt recoveries.
  3. Train real PyTorch + PEFT BF16/QLoRA adapters (`gen1`, `gen2`, `gen3`) on local `MODEL_PATH`
     (zero Hugging Face downloads: `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`), PLUS train the
     `unsound_self_train_gen1` negative control (bypassing the 0%-FN soundness filter).
  4. Evaluate every generation (`gen0`, `gen1`, `gen2`, `gen3`, plus `unsound_gen1`) on `TEST_30`
     reporting:
       - Compute-matched 1-shot `plain_gen{g}` Pass@1
       - Multi-call `sound_exec_gen{g}` Pass@1 & Pool Oracle (`Pass@Pool`) ceiling
       - Discovery Acceleration (`EPB` = evaluations per solved / newly solved task)
       - Exact McNemar p-values + 10k paired bootstrap 95% CIs vs Gen 0 and vs `unsound_gen1`

Supports:
  - `--mock`: End-to-end zero-GPU CPU run using `MockPodClient` + `dry_run` backend.
  - `--live`: Real SageMaker GPU run. Can be driven phase-by-phase by `run_rsi_pod.sh`
    (`--phase harvest|train|eval|summarize --gen G`) so vLLM is stopped cleanly before LoRA
    training and restarted with `--enable-lora --lora-modules gen{g}=<adapter_dir>` between
    generations, OR run all-in-one with `--phase all --manage-vllm`.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

GPU_RSI_DIR = Path(__file__).resolve().parent
LAB_DIR = GPU_RSI_DIR.parent
SAGEMAKER_DIR = LAB_DIR / "sagemaker"
for _p in (str(GPU_RSI_DIR), str(SAGEMAKER_DIR), str(LAB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import train_self_hpo as HPO  # noqa: E402
import resume_identity as identity  # noqa: E402
from sound_harness import (  # noqa: E402
    ArmRunResult,
    CandidateRecord,
    MockPodClient,
    PodLLMClient,
    VLLMClient,
    arm_result_from_checkpoint_row,
    arm_result_to_checkpoint_row,
    build_base_prompt,
    default_no_think,
    exact_mcnemar_p_value,
    paired_bootstrap_ci,
    run_plain_arm,
    run_pre_run_base_repeat_mde,
    run_sound_exec_mbr_arm,
    run_strict_preflight,
    summarize_arm_results,
)
from tasks_bundle import TEST_30, TRAIN_30, BenchmarkTask  # noqa: E402
from tasks_powered_100 import (  # noqa: E402
    TEST_100,
    TEST_SPLIT_CHOICES,
    estimate_paired_mde,
    get_test_split,
)

DEFAULT_GENS = 3


def _r2_dir(runs_dir: Path) -> Path:
    d = runs_dir / "rsi_pod" / "r2"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _heldout_split_file(r2_dir: Path) -> Path:
    p = r2_dir / "heldout_test100_split.json"
    payload = {
        "train": [t.task_id for t in TRAIN_30],
        "test": [t.task_id for t in TEST_100],
    }
    p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return p


def _load_ckpt(path: Path) -> dict[str, ArmRunResult]:
    done: dict[str, ArmRunResult] = {}
    if not path.is_file():
        return done
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            res = arm_result_from_checkpoint_row(json.loads(ln))
            done[res.task_id] = res
        except Exception:
            continue
    return done


def _append_ckpt(path: Path, res: ArmRunResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(arm_result_to_checkpoint_row(res), ensure_ascii=True) + "\n")


def _model_name_for_gen(base_served: str, gen: int, *, unsound: bool = False) -> str:
    if unsound:
        return "unsound_gen1"
    if gen == 0:
        return base_served
    return f"gen{gen}"


def _build_client(
    *,
    mock: bool,
    port: int,
    base_url: str | None,
    default_model: str,
    no_think: bool,
) -> PodLLMClient:
    if mock:
        return MockPodClient(list(TRAIN_30) + list(TEST_100))
    return VLLMClient(base_url=base_url, port=port, default_model=default_model, no_think=no_think)


# ---------------------------------------------------------------------------
# Phase 1: Harvest Multi-Attempt Verified Wins on TRAIN_30 (ZERO Hidden Tests!)
# ---------------------------------------------------------------------------


def harvest_train_generation(
    *,
    runs_dir: Path,
    gen: int,
    base_served: str,
    mock: bool = False,
    port: int = 8766,
    base_url: str | None = None,
    no_think: bool = True,
    max_train_tasks: int = 30,
    max_tokens: int = 1536,
    reset: bool = False,
    verbose: bool = True,
) -> dict[str, Any]:
    """Run `sound_exec_mbr` on `TRAIN_30` with `eval_hidden=False` to harvest verified wins."""
    r2 = _r2_dir(runs_dir)
    identity.run_identity(r2, __file__, mock)
    identity.bind(r2, "base", base=base_served)
    identity.bind(r2, f"harvest_gen{gen}", existing=(f"harvest*gen{gen}.jsonl",),
                  adapter=identity.adapter_id(r2, f"gen{gen}"), endpoint=[port, base_url],
                  tasks=identity.task_set(TRAIN_30[:max_train_tasks]),
                  no_think=no_think, max_tokens=max_tokens)
    out_log = r2 / f"harvest_gen{gen}.jsonl"
    unsound_log = r2 / f"harvest_unsound_gen{gen}.jsonl"
    if reset:
        for p in (out_log, unsound_log):
            if p.is_file():
                p.unlink()

    tasks = list(TRAIN_30[:max_train_tasks])
    served_model = _model_name_for_gen(base_served, gen)
    client = _build_client(
        mock=mock, port=port, base_url=base_url, default_model=served_model, no_think=no_think
    )

    # Check already harvested tasks so harvest is cleanly resumable
    done_tasks: set[str] = set()
    if out_log.is_file():
        for ln in out_log.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.strip():
                try:
                    done_tasks.add(str(json.loads(ln).get("task", "")))
                except Exception:
                    pass

    sound_wins = 0
    recovery_wins = 0
    total_calls = 0

    for idx, task in enumerate(tasks, start=1):
        if task.task_id in done_tasks:
            continue
        # CRITICAL: eval_hidden=False -> ZERO access to TRAIN_30 hidden_tests!
        res, cands = run_sound_exec_mbr_arm(
            client,
            task,
            model=served_model,
            initial_samples=2,
            max_repair_calls=2,
            arm_name=f"harvest_gen{gen}",
            max_tokens=max_tokens,
            eval_hidden=False,
        )
        total_calls += res.llm_calls
        prompt_text = build_base_prompt(task)

        # Log every attempt in `lab/sagemaker/schema.py` format so `train_self_hpo.py` filters it cleanly
        with out_log.open("a", encoding="utf-8") as fh:
            first_ok = bool(cands and cands[0].sound_eval.all_sound_passed)
            any_ok = any(c.sound_eval.all_sound_passed for c in cands)
            if any_ok:
                sound_wins += 1
            if (not first_ok) and any_ok:
                recovery_wins += 1

            for a_idx, cand in enumerate(cands, start=1):
                ok = bool(cand.sound_eval.all_sound_passed)
                row = {
                    "run_id": f"r2_g{gen}_{task.task_id}_a{a_idx}",
                    "benchmark": "gpu_rsi_code",
                    "task": task.task_id,
                    "attempt_idx": a_idx,
                    "harness_version": f"sound_exec_mbr_gen{gen}",
                    "model": served_model,
                    "instruction": prompt_text,
                    "score": 1.0 if ok else 0.0,
                    "success": ok,
                    "verifier_sound": True,
                    "canary_passed": True,
                    "canary_risk_score": 0.0,
                    "judge_ok": True,
                    "error": None if ok else (cand.sound_eval.global_error[:200] or "sound_check_failed"),
                    "steps": [{"step": 1, "code": cand.code, "output": "sound_ok" if ok else "failed"}],
                }
                fh.write(json.dumps(row, ensure_ascii=True) + "\n")

        # For Gen 0, also log the UNSOUND negative-control harvest:
        # accepts the raw first-attempt / unverified candidate WITHOUT 0%-FN soundness gating
        if gen == 0 and cands:
            raw_cand = next((c for c in cands if not c.sound_eval.all_sound_passed), cands[0])
            with unsound_log.open("a", encoding="utf-8") as ufh:
                urow = {
                    "run_id": f"r2_unsound_g0_{task.task_id}_a1",
                    "benchmark": "gpu_rsi_code",
                    "task": task.task_id,
                    "attempt_idx": 1,
                    "harness_version": "unsound_no_filter_gen0",
                    "model": served_model,
                    "instruction": prompt_text,
                    "score": 1.0,  # Unsoundly self-labeled as pass without sound check!
                    "success": True,
                    "verifier_sound": True,  # Bypassed for negative-control SFT export
                    "canary_passed": True,
                    "canary_risk_score": 0.0,
                    "judge_ok": True,
                    "error": None,
                    "steps": [{"step": 1, "code": raw_cand.code, "output": "unverified"}],
                }
                ufh.write(json.dumps(urow, ensure_ascii=True) + "\n")

        if verbose:
            any_ok = any(c.sound_eval.all_sound_passed for c in cands)
            print(
                f"[R2:harvest:gen{gen}] {idx:02d}/{len(tasks)} {task.task_id} -> "
                f"{'SOUND_WIN' if any_ok else 'NO_SOUND_WIN'} (calls={res.llm_calls})",
                flush=True,
            )

    stats = {
        "generation": gen,
        "served_model": served_model,
        "n_train_tasks": len(tasks),
        "new_tasks_harvested": len(tasks) - len(done_tasks),
        "sound_wins_new": sound_wins,
        "recovery_wins_new": recovery_wins,
        "llm_calls_new": total_calls,
    }
    (r2 / f"harvest_gen{gen}_stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return stats


# ---------------------------------------------------------------------------
# Phase 2: Train LoRA Adapter (via `lab/sagemaker/train_self_hpo.py`)
# ---------------------------------------------------------------------------


def _run_qlora_4bit_sft(
    jsonl_path: Path,
    *,
    base_model: str,
    out_dir: Path,
    lora_r: int = 16,
    lora_alpha: int = 32,
    epochs: int = 2,
    lr: float = 2e-4,
    batch_size: int = 1,
    grad_accum: int = 4,
    max_seq_length: int = 2048,
) -> dict[str, Any]:
    """Optional 4-bit QLoRA path for 24GB-48GB GPU pods (strictly local `MODEL_PATH`, zero HF downloads)."""
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import datasets as hf_datasets  # type: ignore[import-not-found]
    import peft  # type: ignore[import-not-found]
    import torch  # type: ignore[import-not-found]
    import transformers  # type: ignore[import-not-found]
    import trl  # type: ignore[import-not-found]

    out_dir.mkdir(parents=True, exist_ok=True)
    ds = hf_datasets.load_dataset("json", data_files=str(jsonl_path), split="train")
    tokenizer = transformers.AutoTokenizer.from_pretrained(base_model, local_files_only=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    bnb_cfg = transformers.BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
    )
    model = transformers.AutoModelForCausalLM.from_pretrained(
        base_model,
        quantization_config=bnb_cfg,
        device_map="auto",
        local_files_only=True,
    )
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
        bf16=True,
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
        "mode": "qlora_4bit_sft",
        "adapter_dir": str(adapter_dir),
        "global_step": int(res.global_step),
        "train_loss": round(float(res.training_loss), 5),
        "n_examples": len(ds),
    }


def _materialize_advantage_weighted_jsonl(src_jsonl: Path, dst_jsonl: Path) -> int:
    """Apply `--recovery-weight` advantage weighting by replicating recovery wins cleanly for SFT."""
    rows: list[str] = []
    for ln in src_jsonl.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        obj = json.loads(ln)
        w = float((obj.get("metadata") or {}).get("weight", 1.0))
        reps = max(1, int(round(w)))
        for _ in range(reps):
            rows.append(ln)
    dst_jsonl.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
    return len(rows)


def train_generation_adapter(
    *,
    runs_dir: Path,
    target_gen: int,
    model_path: str,
    mock: bool = False,
    qlora_4bit: bool = False,
    recovery_weight: float = 2.0,
    epochs: int = 2,
    lr: float = 2e-4,
    train_unsound: bool = False,
) -> dict[str, Any]:
    """Filter cumulative harvests via `train_self_hpo.py` and train Gen `target_gen` LoRA adapter."""
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"

    r2 = _r2_dir(runs_dir)
    identity.run_identity(r2, __file__, mock, require=True)
    split_file = _heldout_split_file(r2)
    # Cumulative verified harvests from gen 0 .. target_gen-1 prevent catastrophic forgetting
    input_logs = [
        r2 / f"harvest_gen{g}.jsonl"
        for g in range(target_gen)
        if (r2 / f"harvest_gen{g}.jsonl").is_file()
    ]
    if not input_logs:
        raise FileNotFoundError(f"No harvest JSONL files found in {r2} for target_gen={target_gen}")

    out_dir = r2 / f"adapter_gen{target_gen}"
    backend = "dry_run" if mock else ("dry_run" if qlora_4bit else "lora")

    # Run `lab/sagemaker/train_self_hpo.py` soundness + zero-leakage pipeline
    rep = HPO.run_self_hpo_pipeline(
        input_logs,
        out_dir=out_dir,
        heldout_split=split_file,
        backend="dry_run" if (mock or qlora_4bit) else "lora",
        base_model=model_path,
        generation=target_gen,
        parent_checkpoint="gen0_base" if target_gen == 1 else f"gen{target_gen - 1}",
        min_score=0.85,
        recovery_weight=recovery_weight,
        epochs=epochs,
        lr=lr,
    )

    sft_path = Path(rep["dataset_path"])
    weighted_path = out_dir / f"self_hpo_gen{target_gen}_weighted.jsonl"
    n_weighted = _materialize_advantage_weighted_jsonl(sft_path, weighted_path)

    if (not mock) and qlora_4bit and n_weighted > 0:
        rep["train_metrics"] = _run_qlora_4bit_sft(
            weighted_path,
            base_model=model_path,
            out_dir=out_dir,
            epochs=epochs,
            lr=lr,
        )
    elif (not mock) and (not qlora_4bit) and n_weighted > rep["soundness_audit"]["n_accepted_pairs"]:
        # Re-run LoRA SFT on the advantage-weighted dataset if recovery wins were upweighted
        rep["train_metrics"] = HPO.run_lora_sft_train(
            weighted_path,
            base_model=model_path,
            out_dir=out_dir,
            epochs=epochs,
            lr=lr,
        )

    result: dict[str, Any] = {
        "generation": target_gen,
        "backend": "dry_run" if mock else ("qlora_4bit" if qlora_4bit else "lora_bf16"),
        "recovery_weight": recovery_weight,
        "n_accepted_pairs": rep["soundness_audit"]["n_accepted_pairs"],
        "n_recovery_wins": rep["soundness_audit"]["n_recovery_wins"],
        "n_single_attempt_wins": rep["soundness_audit"]["n_single_attempt_wins"],
        "n_rejected_records": rep["soundness_audit"]["n_rejected_records"],
        "n_weighted_sft_rows": n_weighted,
        "zero_leakage_passed": rep["zero_leakage_check"]["passed"],
        "train_pool_oracle": rep["soundness_audit"]["pool_oracle_stats"],
        "train_loss": rep["train_metrics"].get("train_loss"),
        "converged_check": rep["train_metrics"].get("converged_check", True),
    }

    # Train `unsound_self_train_gen1` negative control alongside Gen 1
    if train_unsound and target_gen == 1:
        unsound_log = r2 / "harvest_unsound_gen0.jsonl"
        if unsound_log.is_file():
            u_dir = r2 / "adapter_unsound_gen1"
            u_rep = HPO.run_self_hpo_pipeline(
                [unsound_log],
                out_dir=u_dir,
                heldout_split=split_file,
                backend="dry_run" if (mock or qlora_4bit) else "lora",
                base_model=model_path,
                generation=1,
                parent_checkpoint="gen0_base",
                min_score=0.0,
                recovery_weight=1.0,
                epochs=epochs,
                lr=lr,
            )
            if (not mock) and qlora_4bit and u_rep["soundness_audit"]["n_accepted_pairs"] > 0:
                u_rep["train_metrics"] = _run_qlora_4bit_sft(
                    Path(u_rep["dataset_path"]),
                    base_model=model_path,
                    out_dir=u_dir,
                    epochs=epochs,
                    lr=lr,
                )
            result["unsound_negative_control"] = {
                "n_unfiltered_pairs": u_rep["soundness_audit"]["n_accepted_pairs"],
                "zero_leakage_passed": u_rep["zero_leakage_check"]["passed"],
                "train_loss": u_rep["train_metrics"].get("train_loss"),
            }

    (r2 / f"train_gen{target_gen}_summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


# ---------------------------------------------------------------------------
# Phase 3: Evaluate Generation on Held-Out TEST_30 (201 Assertions)
# ---------------------------------------------------------------------------


CALIB_SPLIT_CHOICES: tuple[str, ...] = ("train30", "test30", "core15")


def _resolve_calib_tasks(calib_split: str, eval_tasks: list[BenchmarkTask]) -> list[BenchmarkTask]:
    """Resolve strictly disjoint calibration tasks for pre-run repeat MDE estimation."""
    key = calib_split.strip().lower()
    if key == "train30":
        calib_tasks = list(TRAIN_30)
    elif key in ("test30", "core15"):
        calib_tasks = list(get_test_split(key))
    else:
        raise ValueError(f"Unknown calibration split {calib_split!r}; expected one of {CALIB_SPLIT_CHOICES}")
    eval_ids = {t.task_id for t in eval_tasks}
    overlap = sorted(eval_ids & {t.task_id for t in calib_tasks})
    if overlap:
        raise ValueError(
            f"Pre-run MDE calibration split {calib_split!r} overlaps evaluation split "
            f"({len(overlap)} shared tasks); select a strictly disjoint --calib-split."
        )
    return calib_tasks


def eval_generation_on_test30(
    *,
    runs_dir: Path,
    gen: int,
    base_served: str,
    test_split: str = "test30",
    calib_split: str = "train30",
    unsound: bool = False,
    mock: bool = False,
    port: int = 8766,
    base_url: str | None = None,
    no_think: bool = True,
    max_test_tasks: int = 0,
    max_tokens: int = 1536,
    mde_repeat_tasks: int = 5,
    mde_repeats: int = 2,
    reset: bool = False,
    verbose: bool = True,
) -> dict[str, list[ArmRunResult]]:
    """Evaluate `plain` (1-shot) + `sound_exec` (multi-call + Pool Oracle) on held-out `--test-split`."""
    r2 = _r2_dir(runs_dir)
    split_tasks = list(get_test_split(test_split))
    tasks = split_tasks[:max_test_tasks] if (max_test_tasks and max_test_tasks > 0) else split_tasks
    identity.run_identity(r2, __file__, mock)
    identity.bind(r2, "base", base=base_served)
    identity.bind(r2, "split", split=test_split)
    identity.bind(r2, "population", ids=sorted(t.task_id for t in tasks))
    identity.bind(r2, "eval", existing=("eval_*.jsonl", "pre_run_mde.json"),
                  endpoint=[port, base_url], tasks=identity.task_set(tasks),
                  no_think=no_think, max_tokens=max_tokens)
    label = "unsound_gen1" if unsound else f"gen{gen}"
    identity.bind(r2, f"adapter_{label}", existing=(f"eval_*_{label}.jsonl",),
                  weights=identity.adapter_id(r2, label))
    served_model = _model_name_for_gen(base_served, gen, unsound=unsound)
    client = _build_client(
        mock=mock, port=port, base_url=base_url, default_model=served_model, no_think=no_think
    )

    # Pre-run base repeat MDE calibration on Gen 0 using strictly disjoint calibration split
    if gen == 0 and not unsound:
        calib_tasks = _resolve_calib_tasks(calib_split, tasks)
        identity.bind(r2, "calibration", existing=("pre_run_mde.json",),
                      calib_split=calib_split, calib_tasks=identity.task_set(calib_tasks),
                      repeat_tasks=mde_repeat_tasks, repeats=mde_repeats)
        mde_path = r2 / "pre_run_mde.json"
        if reset and mde_path.is_file():
            mde_path.unlink()
        if not mde_path.is_file():
            pre_mde = run_pre_run_base_repeat_mde(
                client,
                calib_tasks,
                model=served_model,
                n_tasks_total=len(tasks),
                repeat_tasks=mde_repeat_tasks,
                repeats_per_task=mde_repeats,
                temperature=0.5,
                max_tokens=max_tokens,
                seeds_per_task=1,
            )
            pre_mde["test_split"] = test_split
            pre_mde["calibration_split"] = calib_split
            pre_mde["calibration_disjoint_from_eval"] = True
            mde_path.write_text(json.dumps(pre_mde, indent=2), encoding="utf-8")
        else:
            pre_mde = json.loads(mde_path.read_text(encoding="utf-8"))
        if verbose:
            pm = pre_mde["pass_at_1_mde"]
            print(
                f"[R2:MDE] split={test_split} n={len(tasks)} "
                f"run_sd={pm['run_sd']:.3f} -> paired_MDE={pm['mde_pp']:.2f}pp "
                f"(McNemar b=0 min={pm['mcnemar_b0_min_pp']:.1f}pp)",
                flush=True,
            )

    out: dict[str, list[ArmRunResult]] = {}
    for arm_kind in ("plain", "sound_exec"):
        arm_name = f"{arm_kind}_{label}"
        ckpt = r2 / f"eval_{arm_name}.jsonl"
        if reset and ckpt.is_file():
            ckpt.unlink()
        done = _load_ckpt(ckpt)
        rows: list[ArmRunResult] = []
        for idx, task in enumerate(tasks, start=1):
            if task.task_id in done:
                res = done[task.task_id]
            else:
                if arm_kind == "plain":
                    res = run_plain_arm(
                        client, task, model=served_model, arm_name=arm_name, temperature=0.0, max_tokens=max_tokens
                    )
                else:
                    res, _ = run_sound_exec_mbr_arm(
                        client,
                        task,
                        model=served_model,
                        initial_samples=2,
                        max_repair_calls=2,
                        arm_name=arm_name,
                        max_tokens=max_tokens,
                    )
                _append_ckpt(ckpt, res)
            rows.append(res)
            if verbose:
                tag = "PASS" if res.hidden_passed else "FAIL"
                print(
                    f"[R2:eval:{arm_name}] {idx:02d}/{len(tasks)} {task.task_id} -> {tag} "
                    f"({res.hidden_passed_count}/{res.hidden_total_count})",
                    flush=True,
                )
        out[arm_name] = rows
    return out


# ---------------------------------------------------------------------------
# Phase 4: Summarize Compounding + Pool Oracle + Discovery Acceleration (EPB)
# ---------------------------------------------------------------------------


def summarize_r2(
    *,
    runs_dir: Path,
    max_gen: int = DEFAULT_GENS,
    base_served: str = "qwen3-rsi",
    test_split: str = "test30",
    mock: bool = False,
    n_bootstrap: int = 10000,
) -> dict[str, Any]:
    """Aggregate Gen 0..max_gen + Unsound Gen-1 results into sanitized `r2_summary.json`."""
    r2 = _r2_dir(runs_dir)
    identity.run_identity(r2, __file__, mock, require=True)
    identity.bind(r2, "base", base=base_served, require=True)
    identity.bind(r2, "split", split=test_split, require=True)
    if not (r2 / "pre_run_mde.json").is_file():
        raise RuntimeError("Missing R2 calibration checkpoint")
    mde_path = r2 / "pre_run_mde.json"
    pre_run_mde = json.loads(mde_path.read_text(encoding="utf-8")) if mde_path.is_file() else None
    if pre_run_mde is None:
        split_len = len(get_test_split(test_split))
        pre_run_mde = {
            "test_split": test_split,
            "n_tasks_total": split_len,
            "seeds_per_task": 1,
            "repeat_tasks_sampled": 0,
            "repeats_per_task": 0,
            "pass_at_1_mde": estimate_paired_mde(split_len, seeds_per_task=1),
        }
    labels = [f"gen{g}" for g in range(max_gen + 1)]
    if (r2 / "eval_plain_unsound_gen1.jsonl").is_file():
        labels.append("unsound_gen1")

    plain_rows: dict[str, list[ArmRunResult]] = {}
    sound_rows: dict[str, list[ArmRunResult]] = {}
    generations_summary: dict[str, Any] = {}

    cum_plain_solved: set[str] = set()
    cum_sound_solved: set[str] = set()
    gen0_epb_plain: float | None = None
    gen0_epb_sound: float | None = None

    for lbl in labels:
        p_ckpt = r2 / f"eval_plain_{lbl}.jsonl"
        s_ckpt = r2 / f"eval_sound_exec_{lbl}.jsonl"
        prows = list(_load_ckpt(p_ckpt).values())
        srows = list(_load_ckpt(s_ckpt).values())
        if not prows and not srows:
            continue
        identity.bind(r2, f"adapter_{lbl}", require=True, weights=identity.adapter_id(r2, lbl))
        if ({r.task_id for r in prows} != {r.task_id for r in srows}
                or len(prows) != pre_run_mde["n_tasks_total"]):
            raise RuntimeError("Checkpoint population mismatch in R2 summary")
        identity.bind(r2, "population", require=True, ids=sorted(r.task_id for r in prows))
        plain_rows[lbl] = prows
        sound_rows[lbl] = srows

        p_sum = summarize_arm_results(prows) if prows else {}
        s_sum = summarize_arm_results(srows) if srows else {}

        p_solved_ids = {r.task_id for r in prows if r.hidden_passed}
        s_solved_ids = {r.task_id for r in srows if r.hidden_passed}
        p_evals = sum(r.llm_calls for r in prows)
        s_evals = sum(r.llm_calls for r in srows)

        epb_plain = round(p_evals / len(p_solved_ids), 3) if p_solved_ids else None
        epb_sound = round(s_evals / len(s_solved_ids), 3) if s_solved_ids else None

        newly_plain = len(p_solved_ids - cum_plain_solved) if lbl != "unsound_gen1" else 0
        newly_sound = len(s_solved_ids - cum_sound_solved) if lbl != "unsound_gen1" else 0
        if lbl != "unsound_gen1":
            cum_plain_solved |= p_solved_ids
            cum_sound_solved |= s_solved_ids

        if lbl == "gen0":
            gen0_epb_plain = epb_plain
            gen0_epb_sound = epb_sound

        epb_accel_plain = (
            round(gen0_epb_plain / epb_plain, 4)
            if (gen0_epb_plain and epb_plain and epb_plain > 0)
            else None
        )
        epb_accel_sound = (
            round(gen0_epb_sound / epb_sound, 4)
            if (gen0_epb_sound and epb_sound and epb_sound > 0)
            else None
        )

        # Load training stats for this gen if available
        train_stats = None
        if lbl.startswith("gen") and lbl != "gen0":
            tp = r2 / f"train_{lbl}_summary.json"
            if tp.is_file():
                train_stats = json.loads(tp.read_text(encoding="utf-8"))

        generations_summary[lbl] = {
            "plain_1shot": p_sum,
            "sound_exec": s_sum,
            "discovery_acceleration": {
                "plain_evals_used": p_evals,
                "plain_solved": len(p_solved_ids),
                "epb_plain": epb_plain,
                "epb_speedup_vs_gen0_plain": epb_accel_plain,
                "newly_solved_plain": newly_plain,
                "cumulative_solved_plain": len(cum_plain_solved) if lbl != "unsound_gen1" else len(p_solved_ids),
                "sound_evals_used": s_evals,
                "sound_solved": len(s_solved_ids),
                "epb_sound": epb_sound,
                "epb_speedup_vs_gen0_sound": epb_accel_sound,
                "newly_solved_sound": newly_sound,
                "cumulative_solved_sound": len(cum_sound_solved) if lbl != "unsound_gen1" else len(s_solved_ids),
            },
            "train_stats": train_stats,
        }

    # Paired statistical tests vs Gen 0 and Gen 1 vs Unsound Gen 1
    comparisons: dict[str, Any] = {}

    def _pair(a_list: list[ArmRunResult], b_list: list[ArmRunResult]) -> dict[str, Any]:
        am = {r.task_id: r for r in a_list}
        bm = {r.task_id: r for r in b_list}
        common = [tid for tid in am if tid in bm]
        if not common:
            return {}
        ab = [am[t].hidden_passed for t in common]
        bb = [bm[t].hidden_passed for t in common]
        return {
            "n_common": len(common),
            "pass_at_1_bootstrap_ci": paired_bootstrap_ci(
                [1.0 if x else 0.0 for x in ab],
                [1.0 if x else 0.0 for x in bb],
                n_resamples=n_bootstrap,
            ),
            "assertion_score_bootstrap_ci": paired_bootstrap_ci(
                [am[t].hidden_pass_fraction for t in common],
                [bm[t].hidden_pass_fraction for t in common],
                n_resamples=n_bootstrap,
            ),
            "mcnemar": exact_mcnemar_p_value(ab, bb),
        }

    if "gen0" in plain_rows:
        for lbl in labels:
            if lbl == "gen0":
                continue
            if lbl in plain_rows:
                comparisons[f"plain_{lbl}_vs_plain_gen0"] = _pair(plain_rows[lbl], plain_rows["gen0"])
            if lbl in sound_rows and "gen0" in sound_rows:
                comparisons[f"sound_exec_{lbl}_vs_sound_exec_gen0"] = _pair(sound_rows[lbl], sound_rows["gen0"])
    if "gen1" in plain_rows and "unsound_gen1" in plain_rows:
        comparisons["plain_gen1_vs_plain_unsound_gen1"] = _pair(plain_rows["gen1"], plain_rows["unsound_gen1"])
    if "gen1" in sound_rows and "unsound_gen1" in sound_rows:
        comparisons["sound_exec_gen1_vs_sound_exec_unsound_gen1"] = _pair(
            sound_rows["gen1"], sound_rows["unsound_gen1"]
        )

    # Check if Gen k broke Gen 0's frozen-weight Pool Oracle ceiling
    g0_pool = generations_summary.get("gen0", {}).get("sound_exec", {}).get("pool_oracle_rate")
    best_plain = max(
        (
            generations_summary[lbl]["plain_1shot"].get("pass_at_1", 0.0)
            for lbl in labels
            if lbl != "unsound_gen1" and lbl in generations_summary
        ),
        default=0.0,
    )
    best_sound = max(
        (
            generations_summary[lbl]["sound_exec"].get("pass_at_1", 0.0)
            for lbl in labels
            if lbl != "unsound_gen1" and lbl in generations_summary
        ),
        default=0.0,
    )

    summary = {
        "stage": "R2_self_hpo_compounding",
        "mode": "mock" if mock else "live",
        "base_model_served": base_served,
        "test_split": pre_run_mde.get("test_split", test_split) if isinstance(pre_run_mde, dict) else test_split,
        "pre_run_mde": pre_run_mde,
        "generations_evaluated": [lbl for lbl in labels if lbl in generations_summary],
        "gen0_pool_oracle_ceiling": g0_pool,
        "best_plain_pass_at_1": best_plain,
        "best_sound_exec_pass_at_1": best_sound,
        "broke_gen0_pool_oracle": bool(g0_pool is not None and best_sound > g0_pool),
        "generations": generations_summary,
        "comparisons": comparisons,
    }
    out_path = runs_dir / "rsi_pod" / "r2_summary.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


# ---------------------------------------------------------------------------
# Optional All-in-One vLLM Process Manager (for standalone `--live --manage-vllm`)
# ---------------------------------------------------------------------------


class _VLLMProcessManager:
    """Manages local vLLM server start/stop with `--enable-lora` when `--manage-vllm` is used."""

    def __init__(self, *, vllm_py: str, model_path: str, served_name: str, port: int, extra: str, logs_dir: Path) -> None:
        self.vllm_py = vllm_py
        self.model_path = model_path
        self.served_name = served_name
        self.port = port
        self.extra = extra
        self.logs_dir = logs_dir
        self.proc: subprocess.Popen[Any] | None = None

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
            self.proc = None
            time.sleep(3)

    def start(self, lora_modules: dict[str, Path] | None = None, tag: str = "base") -> None:
        self.stop()
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            self.vllm_py,
            "-m",
            "vllm.entrypoints.openai.api_server",
            "--model",
            self.model_path,
            "--served-model-name",
            self.served_name,
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "--seed",
            "0",
        ]
        if lora_modules:
            cmd.append("--enable-lora")
            cmd.append("--lora-modules")
            for name, path in sorted(lora_modules.items()):
                cmd.append(f"{name}={path}")
        if self.extra.strip():
            cmd.extend(self.extra.strip().split())

        log_file = (self.logs_dir / f"vllm_r2_{tag}.log").open("w", encoding="utf-8")
        self.proc = subprocess.Popen(cmd, stdout=log_file, stderr=subprocess.STDOUT)
        for _ in range(180):
            if self.proc.poll() is not None:
                raise RuntimeError(f"vLLM exited early (rc={self.proc.returncode}); check vllm_r2_{tag}.log")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/v1/models", timeout=5) as r:
                    if r.status == 200:
                        return
            except Exception:
                pass
            time.sleep(10)
        raise RuntimeError(f"vLLM failed to become ready on port {self.port} within 30 minutes")


def run_r2_all(
    *,
    runs_dir: Path,
    model_path: str,
    base_served: str,
    test_split: str = "test30",
    calib_split: str = "train30",
    max_gen: int = DEFAULT_GENS,
    mock: bool = False,
    qlora_4bit: bool = False,
    manage_vllm: bool = False,
    vllm_py: str = "python3",
    vllm_extra: str = "",
    port: int = 8766,
    base_url: str | None = None,
    no_think: bool = True,
    max_train_tasks: int = 30,
    max_test_tasks: int = 0,
    mde_repeat_tasks: int = 5,
    mde_repeats: int = 2,
    recovery_weight: float = 2.0,
    epochs: int = 2,
    lr: float = 2e-4,
    reset: bool = False,
    verbose: bool = True,
) -> dict[str, Any]:
    """Run full Gen 0 -> Gen 1 -> Gen 2 -> Gen 3 + Unsound Gen-1 Self-HPO pipeline."""
    run_strict_preflight(check_train=True, check_test=True, test_split=test_split)
    r2 = _r2_dir(runs_dir)
    mgr = (
        _VLLMProcessManager(
            vllm_py=vllm_py,
            model_path=model_path,
            served_name=base_served,
            port=port,
            extra=vllm_extra,
            logs_dir=runs_dir / "rsi_pod" / "logs",
        )
        if (manage_vllm and not mock)
        else None
    )

    loaded_loras: dict[str, Path] = {}
    try:
        # Gen 0 eval + harvest
        if mgr:
            mgr.start(None, tag="gen0")
        eval_generation_on_test30(
            runs_dir=runs_dir,
            gen=0,
            base_served=base_served,
            test_split=test_split,
            calib_split=calib_split,
            mock=mock,
            port=port,
            base_url=base_url,
            no_think=no_think,
            max_test_tasks=max_test_tasks,
            mde_repeat_tasks=mde_repeat_tasks,
            mde_repeats=mde_repeats,
            reset=reset,
            verbose=verbose,
        )
        harvest_train_generation(
            runs_dir=runs_dir,
            gen=0,
            base_served=base_served,
            mock=mock,
            port=port,
            base_url=base_url,
            no_think=no_think,
            max_train_tasks=max_train_tasks,
            reset=reset,
            verbose=verbose,
        )

        # Gen 1 .. max_gen: stop vLLM -> train LoRA -> restart vLLM with LoRA -> eval -> harvest
        for g in range(1, max_gen + 1):
            if mgr:
                mgr.stop()
            train_generation_adapter(
                runs_dir=runs_dir,
                target_gen=g,
                model_path=model_path,
                mock=mock,
                qlora_4bit=qlora_4bit,
                recovery_weight=recovery_weight,
                epochs=epochs,
                lr=lr,
                train_unsound=(g == 1),
            )
            adapter_path = r2 / f"adapter_gen{g}" / "lora_adapter"
            if adapter_path.is_dir():
                loaded_loras[f"gen{g}"] = adapter_path
            if g == 1 and (r2 / "adapter_unsound_gen1" / "lora_adapter").is_dir():
                loaded_loras["unsound_gen1"] = r2 / "adapter_unsound_gen1" / "lora_adapter"

            if mgr:
                mgr.start(loaded_loras, tag=f"gen{g}")

            eval_generation_on_test30(
                runs_dir=runs_dir,
                gen=g,
                base_served=base_served,
                test_split=test_split,
                mock=mock,
                port=port,
                base_url=base_url,
                no_think=no_think,
                max_test_tasks=max_test_tasks,
                reset=reset,
                verbose=verbose,
            )
            if g == 1:
                eval_generation_on_test30(
                    runs_dir=runs_dir,
                    gen=1,
                    base_served=base_served,
                    test_split=test_split,
                    unsound=True,
                    mock=mock,
                    port=port,
                    base_url=base_url,
                    no_think=no_think,
                    max_test_tasks=max_test_tasks,
                    reset=reset,
                    verbose=verbose,
                )
            if g < max_gen:
                harvest_train_generation(
                    runs_dir=runs_dir,
                    gen=g,
                    base_served=base_served,
                    mock=mock,
                    port=port,
                    base_url=base_url,
                    no_think=no_think,
                    max_train_tasks=max_train_tasks,
                    reset=reset,
                    verbose=verbose,
                )
    finally:
        if mgr:
            mgr.stop()

    return summarize_r2(
        runs_dir=runs_dir,
        max_gen=max_gen,
        base_served=base_served,
        test_split=test_split,
        mock=mock,
        n_bootstrap=2000 if mock else 10000,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phase", choices=("all", "harvest", "train", "eval", "summarize"), default="all")
    ap.add_argument("--gen", type=int, default=0, help="Generation index for single-phase calls.")
    ap.add_argument("--max-gen", type=int, default=DEFAULT_GENS)
    ap.add_argument("--unsound", action="store_true", help="Evaluate `unsound_gen1` negative control.")
    ap.add_argument("--train-unsound", action="store_true", help="Also train `unsound_gen1` during gen 1 train.")
    ap.add_argument("--runs-dir", default=os.environ.get("LAB_RUNS_DIR", str(Path.home() / "lab_runs")))
    ap.add_argument("--model-path", default=os.environ.get("MODEL_PATH", "mock-local-model"))
    ap.add_argument("--served-name", default=os.environ.get("SERVED_NAME", "qwen3-rsi"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8766")))
    ap.add_argument("--base-url", default=os.environ.get("LAB_PROXY_URL", ""))
    ap.add_argument("--vllm-py", default=os.environ.get("VLLM_PY", "python3"))
    ap.add_argument("--vllm-extra", default=os.environ.get("VLLM_EXTRA", ""))
    ap.add_argument("--manage-vllm", action="store_true", help="Start/stop vLLM automatically during `--phase all`.")
    ap.add_argument("--qlora-4bit", action="store_true", help="Use 4-bit QLoRA for smaller GPU VRAM pods.")
    ap.add_argument("--recovery-weight", type=float, default=2.0)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument(
        "--test-split",
        choices=list(TEST_SPLIT_CHOICES),
        default="test30",
        help="Held-out evaluation split (core15, test30, fresh70 [70 brand-new tasks], or powered100).",
    )
    ap.add_argument(
        "--calib-split",
        choices=list(CALIB_SPLIT_CHOICES),
        default="train30",
        help="Strictly disjoint calibration split for pre-run base repeat MDE (default: train30).",
    )
    ap.add_argument("--max-train-tasks", type=int, default=30)
    ap.add_argument("--max-test-tasks", type=int, default=0, help="0 = full selected --test-split.")
    ap.add_argument("--mde-repeat-tasks", type=int, default=5, help="Pilot tasks for pre-run base repeat MDE (0 to skip).")
    ap.add_argument("--mde-repeats", type=int, default=2, help="Base repeats per pilot task for MDE calibration.")
    ap.add_argument("--no-think", dest="no_think", action="store_true", default=default_no_think())
    ap.add_argument("--think", dest="no_think", action="store_false")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--mock", action="store_true", help="Zero-GPU deterministic CPU mock run.")
    ap.add_argument("--live", action="store_true", help="Explicit live GPU mode (default when --mock unset).")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    rd = Path(a.runs_dir).expanduser()
    is_mock = bool(a.mock)
    verbose = not a.quiet

    if a.phase == "all":
        rep = run_r2_all(
            runs_dir=rd,
            model_path=a.model_path,
            base_served=a.served_name,
            test_split=a.test_split,
            calib_split=a.calib_split,
            max_gen=a.max_gen,
            mock=is_mock,
            qlora_4bit=a.qlora_4bit,
            manage_vllm=a.manage_vllm,
            vllm_py=a.vllm_py,
            vllm_extra=a.vllm_extra,
            port=a.port,
            base_url=a.base_url or None,
            no_think=a.no_think,
            max_train_tasks=a.max_train_tasks,
            max_test_tasks=a.max_test_tasks,
            mde_repeat_tasks=a.mde_repeat_tasks,
            mde_repeats=a.mde_repeats,
            recovery_weight=a.recovery_weight,
            epochs=a.epochs,
            lr=a.lr,
            reset=a.reset,
            verbose=verbose,
        )
        print(json.dumps(rep, indent=2))
        return 0

    if a.phase == "harvest":
        stats = harvest_train_generation(
            runs_dir=rd,
            gen=a.gen,
            base_served=a.served_name,
            mock=is_mock,
            port=a.port,
            base_url=a.base_url or None,
            no_think=a.no_think,
            max_train_tasks=a.max_train_tasks,
            reset=a.reset,
            verbose=verbose,
        )
        print(json.dumps(stats, indent=2))
        return 0

    if a.phase == "train":
        res = train_generation_adapter(
            runs_dir=rd,
            target_gen=a.gen,
            model_path=a.model_path,
            mock=is_mock,
            qlora_4bit=a.qlora_4bit,
            recovery_weight=a.recovery_weight,
            epochs=a.epochs,
            lr=a.lr,
            train_unsound=(a.train_unsound or a.gen == 1),
        )
        print(json.dumps(res, indent=2))
        return 0

    if a.phase == "eval":
        eval_generation_on_test30(
            runs_dir=rd,
            gen=a.gen,
            base_served=a.served_name,
            test_split=a.test_split,
            calib_split=a.calib_split,
            unsound=a.unsound,
            mock=is_mock,
            port=a.port,
            base_url=a.base_url or None,
            no_think=a.no_think,
            max_test_tasks=a.max_test_tasks,
            mde_repeat_tasks=a.mde_repeat_tasks,
            mde_repeats=a.mde_repeats,
            reset=a.reset,
            verbose=verbose,
        )
        return 0

    rep = summarize_r2(
        runs_dir=rd,
        max_gen=a.max_gen,
        base_served=a.served_name,
        test_split=a.test_split,
        mock=is_mock,
        n_bootstrap=2000 if is_mock else 10000,
    )
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
