#!/usr/bin/env python3
"""T4 Multi-Turn Verifiable-Reward LoRA GRPO / DAPO Trainer for 8x L40S (`g6e.48xlarge`).

Implements Track T4 from `lab/coord/PROGRAM.md` ("Weights vs harness: RL with verifiable rewards"):
  - Split-GPU architecture on `g6e.48xlarge` (8x L40S 48 GB):
      * GPUs 0-3 (`SERVE_GPUS`): vLLM (`--enable-lora`, optional runtime LoRA hot-reload) serving
        the current policy to generate G on-policy multi-turn rollouts per train task.
      * GPUs 4-7 (`TRAIN_GPUS`): PyTorch + HuggingFace `transformers` + `peft` LoRA on-policy
        GRPO / DAPO (`clip_low=0.2, clip_high=0.28`, group-relative advantage
        `A_i = (r_i - mean(r)) / (std(r) + eps)`, DAPO zero-variance group skipping, Schulman k3
        reference-policy KL anchor `beta_kl` via `model.disable_adapter()`, gradient checkpointing,
        and `HF_HUB_OFFLINE=1` strictly on local `MODEL_PATH`).
  - Dual verifiable environments:
      * `--env appworld`: AppWorld multi-turn Python REPL episodes on `train` split, graded by
        AppWorld's own train tests (never touching `test_normal` during training).
      * `--env code_bundle`: `lab/gpu_rsi/tasks_bundle.py`'s `TRAIN_30` (30 disjoint train tasks)
        with dense verifiable assertion progress + binary full-pass bonus, evaluated on `TEST_30`.
  - Exact T4 2x2 Evaluation Matrix (`base`, `base_harness`, `rl`, `rl_harness`):
      * Paired by `(task_id, seed)` across held-out tasks and evaluation seeds.
      * Computes primary paired `rl - base`, `harness - base`, `harness_on_rl`, and the 2x2
        difference-in-differences interaction `(rl_harness - rl) - (base_harness - base)` with
        10,000-resample paired bootstrap 95% CIs (task-clustered when multi-seed) and exact
        two-sided McNemar p-values.
  - Strictly sanitized `r5_summary.json` output (numbers-only; zero paths/URLs/code/task text)
    compatible with `lab/gpu_rsi/summarize_rsi.py`'s fail-closed leak scanner.

Usage:
  # Fast offline CPU smoke test (<2s, $0.00)
  python3 lab/sagemaker/train_appworld_grpo.py --smoke-test

  # Real 8x L40S split-GPU run on code_bundle (Stage R5)
  CUDA_VISIBLE_DEVICES=4,5,6,7 python3 lab/sagemaker/train_appworld_grpo.py \\
      --env code_bundle --backend lora --model-path /path/to/local/weights \\
      --served-name qwen3-rsi --port 8766 --runs-dir ~/lab_runs

  # Real 8x L40S split-GPU T4 pilot on AppWorld (50 train tasks x 1 epoch)
  CUDA_VISIBLE_DEVICES=4,5,6,7 python3 lab/sagemaker/train_appworld_grpo.py \\
      --env appworld --backend lora --model-path /path/to/local/weights \\
      --served-name qwen3-aw --port 8766 --max-train-tasks 50 --eval-split dev \\
      --eval-seeds 100,101,102 --harness-dir /path/to/best_t2a_harness --runs-dir ~/lab_runs
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SAGEMAKER_DIR = Path(__file__).resolve().parent
LAB_DIR = SAGEMAKER_DIR.parent
GPU_RSI_DIR = LAB_DIR / "gpu_rsi"
APPWORLD_LAB_DIR = LAB_DIR / "appworld_lab"
for _p in (str(SAGEMAKER_DIR), str(GPU_RSI_DIR), str(LAB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


# ---------------------------------------------------------------------------
# Configuration & Data Structures
# ---------------------------------------------------------------------------


@dataclass
class GRPOConfig:
    """Hyperparameters for On-Policy Multi-Turn LoRA GRPO / DAPO."""

    env: str = "code_bundle"  # "code_bundle" | "appworld"
    backend: str = "dry_run"  # "lora" | "dry_run"
    group_size: int = 8  # G rollouts per train task
    clip_low: float = 0.20  # DAPO lower clip epsilon
    clip_high: float = 0.28  # DAPO Clip-Higher upper epsilon
    kl_beta: float = 0.04  # Reference-policy KL anchor weight
    adv_eps: float = 1e-6  # Denominator epsilon in (r - mean)/(std + eps)
    min_reward_std: float = 1e-6  # DAPO zero-variance group skip threshold
    adv_clip: float | None = None  # Optional advantage clip (None = exact formula)
    reward_mode: str = "dense_plus_binary"  # "dense_plus_binary" | "binary"
    train_epochs: int = 1  # Outer epochs over train tasks (T4 pilot = 1)
    grpo_epochs: int = 2  # Inner policy-gradient epochs per rollout batch
    batch_tasks_per_update: int = 4  # Number of task groups per LoRA update step
    lr: float = 1e-5
    weight_decay: float = 0.01
    max_grad_norm: float = 1.0
    lora_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    qlora_4bit: bool = False
    max_seq_length: int = 4096
    max_tokens: int = 1536
    max_turns: int = 2  # 2 for code_bundle; 40 for appworld
    temperature: float = 0.7
    eval_temperature: float = 0.0
    max_train_tasks: int = 30
    max_eval_tasks: int = 0  # 0 = full selected test split (15/30/100 for code_bundle; 30 for appworld dry_run)
    test_split: str = "test30"  # code_bundle held-out split: "core15" | "test30" | "powered100"
    eval_split: str = "dev"  # AppWorld eval split ("dev" for pilot, "test_normal" for main)
    eval_seeds: tuple[int, ...] = (100, 101, 102)
    pilot_mde: float = 0.08  # MDE threshold for T4 pilot stop/go gate
    n_bootstrap: int = 10000
    seed: int = 42
    baseline_contract: str | None = None
    baseline_obs_char_limit: int | None = None


@dataclass
class RolloutTrajectory:
    """One multi-turn on-policy episode and its verifiable ground-truth reward."""

    task_id: str
    group_idx: int
    seed: int
    env_name: str
    messages: list[dict[str, str]]
    reward: float
    binary_passed: bool
    pass_fraction: float
    n_turns: int
    prompt_tokens: int = 0
    completion_tokens: int = 0
    wall_time_s: float = 0.0
    error: str | None = None
    action_statuses: list[str] = field(default_factory=list)


@dataclass
class GroupAdvantageResult:
    """Group-relative advantage normalization with DAPO zero-variance skipping."""

    task_id: str
    rewards: list[float]
    mean_reward: float
    std_reward: float
    skipped_zero_var: bool
    skip_reason: str  # "" | "all_pass_zero_var" | "all_fail_zero_var" | "constant_zero_var" | "empty"
    advantages: list[float]


@dataclass
class EvalCellRecord:
    """Single paired evaluation observation in the T4 2x2 matrix."""

    arm: str  # "base" | "base_harness" | "rl" | "rl_harness"
    task_id: str
    seed: int
    passed: bool
    score: float
    llm_calls: int = 1
    wall_time_s: float = 0.0


# ---------------------------------------------------------------------------
# Pure-Python GRPO / DAPO Mathematical Core (Zero External Dependencies)
# ---------------------------------------------------------------------------


def compute_verifiable_reward(
    *,
    passed_count: int,
    total_count: int,
    all_passed: bool,
    reward_mode: str = "dense_plus_binary",
) -> float:
    """Compute ground-truth verifiable reward from deterministic unit tests.

    - `binary`: 1.0 if all tests pass else 0.0 (AppWorld T4 strict binary reward).
    - `dense_plus_binary`: 0.5 * (passed_count / total_count) + 0.5 * float(all_passed).
      Preserves lexicographic dominance of full passes (>= 1.0) over partial passes (<= 0.5)
      while providing within-group progress signal so fewer groups collapse to zero variance.
    """
    frac = (float(passed_count) / float(total_count)) if total_count > 0 else (1.0 if all_passed else 0.0)
    frac = max(0.0, min(1.0, frac))
    if reward_mode == "binary":
        return 1.0 if all_passed else 0.0
    if reward_mode == "dense_plus_binary":
        return round(0.5 * frac + (0.5 if all_passed else 0.0), 6)
    raise ValueError(f"Unknown reward_mode: {reward_mode!r}")


def compute_group_advantages(
    rewards: list[float],
    *,
    task_id: str = "",
    eps: float = 1e-6,
    min_std: float = 1e-6,
    adv_clip: float | None = None,
) -> GroupAdvantageResult:
    """Compute GRPO group-relative advantages `A_i = (r_i - mean) / (std + eps)` with DAPO skip.

    DAPO dynamic sampling rule: groups with reward standard deviation `<= min_std` (all rollouts
    solved identically or all failed identically) carry zero policy-gradient signal and are skipped.
    """
    g = len(rewards)
    if g == 0:
        return GroupAdvantageResult(
            task_id=task_id,
            rewards=[],
            mean_reward=0.0,
            std_reward=0.0,
            skipped_zero_var=True,
            skip_reason="empty",
            advantages=[],
        )

    mean_r = sum(rewards) / g
    var_r = sum((r - mean_r) ** 2 for r in rewards) / g
    std_r = math.sqrt(max(0.0, var_r))
    spread = max(rewards) - min(rewards)

    if std_r <= min_std or spread <= min_std:
        if mean_r >= 1.0 - 1e-6:
            reason = "all_pass_zero_var"
        elif mean_r <= 1e-6:
            reason = "all_fail_zero_var"
        else:
            reason = "constant_zero_var"
        return GroupAdvantageResult(
            task_id=task_id,
            rewards=list(rewards),
            mean_reward=mean_r,
            std_reward=std_r,
            skipped_zero_var=True,
            skip_reason=reason,
            advantages=[0.0] * g,
        )

    denom = std_r + eps
    advs: list[float] = []
    for r in rewards:
        a = (r - mean_r) / denom
        if adv_clip is not None:
            a = max(-adv_clip, min(adv_clip, a))
        advs.append(a)

    return GroupAdvantageResult(
        task_id=task_id,
        rewards=list(rewards),
        mean_reward=mean_r,
        std_reward=std_r,
        skipped_zero_var=False,
        skip_reason="",
        advantages=advs,
    )


def compute_dapo_kl_k3(logp_cur: float, logp_ref: float) -> float:
    """Schulman unbiased non-negative k3 KL estimator: `exp(logp_ref - logp_cur) - (logp_ref - logp_cur) - 1`."""
    diff = max(-20.0, min(20.0, float(logp_ref) - float(logp_cur)))
    return math.exp(diff) - diff - 1.0


def compute_dapo_clipped_surrogate_loss(
    logp_cur: list[list[float]],
    logp_old: list[list[float]],
    logp_ref: list[list[float]],
    advantages: list[float],
    token_masks: list[list[int | float]],
    *,
    clip_low: float = 0.20,
    clip_high: float = 0.28,
    kl_beta: float = 0.04,
) -> dict[str, float]:
    """Pure-Python reference implementation of DAPO token-level clipped GRPO loss + k3 KL anchor.

    For each trajectory `i` and active assistant token `t` (`mask[i][t] > 0`):
        rho_{i,t} = exp(logp_cur[i][t] - logp_old[i][t])
        rho_clip  = clip(rho_{i,t}, 1 - clip_low, 1 + clip_high)
        surr      = min(rho_{i,t} * A_i, rho_clip * A_i)
        kl_{i,t}  = exp(logp_ref - logp_cur) - (logp_ref - logp_cur) - 1
        loss      = -mean_{active tokens}(surr - kl_beta * kl_{i,t})
    """
    n_seq = len(advantages)
    if not (len(logp_cur) == len(logp_old) == len(logp_ref) == len(token_masks) == n_seq):
        raise ValueError("Sequence lengths across logps, advantages, and token_masks must match")

    low_bound = 1.0 - clip_low
    high_bound = 1.0 + clip_high

    total_surr = 0.0
    total_kl = 0.0
    total_ratio = 0.0
    clip_low_hits = 0
    clip_high_hits = 0
    active_tokens = 0.0

    for i in range(n_seq):
        adv = float(advantages[i])
        lc_seq = logp_cur[i]
        lo_seq = logp_old[i]
        lr_seq = logp_ref[i]
        m_seq = token_masks[i]
        if not (len(lc_seq) == len(lo_seq) == len(lr_seq) == len(m_seq)):
            raise ValueError(f"Token length mismatch in sequence {i}")
        for lc, lo, lr, m in zip(lc_seq, lo_seq, lr_seq, m_seq):
            mw = float(m)
            if mw <= 0.0:
                continue
            log_ratio = max(-20.0, min(20.0, float(lc) - float(lo)))
            ratio = math.exp(log_ratio)
            clipped_ratio = max(low_bound, min(high_bound, ratio))
            if ratio < low_bound:
                clip_low_hits += 1
            elif ratio > high_bound:
                clip_high_hits += 1

            unclipped_obj = ratio * adv
            clipped_obj = clipped_ratio * adv
            surr = min(unclipped_obj, clipped_obj)
            kl_val = compute_dapo_kl_k3(lc, lr)

            total_surr += mw * surr
            total_kl += mw * kl_val
            total_ratio += mw * ratio
            active_tokens += mw

    if active_tokens <= 0.0:
        return {
            "total_loss": 0.0,
            "policy_loss": 0.0,
            "kl_penalty": 0.0,
            "mean_kl": 0.0,
            "mean_ratio": 1.0,
            "clip_low_frac": 0.0,
            "clip_high_frac": 0.0,
            "n_active_tokens": 0.0,
        }

    mean_surr = total_surr / active_tokens
    mean_kl = total_kl / active_tokens
    policy_loss = -mean_surr
    kl_penalty = kl_beta * mean_kl
    total_loss = policy_loss + kl_penalty
    return {
        "total_loss": round(total_loss, 6),
        "policy_loss": round(policy_loss, 6),
        "kl_penalty": round(kl_penalty, 6),
        "mean_kl": round(mean_kl, 6),
        "mean_ratio": round(total_ratio / active_tokens, 6),
        "clip_low_frac": round(clip_low_hits / active_tokens, 6),
        "clip_high_frac": round(clip_high_hits / active_tokens, 6),
        "n_active_tokens": float(active_tokens),
    }


# ---------------------------------------------------------------------------
# T4 2x2 Statistical Analysis (Paired Bootstrap 95% CI + Exact McNemar)
# ---------------------------------------------------------------------------


def exact_mcnemar_p_value(a_passed: list[bool], b_passed: list[bool]) -> dict[str, Any]:
    """Exact two-sided McNemar test on paired binary Pass@1 outcomes."""
    if len(a_passed) != len(b_passed):
        raise ValueError("Paired binary lists must have identical length")
    a_wins = sum(1 for a, b in zip(a_passed, b_passed) if a and not b)
    b_wins = sum(1 for a, b in zip(a_passed, b_passed) if not a and b)
    n_disc = a_wins + b_wins
    if n_disc == 0:
        p_val = 1.0
    else:
        k = min(a_wins, b_wins)
        tail = sum(math.comb(n_disc, i) for i in range(k + 1)) / (2**n_disc)
        p_val = min(1.0, 2.0 * tail)
    return {
        "a_wins": a_wins,
        "b_wins": b_wins,
        "discordant": n_disc,
        "p_value": round(p_val, 6),
    }


def paired_bootstrap_ci(
    a_vals: list[float],
    b_vals: list[float],
    *,
    cluster_ids: list[str] | None = None,
    n_resamples: int = 10000,
    seed: int = 20261220,
) -> dict[str, float]:
    """10,000-resample paired bootstrap mean difference `(A - B)` and 95% percentile CI.

    When `cluster_ids` (e.g. `task_id` across multiple evaluation seeds) is supplied and has
    multiple observations per cluster, resamples whole task clusters to respect within-task
    correlation per `lab/proposals/PREREG_DRAFTS.md`.
    """
    n = len(a_vals)
    if n == 0 or n != len(b_vals):
        return {"mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0}

    diffs = [float(a) - float(b) for a, b in zip(a_vals, b_vals)]
    mean_diff = sum(diffs) / n
    rng = random.Random(seed)

    if cluster_ids is not None and len(cluster_ids) == n:
        clusters_map: dict[str, list[float]] = defaultdict(list)
        for cid, d in zip(cluster_ids, diffs):
            clusters_map[cid].append(d)
        cluster_means = [sum(vs) / len(vs) for vs in clusters_map.values()]
        n_c = len(cluster_means)
        boot_means: list[float] = []
        for _ in range(n_resamples):
            s = 0.0
            for _ in range(n_c):
                s += cluster_means[rng.randrange(n_c)]
            boot_means.append(s / n_c)
    else:
        boot_means = []
        for _ in range(n_resamples):
            s = 0.0
            for _ in range(n):
                s += diffs[rng.randrange(n)]
            boot_means.append(s / n)

    boot_means.sort()
    lo_idx = max(0, min(n_resamples - 1, int(0.025 * n_resamples)))
    hi_idx = max(0, min(n_resamples - 1, int(0.975 * n_resamples)))
    return {
        "mean_diff": round(mean_diff, 4),
        "ci_low": round(boot_means[lo_idx], 4),
        "ci_high": round(boot_means[hi_idx], 4),
    }


def paired_sign_flip_p_value(
    diffs: list[float],
    *,
    cluster_ids: list[str] | None = None,
    n_perm: int = 10000,
    seed: int = 20261221,
) -> float:
    """Two-sided paired sign-flip permutation p-value (clustered by task if multi-seed)."""
    if not diffs:
        return 1.0
    if cluster_ids is not None and len(cluster_ids) == len(diffs):
        cmap: dict[str, list[float]] = defaultdict(list)
        for cid, d in zip(cluster_ids, diffs):
            cmap[cid].append(float(d))
        vals = [sum(vs) / len(vs) for vs in cmap.values()]
    else:
        vals = [float(d) for d in diffs]

    n = len(vals)
    obs = abs(sum(vals) / n)
    if obs <= 1e-12:
        return 1.0
    rng = random.Random(seed)
    ge = 0
    for _ in range(n_perm):
        s = 0.0
        for v in vals:
            s += v if rng.getrandbits(1) else -v
        if abs(s / n) >= obs - 1e-12:
            ge += 1
    return round((ge + 1) / (n_perm + 1), 6)


def compute_2x2_evaluation_matrix(
    records_by_arm: dict[str, list[EvalCellRecord]],
    *,
    n_resamples: int = 10000,
    pilot_mde: float = 0.08,
    seed: int = 20261220,
) -> dict[str, Any]:
    """Compute the exact PROGRAM.md T4 2x2 evaluation table and interaction statistics.

    Arms:
      - `base`:         Base model, no harness
      - `base_harness`: Base model + best harness
      - `rl`:           GRPO LoRA RL model, no harness
      - `rl_harness`:   GRPO LoRA RL model + same harness

    Primary test (`PROGRAM.md` T4 & `PREREG_DRAFTS.md`):
      - `rl_minus_base`: paired `(task_id, seed)` full-task binary `Pass@1` difference.
    Secondary 2x2 contrasts:
      - `harness_on_base`: `base_harness - base`
      - `harness_on_rl`:   `rl_harness - rl`
      - `interaction_2x2`: `(rl_harness - rl) - (base_harness - base)`
    """
    required_arms = ("base", "base_harness", "rl", "rl_harness")
    indexed: dict[str, dict[tuple[str, int], EvalCellRecord]] = {}
    for arm in required_arms:
        if arm not in records_by_arm:
            raise ValueError(f"Missing required 2x2 arm {arm!r}; got {sorted(records_by_arm.keys())}")
        indexed[arm] = {(r.task_id, int(r.seed)): r for r in records_by_arm[arm]}

    common_keys = sorted(
        set(indexed["base"].keys())
        & set(indexed["base_harness"].keys())
        & set(indexed["rl"].keys())
        & set(indexed["rl_harness"].keys())
    )
    if not common_keys:
        raise ValueError("No common (task_id, seed) pairs across all four 2x2 arms")

    task_ids = [k[0] for k in common_keys]
    unique_tasks = sorted(set(task_ids))
    unique_seeds = sorted(set(k[1] for k in common_keys))
    use_clusters = task_ids if len(unique_seeds) > 1 else None

    arm_summaries: dict[str, dict[str, Any]] = {}
    bin_by_arm: dict[str, list[bool]] = {}
    num_by_arm: dict[str, list[float]] = {}
    score_by_arm: dict[str, list[float]] = {}

    for arm in required_arms:
        rows = [indexed[arm][k] for k in common_keys]
        b_vec = [bool(r.passed) for r in rows]
        n_vec = [1.0 if x else 0.0 for x in b_vec]
        s_vec = [float(r.score) for r in rows]
        bin_by_arm[arm] = b_vec
        num_by_arm[arm] = n_vec
        score_by_arm[arm] = s_vec
        n_pairs = len(rows)
        pass_cnt = sum(1 for x in b_vec if x)
        arm_summaries[arm] = {
            "n_pairs": n_pairs,
            "n_tasks": len(unique_tasks),
            "n_seeds": len(unique_seeds),
            "pass_count": pass_cnt,
            "pass_at_1": round(pass_cnt / n_pairs, 4),
            "mean_score": round(sum(s_vec) / n_pairs, 4),
            "mean_llm_calls": round(sum(r.llm_calls for r in rows) / n_pairs, 2),
            "mean_wall_time_s": round(sum(r.wall_time_s for r in rows) / n_pairs, 3),
        }

    def _paired_contrast(arm_a: str, arm_b: str, offset: int) -> dict[str, Any]:
        return {
            "n_pairs": len(common_keys),
            "n_tasks": len(unique_tasks),
            "clustered_by_task": use_clusters is not None,
            "pass_at_1_bootstrap_ci": paired_bootstrap_ci(
                num_by_arm[arm_a],
                num_by_arm[arm_b],
                cluster_ids=use_clusters,
                n_resamples=n_resamples,
                seed=seed + offset,
            ),
            "score_bootstrap_ci": paired_bootstrap_ci(
                score_by_arm[arm_a],
                score_by_arm[arm_b],
                cluster_ids=use_clusters,
                n_resamples=n_resamples,
                seed=seed + offset + 100,
            ),
            "mcnemar": exact_mcnemar_p_value(bin_by_arm[arm_a], bin_by_arm[arm_b]),
        }

    rl_minus_base = _paired_contrast("rl", "base", 1)
    harness_on_base = _paired_contrast("base_harness", "base", 2)
    harness_on_rl = _paired_contrast("rl_harness", "rl", 3)
    rl_harness_minus_base = _paired_contrast("rl_harness", "base", 4)
    rl_harness_minus_base_harness = _paired_contrast("rl_harness", "base_harness", 5)

    # 2x2 Difference-in-Differences Interaction: (rl_harness - rl) - (base_harness - base)
    rl_h_gain_bin = [rh - r for rh, r in zip(num_by_arm["rl_harness"], num_by_arm["rl"])]
    base_h_gain_bin = [bh - b for bh, b in zip(num_by_arm["base_harness"], num_by_arm["base"])]
    inter_bin_diffs = [a - b for a, b in zip(rl_h_gain_bin, base_h_gain_bin)]

    rl_h_gain_sc = [rh - r for rh, r in zip(score_by_arm["rl_harness"], score_by_arm["rl"])]
    base_h_gain_sc = [bh - b for bh, b in zip(score_by_arm["base_harness"], score_by_arm["base"])]
    inter_sc_diffs = [a - b for a, b in zip(rl_h_gain_sc, base_h_gain_sc)]

    inter_bin_ci = paired_bootstrap_ci(
        rl_h_gain_bin,
        base_h_gain_bin,
        cluster_ids=use_clusters,
        n_resamples=n_resamples,
        seed=seed + 10,
    )
    inter_sc_ci = paired_bootstrap_ci(
        rl_h_gain_sc,
        base_h_gain_sc,
        cluster_ids=use_clusters,
        n_resamples=n_resamples,
        seed=seed + 11,
    )
    inter_bin_p = paired_sign_flip_p_value(
        inter_bin_diffs, cluster_ids=use_clusters, n_perm=n_resamples, seed=seed + 12
    )
    inter_sc_p = paired_sign_flip_p_value(
        inter_sc_diffs, cluster_ids=use_clusters, n_perm=n_resamples, seed=seed + 13
    )

    if inter_bin_ci["ci_low"] > 0.0:
        inter_label = "synergistic_superadditive"
    elif inter_bin_ci["ci_high"] < 0.0:
        inter_label = "subtractive_harness_partially_absorbed_by_rl"
    elif harness_on_rl["pass_at_1_bootstrap_ci"]["ci_low"] > 0.0:
        inter_label = "additive_harness_gain_survives_on_rl"
    else:
        inter_label = "inconclusive_ci_crosses_zero"

    prim_ci = rl_minus_base["pass_at_1_bootstrap_ci"]
    pilot_gate_passed = bool(prim_ci["mean_diff"] >= pilot_mde and prim_ci["ci_low"] > 0.0)

    return {
        "n_pairs": len(common_keys),
        "n_tasks": len(unique_tasks),
        "n_seeds": len(unique_seeds),
        "eval_seeds": unique_seeds,
        "arms": arm_summaries,
        "primary_rl_minus_base": rl_minus_base,
        "harness_on_base": harness_on_base,
        "harness_on_rl": harness_on_rl,
        "rl_harness_minus_base": rl_harness_minus_base,
        "rl_harness_minus_base_harness": rl_harness_minus_base_harness,
        "interaction_2x2": {
            "formula": "(rl_harness - rl) - (base_harness - base)",
            "pass_at_1_bootstrap_ci": inter_bin_ci,
            "pass_at_1_sign_flip_p": inter_bin_p,
            "score_bootstrap_ci": inter_sc_ci,
            "score_sign_flip_p": inter_sc_p,
            "harness_gain_survives_on_rl": bool(harness_on_rl["pass_at_1_bootstrap_ci"]["ci_low"] > 0.0),
            "interpretation": inter_label,
        },
        "pilot_mde_gate": {
            "pilot_mde_threshold": pilot_mde,
            "observed_rl_minus_base_pass_at_1": prim_ci["mean_diff"],
            "ci95_low": prim_ci["ci_low"],
            "passed": pilot_gate_passed,
        },
    }


# ---------------------------------------------------------------------------
# Split-GPU Loopback vLLM Rollout Client (GPUs 0-3) + Runtime LoRA Hot-Reload
# ---------------------------------------------------------------------------


class RolloutIdentityError(RuntimeError):
    """Invalid transport conditions must abort before episode scoring."""


def apply_effective_system_directive(
    messages: list[dict[str, str]],
    *,
    no_think: bool,
) -> list[dict[str, str]]:
    """Construct the effective message history sent to vLLM and stored for GRPO training.

    When `no_think=True`, ensures `/no_think` is attached once to the leading system message
    so outgoing rollout requests and retained training trajectories share identical system text.
    """
    effective = [dict(m) for m in messages]
    if not no_think:
        return effective
    if effective and effective[0].get("role") == "system":
        content = str(effective[0].get("content") or "")
        if "/no_think" not in content:
            effective[0]["content"] = f"{content}\n/no_think" if content else "/no_think"
    else:
        effective.insert(0, {"role": "system", "content": "/no_think"})
    return effective


class VLLMRolloutClient:
    """Loopback-only OpenAI-compatible vLLM client with dynamic LoRA adapter loading."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        port: int = 8766,
        default_model: str = "qwen3-rsi",
        no_think: bool = True,
        timeout: float = 300.0,
        max_retries: int = 4,
    ) -> None:
        url = (base_url or f"http://127.0.0.1:{port}").rstrip("/")
        if not (
            url.startswith("http://127.0.0.1:")
            or url.startswith("http://localhost:")
            or url in ("http://127.0.0.1", "http://localhost")
        ):
            raise ValueError(f"VLLMRolloutClient only allows local loopback URLs; got {url!r}")
        self.base_url = url
        self.default_model = default_model
        self.no_think = no_think
        self.timeout = timeout
        self.max_retries = max_retries

    def _post_json(self, path: str, payload: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Authorization": "Bearer local-proxy-no-key"}
        url = f"{self.base_url}{path}"
        last_err = ""
        for attempt in range(self.max_retries):
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace").strip()
                return json.loads(raw) if raw else {"status": "ok"}
            except urllib.error.HTTPError as exc:
                err_txt = exc.read().decode("utf-8", errors="replace")[:300]
                last_err = f"HTTP {exc.code}: {err_txt}"
                if exc.code == 400 and "seed" in payload and "seed" in err_txt.lower():
                    raise RolloutIdentityError("Server rejected the requested decoding seed") from exc
                if exc.code in (400, 404):
                    break
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                last_err = str(exc)
            time.sleep(min(8.0, 1.5 * (attempt + 1)))
        raise RuntimeError(f"vLLM POST {path} failed: {last_err}")

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        seed: int = 42,
        max_tokens: int = 1536,
        stop: list[str] | None = None,
    ) -> dict[str, Any]:
        use_model = model or self.default_model
        send_msgs = apply_effective_system_directive(messages, no_think=self.no_think)

        payload: dict[str, Any] = {
            "model": use_model,
            "messages": send_msgs,
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
            "seed": int(seed),
        }
        if stop:
            payload["stop"] = list(stop)

        t0 = time.perf_counter()
        body = self._post_json("/v1/chat/completions", payload)
        elapsed = time.perf_counter() - t0
        if body.get("model") != use_model:
            raise RolloutIdentityError("Response model identity differs from requested model")
        choice0 = (body.get("choices") or [{}])[0]
        msg = choice0.get("message") or {}
        text = str(msg.get("content") or "")
        usage = body.get("usage") or {}
        return {
            "text": text,
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or max(1, len(text) // 4)),
            "latency_s": round(elapsed, 4),
            "model": use_model,
        }

    def load_lora_adapter(self, lora_name: str, lora_path: Path) -> bool:
        """Hot-reload a newly trained LoRA adapter into live vLLM on GPUs 0-3 (zero restart!)."""
        # Best-effort unload first if replacing an existing adapter name
        try:
            self._post_json("/v1/unload_lora_adapter", {"lora_name": lora_name}, timeout=20.0)
        except Exception:
            pass
        try:
            response = self._post_json(
                "/v1/load_lora_adapter",
                {"lora_name": lora_name, "lora_path": str(lora_path.resolve())},
                timeout=60.0,
            )
            return (isinstance(response, dict) and not response.get("error")
                    and response.get("success") is not False
                    and response.get("status") not in ("error", "failed"))
        except Exception:
            return False


# ---------------------------------------------------------------------------
# Verifiable Rollout Environments (`code_bundle` + `appworld`)
# ---------------------------------------------------------------------------


_APPWORLD_STOP = ["```output", "Output:\n```"]
_CODE_FENCE_RE = re.compile(r"```(?:python|py)\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def _extract_first_python_block(text: str) -> str | None:
    m = _CODE_FENCE_RE.search(text)
    return m.group(1) if m else None


class CodeBundleGRPOEnv:
    """Verifiable multi-turn Python coding environment backed by `tasks_bundle.py` & `tasks_powered_100.py`."""

    def __init__(
        self,
        *,
        reward_mode: str = "dense_plus_binary",
        max_turns: int = 2,
        test_split: str = "test30",
    ) -> None:
        import sound_harness as SH
        import tasks_bundle as TB
        import tasks_powered_100 as P100

        TB.assert_zero_train_test_overlap()
        if test_split == "powered100":
            P100.assert_powered_100_disjointness()
        self.SH = SH
        self.TB = TB
        self.P100 = P100
        self.reward_mode = reward_mode
        self.max_turns = max(1, int(max_turns))
        self.test_split = test_split
        self.train_tasks = list(TB.TRAIN_30)
        self.eval_tasks = list(P100.get_test_split(test_split))

    def rollout_group(
        self,
        task: Any,
        *,
        client: Any,
        model: str,
        group_size: int,
        temperature: float,
        max_tokens: int,
        base_seed: int,
        mock_rl_step: int = 0,
    ) -> list[RolloutTrajectory]:
        """Generate G on-policy multi-turn rollouts on one TRAIN_30 task with verifiable rewards."""
        SH = self.SH
        TB = self.TB
        sys_prompt = (
            "You are a senior Python engineer. Solve the specification strictly with Python stdlib. "
            "Return one clean ```python code block implementing the requested function."
        )
        user_prompt = SH.build_base_prompt(task)
        trajs: list[RolloutTrajectory] = []

        for g_idx in range(group_size):
            seed = base_seed + g_idx * 31
            t0 = time.perf_counter()
            messages = apply_effective_system_directive(
                [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                no_think=bool(getattr(client, "no_think", False)),
            )
            p_tok = 0
            c_tok = 0
            last_code = ""
            n_turns = 0
            err_msg: str | None = None

            for turn in range(1, self.max_turns + 1):
                n_turns = turn
                if isinstance(client, _DryRunRolloutClient):
                    reply = client.chat_code_bundle(
                        task=task,
                        turn=turn,
                        group_idx=g_idx,
                        seed=seed,
                        rl_step=mock_rl_step,
                    )
                else:
                    reply = client.chat(
                        messages,
                        model=model,
                        temperature=temperature,
                        seed=seed + turn,
                        max_tokens=max_tokens,
                    )
                txt = str(reply["text"])
                p_tok += int(reply.get("prompt_tokens", 0))
                c_tok += int(reply.get("completion_tokens", 0))
                messages.append({"role": "assistant", "content": txt})
                last_code = SH.extract_python_code(txt)

                # Multi-turn feedback uses ONLY public_examples / syntax checks (never hidden tests!)
                pub_eval = TB.evaluate_code_in_subprocess(
                    last_code, task.public_examples, forbid_eval=task.forbid_eval, timeout_s=5.0
                )
                if pub_eval.all_passed or turn == self.max_turns:
                    break
                fail_msgs = [ar.error for ar in pub_eval.assertion_results if not ar.passed and ar.error]
                fb = pub_eval.global_error or "; ".join(fail_msgs[:3]) or "public check failed"
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Public check failed ({pub_eval.passed_count}/{pub_eval.total_count}): {fb[:400]}\n"
                            "Fix the defect and return the complete corrected ```python function."
                        ),
                    }
                )

            # Ground-truth verifiable reward strictly on TRAIN_30 task tests
            gt = TB.evaluate_code_in_subprocess(
                last_code, task.hidden_tests, forbid_eval=task.forbid_eval, timeout_s=5.0
            )
            reward = compute_verifiable_reward(
                passed_count=gt.passed_count,
                total_count=gt.total_count,
                all_passed=gt.all_passed,
                reward_mode=self.reward_mode,
            )
            frac = (gt.passed_count / gt.total_count) if gt.total_count > 0 else 0.0
            if gt.timed_out:
                err_msg = "timeout"

            trajs.append(
                RolloutTrajectory(
                    task_id=task.task_id,
                    group_idx=g_idx,
                    seed=seed,
                    env_name="code_bundle",
                    messages=messages,
                    reward=reward,
                    binary_passed=bool(gt.all_passed),
                    pass_fraction=round(frac, 4),
                    n_turns=n_turns,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    wall_time_s=round(time.perf_counter() - t0, 3),
                    error=err_msg,
                )
            )
        return trajs

    def evaluate_2x2(
        self,
        *,
        base_model: str,
        rl_model: str,
        client: Any,
        max_tasks: int = 0,
        eval_seeds: tuple[int, ...] = (100,),
        max_tokens: int = 1536,
    ) -> dict[str, list[EvalCellRecord]]:
        """Evaluate all 4 arms of the T4 2x2 matrix on held-out `--test-split`."""
        SH = self.SH
        tasks = list(self.eval_tasks[:max_tasks]) if (max_tasks and max_tasks > 0) else list(self.eval_tasks)
        records: dict[str, list[EvalCellRecord]] = {
            "base": [],
            "base_harness": [],
            "rl": [],
            "rl_harness": [],
        }

        if isinstance(client, _DryRunRolloutClient):
            for t_idx, task in enumerate(tasks):
                for s in eval_seeds:
                    for arm in ("base", "base_harness", "rl", "rl_harness"):
                        rec = client.mock_eval_cell(arm=arm, task_id=task.task_id, task_idx=t_idx, seed=s)
                        records[arm].append(rec)
            return records

        # Live vLLM client: adapt into PodLLMClient for sound_harness arms
        vllm_pod = SH.VLLMClient(
            base_url=client.base_url,
            default_model=base_model,
            no_think=client.no_think,
        )
        for task in tasks:
            for s in eval_seeds:
                for arm, mdl, use_harness in (
                    ("base", base_model, False),
                    ("base_harness", base_model, True),
                    ("rl", rl_model, False),
                    ("rl_harness", rl_model, True),
                ):
                    if not use_harness:
                        res = SH.run_plain_arm(
                            vllm_pod,
                            task,
                            model=mdl,
                            arm_name=arm,
                            temperature=0.0 if len(eval_seeds) == 1 else 0.3,
                            seed=s,
                            max_tokens=max_tokens,
                        )
                    else:
                        res, _ = SH.run_sound_exec_mbr_arm(
                            vllm_pod,
                            task,
                            model=mdl,
                            initial_samples=2,
                            max_repair_calls=2,
                            arm_name=arm,
                            max_tokens=max_tokens,
                        )
                    records[arm].append(
                        EvalCellRecord(
                            arm=arm,
                            task_id=task.task_id,
                            seed=s,
                            passed=bool(res.hidden_passed),
                            score=float(res.hidden_pass_fraction),
                            llm_calls=int(res.llm_calls),
                            wall_time_s=float(res.wall_time_s),
                        )
                    )
        return records


def validate_baseline_contract(contract: Any) -> dict[str, Any]:
    """Fail-closed validation of an opt-in AppWorld baseline contract (`baseline.py` protocol)."""
    required_attrs = ("version_id", "system", "stop", "obs_char_limit")
    required_callables = ("parse_action", "format_feedback", "clip", "identity")
    for attr in required_attrs:
        if not hasattr(contract, attr):
            raise TypeError(f"Baseline contract missing required attribute {attr!r}")
    for meth in required_callables:
        if not callable(getattr(contract, meth, None)):
            raise TypeError(f"Baseline contract missing required method {meth!r}")
    cap = contract.obs_char_limit
    if isinstance(cap, bool) or not isinstance(cap, int) or cap <= 0:
        raise ValueError(f"Baseline contract obs_char_limit must be a positive int, got {cap!r}")
    ident = contract.identity()
    if not isinstance(ident, dict) or not ident.get("version_id") or not ident.get("hash"):
        raise ValueError("Baseline contract identity() must return a dict with 'version_id' and 'hash'")
    return dict(ident)


def resolve_baseline_contract(
    version_id: str | None,
    obs_char_limit: int | None = None,
    *,
    contract_obj: Any | None = None,
) -> Any | None:
    """Resolve an opt-in baseline contract fail-closed (never silently falls back to legacy defaults)."""
    if contract_obj is not None:
        ident = validate_baseline_contract(contract_obj)
        if version_id is not None and ident["version_id"] != version_id:
            raise ValueError(
                f"Contract version mismatch: requested {version_id!r}, got {ident['version_id']!r}"
            )
        if obs_char_limit is not None:
            if isinstance(obs_char_limit, bool) or not isinstance(obs_char_limit, int) or obs_char_limit <= 0:
                raise ValueError(f"obs_char_limit must be a positive int, got {obs_char_limit!r}")
            if contract_obj.obs_char_limit != obs_char_limit:
                raise ValueError(
                    f"Contract obs_char_limit mismatch: requested {obs_char_limit}, got {contract_obj.obs_char_limit}"
                )
        return contract_obj
    if version_id is None:
        if obs_char_limit is not None:
            raise ValueError("baseline_obs_char_limit requires an explicit baseline_contract version")
        return None
    if isinstance(obs_char_limit, bool):
        raise ValueError("baseline_obs_char_limit must be an integer, not bool")
    if str(APPWORLD_LAB_DIR) not in sys.path:
        sys.path.insert(0, str(APPWORLD_LAB_DIR))
    import baseline as AW_BASELINE  # type: ignore[import-not-found]

    contract = AW_BASELINE.get(version_id, obs_char_limit)
    validate_baseline_contract(contract)
    return contract


def sanitize_baseline_identity(
    contract_identity: dict[str, Any],
    *,
    no_think: bool,
    max_seq_length: int,
    max_turns: int,
) -> dict[str, Any]:
    """Return a leak-scanner-safe effective baseline record for `r5_summary.json`."""
    stop_list = list(contract_identity.get("stop") or [])
    stop_sha = hashlib.sha256(json.dumps(stop_list).encode("utf-8")).hexdigest()[:16]
    safe: dict[str, Any] = {
        "version_id": contract_identity.get("version_id"),
        "hash": contract_identity.get("hash"),
        "format": contract_identity.get("format"),
        "answer": contract_identity.get("answer"),
        "parser": contract_identity.get("parser"),
        "boundary_guard": contract_identity.get("boundary_guard"),
        "feedback": contract_identity.get("feedback"),
        "obs_char_limit": contract_identity.get("obs_char_limit"),
        "stop_count": len(stop_list),
        "stop_sha": stop_sha,
        "system_sha": contract_identity.get("system_sha"),
        "feedback_sha": contract_identity.get("feedback_sha"),
        "parser_sha": contract_identity.get("parser_sha"),
        "no_think": bool(no_think),
        "max_seq_length": int(max_seq_length),
        "max_turns": int(max_turns),
    }
    return safe


class AppWorldGRPOEnv:
    """Real multi-turn AppWorld REPL environment using AppWorld train tests as verifiable reward."""

    def __init__(
        self,
        *,
        reward_mode: str = "binary",
        max_turns: int = 40,
        harness_dir: str | None = None,
        baseline_contract: Any | None = None,
        baseline_version: str | None = None,
        baseline_obs_char_limit: int | None = None,
    ) -> None:
        self.reward_mode = reward_mode
        self.max_turns = max(1, int(max_turns))
        self.harness_dir = harness_dir
        self.baseline_contract = resolve_baseline_contract(
            baseline_version,
            baseline_obs_char_limit,
            contract_obj=baseline_contract,
        )

    def baseline_identity(self) -> dict[str, Any] | None:
        return dict(self.baseline_contract.identity()) if self.baseline_contract is not None else None

    @staticmethod
    def _load_guidance(harness_dir: str | None) -> str:
        if not harness_dir:
            return ""
        p = Path(harness_dir) / "guidance.md"
        return p.read_text(encoding="utf-8") if p.is_file() else ""

    @staticmethod
    def load_split_task_ids(split: str, *, max_tasks: int = 0, seed: int = 0) -> list[str]:
        from appworld import load_task_ids  # type: ignore[import-not-found]

        ids = sorted(load_task_ids(split))
        if max_tasks and max_tasks < len(ids):
            ids = sorted(random.Random(seed).sample(ids, max_tasks))
        return ids

    def run_episode(
        self,
        task_id: str,
        *,
        client: VLLMRolloutClient,
        model: str,
        seed: int,
        temperature: float,
        max_tokens: int,
        group_idx: int = 0,
        harness_dir: str | None = None,
        experiment_tag: str = "t4_grpo",
    ) -> RolloutTrajectory:
        """Execute one live multi-turn AppWorld episode and grade with AppWorld's unit tests."""
        from appworld import AppWorld  # type: ignore[import-not-found]

        bc = self.baseline_contract
        if bc is None:
            if str(APPWORLD_LAB_DIR) not in sys.path:
                sys.path.insert(0, str(APPWORLD_LAB_DIR))
            import agent as AW_AGENT  # type: ignore[import-not-found]

            base_system = AW_AGENT.SYSTEM
            stop_seqs = list(_APPWORLD_STOP)
        else:
            base_system = str(bc.system)
            stop_seqs = list(bc.stop)

        t0 = time.perf_counter()
        guide = self._load_guidance(harness_dir)
        system = base_system + (f"\n\n# Additional guidance\n{guide}" if guide else "")
        p_tok = 0
        c_tok = 0
        n_turns = 0
        err_msg: str | None = None
        action_statuses: list[str] = []

        with AppWorld(
            task_id=task_id,
            experiment_name=f"{experiment_tag}_g{group_idx}_s{seed}",
            random_seed=seed,
        ) as world:
            sup = world.task.supervisor
            user = (
                f"Supervisor: {sup.first_name} {sup.last_name} ({sup.email}, {sup.phone_number})\n"
                f"Task: {world.task.instruction}"
            )
            messages = apply_effective_system_directive(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                no_think=bool(getattr(client, "no_think", False)),
            )
            try:
                for step in range(1, self.max_turns + 1):
                    n_turns = step
                    r = client.chat(
                        messages,
                        model=model,
                        temperature=temperature,
                        seed=seed + step,
                        max_tokens=max_tokens,
                        stop=stop_seqs,
                    )
                    txt = str(r["text"])
                    p_tok += int(r.get("prompt_tokens", 0))
                    c_tok += int(r.get("completion_tokens", 0))
                    if bc is not None:
                        act = bc.parse_action(txt)
                        code = act.code
                        action_statuses.append(str(act.status))
                        raw_obs = world.execute(code) if code is not None else bc.format_feedback(act)
                        obs_s = str(bc.clip(str(raw_obs)))
                    else:
                        code = _extract_first_python_block(txt)
                        action_statuses.append("ok" if code else "no_code")
                        obs = (
                            world.execute(code)
                            if code
                            else "No ```python block found. Reply with exactly one python code block."
                        )
                        obs_s = str(obs)
                        if len(obs_s) > 4000:
                            obs_s = obs_s[:4000] + f"\n...[truncated {len(obs_s) - 4000} chars]"
                    messages.append({"role": "assistant", "content": txt})
                    messages.append({"role": "user", "content": f"Output:\n```\n{obs_s}\n```"})
                    if world.task_completed():
                        break
            except RolloutIdentityError:
                raise
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {str(exc)[:200]}"

            tracker = world.evaluate()
            pass_count = int(tracker.pass_count)
            total_count = int(tracker.total_count)
            all_passed = bool(tracker.success)

        reward = compute_verifiable_reward(
            passed_count=pass_count,
            total_count=total_count,
            all_passed=all_passed,
            reward_mode=self.reward_mode,
        )
        frac = (pass_count / total_count) if total_count > 0 else 0.0
        return RolloutTrajectory(
            task_id=task_id,
            group_idx=group_idx,
            seed=seed,
            env_name="appworld",
            messages=messages,
            reward=reward,
            binary_passed=all_passed,
            pass_fraction=round(frac, 4),
            n_turns=n_turns,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            wall_time_s=round(time.perf_counter() - t0, 3),
            error=err_msg,
            action_statuses=action_statuses,
        )

    def rollout_group(
        self,
        task_id: str,
        *,
        client: VLLMRolloutClient,
        model: str,
        group_size: int,
        temperature: float,
        max_tokens: int,
        base_seed: int,
    ) -> list[RolloutTrajectory]:
        return [
            self.run_episode(
                task_id,
                client=client,
                model=model,
                seed=base_seed + g * 19,
                temperature=temperature,
                max_tokens=max_tokens,
                group_idx=g,
                harness_dir=None,
                experiment_tag="t4_grpo_train",
            )
            for g in range(group_size)
        ]

    def evaluate_2x2(
        self,
        *,
        base_model: str,
        rl_model: str,
        client: VLLMRolloutClient,
        eval_split: str = "dev",
        max_tasks: int = 50,
        eval_seeds: tuple[int, ...] = (100, 101, 102),
        max_tokens: int = 1536,
        eval_temperature: float = 0.0,
    ) -> dict[str, list[EvalCellRecord]]:
        task_ids = self.load_split_task_ids(eval_split, max_tasks=max_tasks, seed=0)
        records: dict[str, list[EvalCellRecord]] = {
            "base": [],
            "base_harness": [],
            "rl": [],
            "rl_harness": [],
        }
        for tid in task_ids:
            for s in eval_seeds:
                for arm, mdl, hdir in (
                    ("base", base_model, None),
                    ("base_harness", base_model, self.harness_dir),
                    ("rl", rl_model, None),
                    ("rl_harness", rl_model, self.harness_dir),
                ):
                    traj = self.run_episode(
                        tid,
                        client=client,
                        model=mdl,
                        seed=s,
                        temperature=eval_temperature,
                        max_tokens=max_tokens,
                        group_idx=0,
                        harness_dir=hdir,
                        experiment_tag=f"t4_eval_{arm}",
                    )
                    records[arm].append(
                        EvalCellRecord(
                            arm=arm,
                            task_id=tid,
                            seed=s,
                            passed=traj.binary_passed,
                            score=traj.pass_fraction,
                            llm_calls=traj.n_turns,
                            wall_time_s=traj.wall_time_s,
                        )
                    )
        return records


# ---------------------------------------------------------------------------
# Deterministic Zero-GPU Dry-Run / Smoke-Test Rollout Client
# ---------------------------------------------------------------------------


class _DryRunRolloutClient:
    """Fast deterministic zero-GPU rollout simulator for CPU `--smoke-test` (<2s)."""

    def __init__(self, seed: int = 42) -> None:
        self.rng = random.Random(seed)

    def chat_code_bundle(
        self,
        *,
        task: Any,
        turn: int,
        group_idx: int,
        seed: int,
        rl_step: int,
    ) -> dict[str, Any]:
        # Produce deterministic mix of:
        # - all-fail groups (tests DAPO zero-variance skip)
        # - all-pass groups (tests DAPO zero-variance skip)
        # - mixed groups (tests GRPO advantage & clipped surrogate update)
        task_hash = sum(ord(c) for c in task.task_id) % 5
        if task_hash == 0 and rl_step == 0:
            # All fail -> zero-variance skip
            code = f"def {task.function_name}(*args, **kwargs):\n    return None\n"
        elif task_hash == 1:
            # All pass -> zero-variance skip
            code = task.reference_solution
        else:
            # Mixed group: probability of reference increases with rl_step and group_idx
            threshold = max(1, 3 - rl_step)
            if (group_idx + turn) >= threshold:
                code = task.reference_solution
            else:
                code = f"def {task.function_name}(*args, **kwargs):\n    return {{}}\n"
        text = f"```python\n{code}\n```"
        return {
            "text": text,
            "prompt_tokens": 120,
            "completion_tokens": max(20, len(text) // 4),
            "latency_s": 0.001,
            "model": "dry-run-grpo",
        }

    def mock_eval_cell(self, *, arm: str, task_id: str, task_idx: int, seed: int) -> EvalCellRecord:
        # Realistic T4 2x2 signal for smoke verification:
        # base ~ 33%, base_harness ~ 57%, rl ~ 63%, rl_harness ~ 80%
        slot = (task_idx * 7 + (seed % 5)) % 30
        if arm == "base":
            passed = slot < 10
            score = 1.0 if passed else round(0.25 + 0.02 * (slot % 10), 4)
            calls = 1
        elif arm == "base_harness":
            passed = slot < 17
            score = 1.0 if passed else round(0.45 + 0.02 * (slot % 10), 4)
            calls = 3
        elif arm == "rl":
            passed = slot < 19
            score = 1.0 if passed else round(0.50 + 0.02 * (slot % 10), 4)
            calls = 1
        elif arm == "rl_harness":
            passed = slot < 24
            score = 1.0 if passed else round(0.65 + 0.02 * (slot % 10), 4)
            calls = 3
        else:
            raise ValueError(f"Unknown arm: {arm}")
        return EvalCellRecord(
            arm=arm,
            task_id=task_id,
            seed=seed,
            passed=passed,
            score=score,
            llm_calls=calls,
            wall_time_s=0.01,
        )


# ---------------------------------------------------------------------------
# Real Multi-GPU PyTorch + PEFT LoRA On-Policy GRPO / DAPO Trainer (GPUs 4-7)
# ---------------------------------------------------------------------------


class LoRAGRPOTrainer:
    """Multi-GPU PyTorch + HuggingFace + PEFT LoRA GRPO/DAPO trainer for GPUs 4-7.

    Key design properties for `g6e.48xlarge` (4x L40S 48 GB = 192 GB VRAM on GPUs 4-7):
      - Strictly offline (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `local_files_only=True`).
      - Uses `device_map="auto"` across `CUDA_VISIBLE_DEVICES` (e.g. `4,5,6,7`).
      - Zero duplicate base model for KL anchor: computes reference-policy log-probs via
        `with self.model.disable_adapter():`.
      - Exact multi-turn assistant-only loss masking so system prompts & environment REPL outputs
        never receive policy-gradient updates.
      - DAPO asymmetric clipping (`clip_low=0.20, clip_high=0.28`), zero-variance group skipping,
        and gradient checkpointing.
    """

    def __init__(self, *, model_path: str, cfg: GRPOConfig, out_dir: Path) -> None:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        self.model_path = Path(model_path)
        if not self.model_path.is_dir():
            raise FileNotFoundError(
                f"MODEL_PATH must be an existing local weights directory (zero HF downloads): {model_path}"
            )
        self.cfg = cfg
        self.out_dir = out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)

        try:
            import peft  # type: ignore[import-not-found]
            import torch  # type: ignore[import-not-found]
            import transformers  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "--backend lora requires `torch`, `transformers`, and `peft` "
                "(install on GPU pod, or use `--smoke-test` / `--backend dry_run` on CPU)."
            ) from exc

        self.torch = torch
        self.transformers = transformers
        self.peft = peft

        self.tokenizer = transformers.AutoTokenizer.from_pretrained(
            str(self.model_path), local_files_only=True, trust_remote_code=False
        )
        if self.tokenizer.pad_token is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token

        use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
        dtype = torch.bfloat16 if use_bf16 else torch.float32
        load_kw: dict[str, Any] = {
            "torch_dtype": dtype,
            "local_files_only": True,
            "device_map": "auto" if torch.cuda.is_available() else None,
        }
        if cfg.qlora_4bit:
            load_kw["quantization_config"] = transformers.BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=dtype,
            )

        base_model = transformers.AutoModelForCausalLM.from_pretrained(str(self.model_path), **load_kw)
        base_model.config.use_cache = False
        if hasattr(base_model, "gradient_checkpointing_enable"):
            base_model.gradient_checkpointing_enable()
        if cfg.qlora_4bit:
            base_model = peft.prepare_model_for_kbit_training(base_model)

        lora_cfg = peft.LoraConfig(
            r=cfg.lora_r,
            lora_alpha=cfg.lora_alpha,
            lora_dropout=cfg.lora_dropout,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        )
        self.model = peft.get_peft_model(base_model, lora_cfg)
        self.optimizer = torch.optim.AdamW(
            [p for p in self.model.parameters() if p.requires_grad],
            lr=cfg.lr,
            weight_decay=cfg.weight_decay,
        )
        self.global_step = 0

    def _encode_messages_with_assistant_mask(
        self, messages: list[dict[str, str]]
    ) -> tuple[list[int], list[int]]:
        """Tokenize multi-turn `messages` and build exact 1/0 mask for assistant tokens only."""
        tok = self.tokenizer
        max_len = self.cfg.max_seq_length
        ids: list[int] = []
        mask: list[int] = []

        if hasattr(tok, "apply_chat_template") and getattr(tok, "chat_template", None):
            prev_len = 0
            for idx in range(len(messages)):
                sub = messages[: idx + 1]
                encoded = tok.apply_chat_template(
                    sub,
                    tokenize=True,
                    add_generation_prompt=False,
                )
                if isinstance(encoded, dict):
                    cur_ids = list(encoded["input_ids"])
                else:
                    cur_ids = list(encoded)
                delta = cur_ids[prev_len:]
                is_asst = 1 if messages[idx].get("role") == "assistant" else 0
                ids.extend(delta)
                mask.extend([is_asst] * len(delta))
                prev_len = len(cur_ids)
        else:
            for msg in messages:
                role = msg.get("role", "user")
                chunk = f"<|{role}|>\n{msg.get('content', '')}\n"
                toks = tok.encode(chunk, add_special_tokens=False)
                is_asst = 1 if role == "assistant" else 0
                ids.extend(toks)
                mask.extend([is_asst] * len(toks))

        if len(ids) > max_len:
            ids = ids[-max_len:]
            mask = mask[-max_len:]
        return ids, mask

    def _sequence_token_logprobs(self, input_ids: Any) -> Any:
        """Compute per-token log-probabilities for shifted next-token targets (`shape [L-1]`)."""
        torch = self.torch
        logits = self.model(input_ids=input_ids).logits[:, :-1, :]
        targets = input_ids[:, 1:]
        log_probs = torch.nn.functional.log_softmax(logits.float(), dim=-1)
        gathered = torch.gather(log_probs, dim=-1, index=targets.unsqueeze(-1)).squeeze(-1)
        return gathered.squeeze(0)

    def update_on_trajectories(
        self,
        trajs_with_adv: list[tuple[RolloutTrajectory, float]],
    ) -> dict[str, float]:
        """Run `cfg.grpo_epochs` inner DAPO/GRPO gradient updates on non-zero-variance rollouts."""
        torch = self.torch
        if not trajs_with_adv:
            return {
                "total_loss": 0.0,
                "policy_loss": 0.0,
                "kl_penalty": 0.0,
                "mean_kl": 0.0,
                "mean_ratio": 1.0,
                "clip_low_frac": 0.0,
                "clip_high_frac": 0.0,
                "n_active_tokens": 0.0,
            }

        input_device = next(self.model.parameters()).device
        prepared: list[tuple[Any, Any, float, Any, Any]] = []

        self.model.eval()
        with torch.no_grad():
            for traj, adv in trajs_with_adv:
                ids, mask = self._encode_messages_with_assistant_mask(traj.messages)
                if len(ids) < 2 or sum(mask[1:]) == 0:
                    continue
                id_t = torch.tensor([ids], dtype=torch.long, device=input_device)
                m_t = torch.tensor(mask[1:], dtype=torch.float32, device=input_device)
                old_lp = self._sequence_token_logprobs(id_t).detach()
                with self.model.disable_adapter():
                    ref_lp = self._sequence_token_logprobs(id_t).detach()
                prepared.append((id_t, m_t, float(adv), old_lp, ref_lp))

        if not prepared:
            return {
                "total_loss": 0.0,
                "policy_loss": 0.0,
                "kl_penalty": 0.0,
                "mean_kl": 0.0,
                "mean_ratio": 1.0,
                "clip_low_frac": 0.0,
                "clip_high_frac": 0.0,
                "n_active_tokens": 0.0,
            }

        low_b = 1.0 - self.cfg.clip_low
        high_b = 1.0 + self.cfg.clip_high
        last_stats: dict[str, float] = {}

        self.model.train()
        for _ep in range(self.cfg.grpo_epochs):
            self.optimizer.zero_grad(set_to_none=True)
            total_active = sum(float(item[1].sum().item()) for item in prepared)
            if total_active <= 0.0:
                continue

            acc_pol = 0.0
            acc_kl = 0.0
            acc_ratio = 0.0
            acc_clip_lo = 0.0
            acc_clip_hi = 0.0

            for id_t, m_t, adv, old_lp, ref_lp in prepared:
                cur_lp = self._sequence_token_logprobs(id_t)
                log_ratio = torch.clamp(cur_lp - old_lp, min=-20.0, max=20.0)
                ratio = torch.exp(log_ratio)
                clipped = torch.clamp(ratio, min=low_b, max=high_b)
                surr = torch.minimum(ratio * adv, clipped * adv)

                kl_diff = torch.clamp(ref_lp - cur_lp, min=-20.0, max=20.0)
                kl_k3 = torch.exp(kl_diff) - kl_diff - 1.0

                token_loss = -(surr - self.cfg.kl_beta * kl_k3)
                # DAPO token-level normalization across active tokens in the batch
                seq_loss = (token_loss * m_t).sum() / total_active
                seq_loss.backward()

                with torch.no_grad():
                    acc_pol += float(((-surr) * m_t).sum().item())
                    acc_kl += float((kl_k3 * m_t).sum().item())
                    acc_ratio += float((ratio * m_t).sum().item())
                    acc_clip_lo += float(((ratio < low_b).float() * m_t).sum().item())
                    acc_clip_hi += float(((ratio > high_b).float() * m_t).sum().item())

            torch.nn.utils.clip_grad_norm_(
                [p for p in self.model.parameters() if p.requires_grad],
                self.cfg.max_grad_norm,
            )
            self.optimizer.step()
            self.global_step += 1

            mean_pol = acc_pol / total_active
            mean_kl = acc_kl / total_active
            last_stats = {
                "total_loss": round(mean_pol + self.cfg.kl_beta * mean_kl, 6),
                "policy_loss": round(mean_pol, 6),
                "kl_penalty": round(self.cfg.kl_beta * mean_kl, 6),
                "mean_kl": round(mean_kl, 6),
                "mean_ratio": round(acc_ratio / total_active, 6),
                "clip_low_frac": round(acc_clip_lo / total_active, 6),
                "clip_high_frac": round(acc_clip_hi / total_active, 6),
                "n_active_tokens": float(total_active),
            }

        return last_stats

    def save_adapter(self, name: str = "lora_adapter") -> Path:
        adapter_dir = self.out_dir / name
        adapter_dir.mkdir(parents=True, exist_ok=True)
        self.model.save_pretrained(str(adapter_dir))
        self.tokenizer.save_pretrained(str(adapter_dir))
        return adapter_dir


# ---------------------------------------------------------------------------
# End-to-End T4 GRPO Pipeline (Rollout -> DAPO Update -> 2x2 Eval -> Sanitized Summary)
# ---------------------------------------------------------------------------


def _simulate_dry_grpo_update(
    trajs_with_adv: list[tuple[RolloutTrajectory, float]],
    *,
    cfg: GRPOConfig,
    step_idx: int,
) -> dict[str, float]:
    """Compute exact DAPO clipped surrogate + k3 KL metrics on synthetic token log-probs (CPU dry-run)."""
    rng = random.Random(cfg.seed + step_idx * 97)
    logp_cur: list[list[float]] = []
    logp_old: list[list[float]] = []
    logp_ref: list[list[float]] = []
    advs: list[float] = []
    masks: list[list[int]] = []

    for _traj, adv in trajs_with_adv:
        # 4 prompt tokens (masked=0) + 8 assistant tokens (masked=1)
        m = [0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1]
        ref_seq = [-1.2 - 0.1 * rng.random() for _ in m]
        old_seq = [r + rng.uniform(-0.05, 0.05) for r in ref_seq]
        # Shift current log-prob in the direction of advantage so policy loss improves cleanly
        drift = 0.08 * (1.0 if adv > 0 else -1.0)
        cur_seq = [o + drift * mi + rng.uniform(-0.02, 0.02) for o, mi in zip(old_seq, m)]
        logp_ref.append(ref_seq)
        logp_old.append(old_seq)
        logp_cur.append(cur_seq)
        advs.append(adv)
        masks.append(m)

    return compute_dapo_clipped_surrogate_loss(
        logp_cur,
        logp_old,
        logp_ref,
        advs,
        masks,
        clip_low=cfg.clip_low,
        clip_high=cfg.clip_high,
        kl_beta=cfg.kl_beta,
    )


def run_grpo_t4_pipeline(
    *,
    cfg: GRPOConfig,
    runs_dir: Path,
    model_path: str = "",
    served_name: str = "qwen3-rsi",
    port: int = 8766,
    base_url: str | None = None,
    harness_dir: str | None = None,
    no_think: bool = True,
    verbose: bool = True,
) -> dict[str, Any]:
    """Run full T4 GRPO/DAPO training + 2x2 held-out evaluation and write sanitized `r5_summary.json`."""
    t0 = time.perf_counter()
    r5_dir = runs_dir / "rsi_pod" / "r5"
    r5_dir.mkdir(parents=True, exist_ok=True)
    rollout_log = r5_dir / "grpo_rollouts.jsonl"

    is_dry = cfg.backend == "dry_run"
    if cfg.env == "code_bundle":
        env: Any = CodeBundleGRPOEnv(
            reward_mode=cfg.reward_mode,
            max_turns=cfg.max_turns,
            test_split=cfg.test_split,
        )
        train_items: list[Any] = env.train_tasks[: cfg.max_train_tasks]
        effective_eval_tasks = (
            min(cfg.max_eval_tasks, len(env.eval_tasks))
            if cfg.max_eval_tasks > 0
            else len(env.eval_tasks)
        )
    elif cfg.env == "appworld":
        env = AppWorldGRPOEnv(
            reward_mode=cfg.reward_mode,
            max_turns=cfg.max_turns,
            harness_dir=harness_dir,
            baseline_version=cfg.baseline_contract,
            baseline_obs_char_limit=cfg.baseline_obs_char_limit,
        )
        effective_eval_tasks = cfg.max_eval_tasks if cfg.max_eval_tasks > 0 else 30
        if is_dry:
            train_items = [f"aw_train_{i:02d}" for i in range(1, cfg.max_train_tasks + 1)]
        else:
            train_items = env.load_split_task_ids("train", max_tasks=cfg.max_train_tasks, seed=cfg.seed)
    else:
        raise ValueError(f"Unsupported --env: {cfg.env!r}")

    client: Any = (
        _DryRunRolloutClient(seed=cfg.seed)
        if is_dry
        else VLLMRolloutClient(
            base_url=base_url,
            port=port,
            default_model=served_name,
            no_think=no_think,
        )
    )

    trainer: LoRAGRPOTrainer | None = None
    if cfg.backend == "lora":
        trainer = LoRAGRPOTrainer(model_path=model_path, cfg=cfg, out_dir=r5_dir / "checkpoints")

    current_policy_model = served_name
    hot_reload_supported: bool | None = None
    step_curve: list[dict[str, Any]] = []
    total_rollouts = 0
    total_groups = 0
    active_groups = 0
    skipped_zero_var_groups = 0
    skipped_all_pass = 0
    skipped_all_fail = 0
    update_step = 0

    for epoch in range(1, cfg.train_epochs + 1):
        rng = random.Random(cfg.seed + epoch * 1009)
        order = list(train_items)
        rng.shuffle(order)

        batch_trajs: list[tuple[RolloutTrajectory, float]] = []
        batch_rewards: list[float] = []
        batch_binary: list[bool] = []
        batch_groups_seen = 0

        for t_idx, item in enumerate(order, start=1):
            base_seed = cfg.seed + epoch * 10000 + t_idx * 100
            if cfg.env == "code_bundle":
                trajs = env.rollout_group(
                    item,
                    client=client,
                    model=current_policy_model,
                    group_size=cfg.group_size,
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    base_seed=base_seed,
                    mock_rl_step=update_step,
                )
                tid = item.task_id
            else:
                tid = str(item)
                if is_dry:
                    # Synthetic dry-run AppWorld rollouts
                    trajs = [
                        RolloutTrajectory(
                            task_id=tid,
                            group_idx=g,
                            seed=base_seed + g,
                            env_name="appworld",
                            messages=[
                                {"role": "system", "content": "appworld"},
                                {"role": "user", "content": f"task {tid}"},
                                {"role": "assistant", "content": "apis.supervisor.complete_task()"},
                            ],
                            reward=1.0 if ((t_idx + g + update_step) % 3 == 0) else 0.0,
                            binary_passed=((t_idx + g + update_step) % 3 == 0),
                            pass_fraction=1.0 if ((t_idx + g + update_step) % 3 == 0) else 0.0,
                            n_turns=4,
                        )
                        for g in range(cfg.group_size)
                    ]
                else:
                    trajs = env.rollout_group(
                        tid,
                        client=client,
                        model=current_policy_model,
                        group_size=cfg.group_size,
                        temperature=cfg.temperature,
                        max_tokens=cfg.max_tokens,
                        base_seed=base_seed,
                    )

            total_rollouts += len(trajs)
            total_groups += 1
            batch_groups_seen += 1

            rewards = [tr.reward for tr in trajs]
            batch_rewards.extend(rewards)
            batch_binary.extend([tr.binary_passed for tr in trajs])

            g_adv = compute_group_advantages(
                rewards,
                task_id=tid,
                eps=cfg.adv_eps,
                min_std=cfg.min_reward_std,
                adv_clip=cfg.adv_clip,
            )

            # Log sanitized rollout telemetry locally (outside repo)
            with rollout_log.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "epoch": epoch,
                            "step": update_step,
                            "task_id": tid,
                            "mean_reward": round(g_adv.mean_reward, 4),
                            "std_reward": round(g_adv.std_reward, 4),
                            "binary_pass_rate": round(
                                sum(1 for tr in trajs if tr.binary_passed) / max(1, len(trajs)), 4
                            ),
                            "skipped_zero_var": g_adv.skipped_zero_var,
                            "skip_reason": g_adv.skip_reason,
                        },
                        ensure_ascii=True,
                    )
                    + "\n"
                )

            if g_adv.skipped_zero_var:
                skipped_zero_var_groups += 1
                if g_adv.skip_reason == "all_pass_zero_var":
                    skipped_all_pass += 1
                elif g_adv.skip_reason == "all_fail_zero_var":
                    skipped_all_fail += 1
            else:
                active_groups += 1
                for tr, adv in zip(trajs, g_adv.advantages):
                    batch_trajs.append((tr, adv))

            is_last_in_epoch = t_idx == len(order)
            if batch_groups_seen >= cfg.batch_tasks_per_update or is_last_in_epoch:
                update_step += 1
                if trainer is not None:
                    loss_stats = trainer.update_on_trajectories(batch_trajs)
                    adapter_dir = trainer.save_adapter(f"lora_step_{update_step}")
                    # Attempt zero-restart runtime LoRA hot-reload into GPUs 0-3 vLLM
                    if isinstance(client, VLLMRolloutClient):
                        lora_alias = "grpo_rl_live"
                        ok = client.load_lora_adapter(lora_alias, adapter_dir)
                        hot_reload_supported = ok
                        if not ok:
                            raise RuntimeError(f"LoRA adapter load failed at update {update_step}")
                        current_policy_model = lora_alias
                else:
                    loss_stats = _simulate_dry_grpo_update(batch_trajs, cfg=cfg, step_idx=update_step)

                step_rec = {
                    "epoch": epoch,
                    "update_step": update_step,
                    "batch_groups": batch_groups_seen,
                    "active_rollouts": len(batch_trajs),
                    "mean_reward": round(sum(batch_rewards) / max(1, len(batch_rewards)), 4),
                    "binary_pass_rate": round(
                        sum(1 for b in batch_binary if b) / max(1, len(batch_binary)), 4
                    ),
                    **loss_stats,
                }
                step_curve.append(step_rec)
                if verbose:
                    print(
                        f"[r5-grpo] ep={epoch} step={update_step} "
                        f"reward={step_rec['mean_reward']:.3f} pass={step_rec['binary_pass_rate']:.3f} "
                        f"loss={step_rec['total_loss']:.4f} kl={step_rec['mean_kl']:.4f} "
                        f"active_rollouts={len(batch_trajs)}",
                        flush=True,
                    )
                batch_trajs = []
                batch_rewards = []
                batch_binary = []
                batch_groups_seen = 0

    rl_eval_model = current_policy_model
    if trainer is not None:
        final_adapter = trainer.save_adapter("lora_adapter_final")
        if isinstance(client, VLLMRolloutClient):
            if not client.load_lora_adapter("grpo_rl_final", final_adapter):
                raise RuntimeError("Final LoRA adapter load failed before evaluation")
            rl_eval_model = "grpo_rl_final"
            hot_reload_supported = True
        if rl_eval_model == served_name:
            raise RuntimeError("Final LoRA adapter aliases the base model")

    # ---- Exact T4 2x2 Held-Out Evaluation Matrix ----
    if cfg.env == "code_bundle":
        eval_records = env.evaluate_2x2(
            base_model=served_name,
            rl_model=rl_eval_model,
            client=client,
            max_tasks=effective_eval_tasks,
            eval_seeds=cfg.eval_seeds,
            max_tokens=cfg.max_tokens,
        )
    else:
        if is_dry:
            dry_c = _DryRunRolloutClient(seed=cfg.seed + 7)
            eval_records = {arm: [] for arm in ("base", "base_harness", "rl", "rl_harness")}
            for t_idx in range(effective_eval_tasks):
                tid = f"aw_eval_{t_idx:03d}"
                for s in cfg.eval_seeds:
                    for arm in ("base", "base_harness", "rl", "rl_harness"):
                        eval_records[arm].append(
                            dry_c.mock_eval_cell(arm=arm, task_id=tid, task_idx=t_idx, seed=s)
                        )
        else:
            eval_records = env.evaluate_2x2(
                base_model=served_name,
                rl_model=rl_eval_model,
                client=client,
                eval_split=cfg.eval_split,
                max_tasks=effective_eval_tasks,
                eval_seeds=cfg.eval_seeds,
                max_tokens=cfg.max_tokens,
                eval_temperature=cfg.eval_temperature,
            )

    matrix_2x2 = compute_2x2_evaluation_matrix(
        eval_records,
        n_resamples=cfg.n_bootstrap,
        pilot_mde=cfg.pilot_mde,
        seed=cfg.seed + 2026,
    )

    elapsed = round(time.perf_counter() - t0, 3)

    # Strictly sanitized numbers-only summary (passes summarize_rsi.py fail-closed leak guard!)
    sanitized_summary: dict[str, Any] = {
        "stage": "R5_t4_verifiable_grpo",
        "status": "completed",
        "mode": "dry_run" if is_dry else "live_gpu",
        "env": cfg.env,
        "backend": cfg.backend,
        "served_model": served_name,
        "elapsed_secs": elapsed,
        "config": {
            "group_size": cfg.group_size,
            "clip_low": cfg.clip_low,
            "clip_high": cfg.clip_high,
            "kl_beta": cfg.kl_beta,
            "lr": cfg.lr,
            "lora_r": cfg.lora_r,
            "lora_alpha": cfg.lora_alpha,
            "qlora_4bit": cfg.qlora_4bit,
            "reward_mode": cfg.reward_mode,
            "train_epochs": cfg.train_epochs,
            "grpo_epochs": cfg.grpo_epochs,
            "max_train_tasks": cfg.max_train_tasks,
            "max_eval_tasks": effective_eval_tasks,
            "test_split": cfg.test_split,
            "eval_split": cfg.eval_split if cfg.env == "appworld" else cfg.test_split,
            "eval_seeds": list(cfg.eval_seeds),
            **(
                {
                    "effective_baseline": sanitize_baseline_identity(
                        env.baseline_identity(),
                        no_think=no_think,
                        max_seq_length=cfg.max_seq_length,
                        max_turns=cfg.max_turns,
                    )
                }
                if cfg.env == "appworld" and env.baseline_identity() is not None
                else {}
            ),
        },
        "training_telemetry": {
            "total_rollouts": total_rollouts,
            "total_groups": total_groups,
            "active_groups": active_groups,
            "skipped_zero_var_groups": skipped_zero_var_groups,
            "skipped_all_pass_groups": skipped_all_pass,
            "skipped_all_fail_groups": skipped_all_fail,
            "zero_var_skip_rate": round(skipped_zero_var_groups / max(1, total_groups), 4),
            "n_update_steps": len(step_curve),
            "vllm_runtime_lora_hot_reload": hot_reload_supported,
            "reward_curve": [
                {
                    "step": s["update_step"],
                    "mean_reward": s["mean_reward"],
                    "binary_pass_rate": s["binary_pass_rate"],
                    "total_loss": s["total_loss"],
                    "mean_kl": s["mean_kl"],
                }
                for s in step_curve
            ],
        },
        "eval_2x2": matrix_2x2,
    }

    out_summary = runs_dir / "rsi_pod" / "r5_summary.json"
    out_summary.parent.mkdir(parents=True, exist_ok=True)
    out_summary.write_text(json.dumps(sanitized_summary, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return sanitized_summary


# ---------------------------------------------------------------------------
# Fast Offline CPU `--smoke-test` (<2s)
# ---------------------------------------------------------------------------


def run_smoke_test() -> dict[str, Any]:
    """Fast zero-GPU CPU smoke test verifying GRPO/DAPO math, zero-var skip, KL, and 2x2 matrix."""
    t0 = time.perf_counter()

    # 1. Verify group-relative advantage math + DAPO zero-variance group skipping
    mixed = compute_group_advantages([1.0, 1.0, 0.5, 0.0], task_id="mixed")
    assert not mixed.skipped_zero_var
    assert abs(sum(mixed.advantages)) < 1e-5
    assert mixed.advantages[0] > 0.0 and mixed.advantages[-1] < 0.0

    all_pass = compute_group_advantages([1.0, 1.0, 1.0, 1.0], task_id="all_pass")
    assert all_pass.skipped_zero_var and all_pass.skip_reason == "all_pass_zero_var"
    assert all(a == 0.0 for a in all_pass.advantages)

    all_fail = compute_group_advantages([0.0, 0.0, 0.0, 0.0], task_id="all_fail")
    assert all_fail.skipped_zero_var and all_fail.skip_reason == "all_fail_zero_var"

    # 2. Verify k3 KL estimator (exact 0 at identity, strictly positive when drifted)
    assert abs(compute_dapo_kl_k3(-1.5, -1.5)) < 1e-12
    assert compute_dapo_kl_k3(-1.0, -1.5) > 0.0
    assert compute_dapo_kl_k3(-2.0, -1.5) > 0.0

    # 3. Verify DAPO asymmetric clipping (clip_low=0.20 -> 0.80, clip_high=0.28 -> 1.28) + token mask
    loss_check = compute_dapo_clipped_surrogate_loss(
        logp_cur=[[-0.5, -0.7, -1.0], [-0.5, -1.8, -1.0]],
        logp_old=[[-0.5, -1.0, -1.0], [-0.5, -1.0, -1.0]],
        logp_ref=[[-0.5, -1.0, -1.0], [-0.5, -1.0, -1.0]],
        advantages=[1.0, -1.0],
        token_masks=[[0, 1, 1], [0, 1, 1]],
        clip_low=0.20,
        clip_high=0.28,
        kl_beta=0.04,
    )
    assert loss_check["n_active_tokens"] == 4.0
    assert loss_check["clip_high_frac"] > 0.0  # exp(0.3) ~= 1.3498 > 1.28 -> clipped high
    assert loss_check["clip_low_frac"] > 0.0   # exp(-0.8) ~= 0.4493 < 0.80 -> clipped low
    assert loss_check["mean_kl"] > 0.0

    # 4. Run full dry-run pipeline on code_bundle (subset of TRAIN_30 / TEST_30) + 2x2 matrix
    with tempfile.TemporaryDirectory(prefix="grpo_t4_smoke_") as td:
        cfg = GRPOConfig(
            env="code_bundle",
            backend="dry_run",
            group_size=4,
            train_epochs=1,
            batch_tasks_per_update=3,
            max_turns=1,
            max_train_tasks=5,
            max_eval_tasks=15,
            eval_seeds=(100, 101),
            n_bootstrap=1000,
            pilot_mde=0.08,
            seed=42,
        )
        summary = run_grpo_t4_pipeline(
            cfg=cfg,
            runs_dir=Path(td),
            served_name="smoke-qwen3-14b",
            verbose=False,
        )
        assert summary["training_telemetry"]["skipped_zero_var_groups"] >= 1
        assert summary["training_telemetry"]["active_groups"] >= 1
        assert summary["eval_2x2"]["primary_rl_minus_base"]["pass_at_1_bootstrap_ci"]["mean_diff"] > 0.0

        # Verify fail-closed leak guard passes cleanly on r5_summary.json
        import summarize_rsi as SUM

        viols = SUM.scan_summary_for_leaks(summary)
        assert not viols, f"r5_summary failed leak guard: {viols}"

    return {
        "smoke_test_passed": True,
        "elapsed_secs": round(time.perf_counter() - t0, 3),
        "math_checks": {
            "mixed_group_mean_adv": round(sum(mixed.advantages) / len(mixed.advantages), 6),
            "all_pass_skipped": all_pass.skipped_zero_var,
            "all_fail_skipped": all_fail.skipped_zero_var,
            "dapo_loss_check": loss_check,
        },
        "r5_summary": summary,
    }


def _parse_seeds(raw: str) -> tuple[int, ...]:
    parts = [p.strip() for p in raw.replace(" ", ",").split(",") if p.strip()]
    return tuple(int(p) for p in parts) if parts else (100,)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--smoke-test", action="store_true", help="Fast offline CPU smoke test (<2s).")
    ap.add_argument("--env", choices=("code_bundle", "appworld"), default="code_bundle")
    ap.add_argument("--backend", choices=("lora", "dry_run"), default="lora")
    ap.add_argument("--model-path", default=os.environ.get("MODEL_PATH", ""))
    ap.add_argument("--served-name", default=os.environ.get("SERVED_NAME", "qwen3-rsi"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8766")))
    ap.add_argument("--base-url", default=os.environ.get("LAB_PROXY_URL", ""))
    ap.add_argument("--runs-dir", default=os.environ.get("LAB_RUNS_DIR", str(Path.home() / "lab_runs")))
    ap.add_argument("--harness-dir", default="", help="Optional AppWorld harness directory for 2x2 eval.")
    ap.add_argument("--group-size", type=int, default=8)
    ap.add_argument("--clip-low", type=float, default=0.20)
    ap.add_argument("--clip-high", type=float, default=0.28)
    ap.add_argument("--kl-beta", type=float, default=0.04)
    ap.add_argument("--lr", type=float, default=1e-5)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--lora-alpha", type=int, default=32)
    ap.add_argument("--qlora-4bit", action="store_true")
    ap.add_argument("--reward-mode", choices=("dense_plus_binary", "binary"), default="dense_plus_binary")
    ap.add_argument("--train-epochs", type=int, default=1)
    ap.add_argument("--grpo-epochs", type=int, default=2)
    ap.add_argument("--batch-tasks", type=int, default=4)
    ap.add_argument("--max-turns", type=int, default=0, help="0 = auto (2 for code_bundle, 40 for appworld).")
    ap.add_argument("--max-tokens", type=int, default=1536)
    ap.add_argument("--max-seq-length", type=int, default=4096)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--max-train-tasks", type=int, default=30)
    ap.add_argument(
        "--test-split",
        choices=("core15", "test30", "powered100"),
        default="test30",
        help="Held-out split for --env code_bundle (default: test30; powered100 = 100 tasks).",
    )
    ap.add_argument("--max-eval-tasks", type=int, default=0, help="0 = full selected split (15/30/100 for code_bundle).")
    ap.add_argument("--eval-split", default="dev")
    ap.add_argument("--eval-seeds", default="100,101,102")
    ap.add_argument("--pilot-mde", type=float, default=0.08)
    ap.add_argument("--n-bootstrap", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument(
        "--baseline-contract",
        default=None,
        help="Opt-in versioned AppWorld baseline contract id from baseline.py (default: None = legacy R5).",
    )
    ap.add_argument(
        "--baseline-obs-char-limit",
        type=int,
        default=None,
        help="Explicit observation char cap required by non-legacy baseline contracts (e.g. 6000).",
    )
    ap.add_argument("--no-think", action="store_true", default=os.environ.get("POD_NO_THINK", "1") != "0")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    if a.smoke_test:
        res = run_smoke_test()
        print(json.dumps(res, indent=2, ensure_ascii=True))
        return 0

    if a.backend == "lora" and not a.model_path:
        ap.error("--model-path (local directory, zero HF downloads) is required for --backend lora")

    max_turns = a.max_turns if a.max_turns > 0 else (2 if a.env == "code_bundle" else 40)
    cfg = GRPOConfig(
        env=a.env,
        backend=a.backend,
        group_size=a.group_size,
        clip_low=a.clip_low,
        clip_high=a.clip_high,
        kl_beta=a.kl_beta,
        lr=a.lr,
        lora_r=a.lora_r,
        lora_alpha=a.lora_alpha,
        qlora_4bit=a.qlora_4bit,
        reward_mode=a.reward_mode,
        train_epochs=a.train_epochs,
        grpo_epochs=a.grpo_epochs,
        batch_tasks_per_update=a.batch_tasks,
        max_turns=max_turns,
        max_tokens=a.max_tokens,
        max_seq_length=a.max_seq_length,
        temperature=a.temperature,
        max_train_tasks=a.max_train_tasks,
        max_eval_tasks=a.max_eval_tasks,
        test_split=a.test_split,
        eval_split=a.eval_split,
        eval_seeds=_parse_seeds(a.eval_seeds),
        pilot_mde=a.pilot_mde,
        n_bootstrap=a.n_bootstrap,
        seed=a.seed,
        baseline_contract=a.baseline_contract,
        baseline_obs_char_limit=a.baseline_obs_char_limit,
    )
    summary = run_grpo_t4_pipeline(
        cfg=cfg,
        runs_dir=Path(a.runs_dir).expanduser(),
        model_path=a.model_path,
        served_name=a.served_name,
        port=a.port,
        base_url=a.base_url or None,
        harness_dir=a.harness_dir or None,
        no_think=a.no_think,
        verbose=not a.quiet,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
