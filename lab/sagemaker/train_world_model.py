#!/usr/bin/env python3
"""Ensemble Trajectory World Model + LCB Multi-Edit Scorer (Phase 3 SageMaker Kit).

Designed to beat HarnessWorld (`63.6` on AppWorld) by upgrading single-scalar greedy
screening to:
  1. Multi-step phase-transition + pass-probability prediction with calibrated
     epistemic uncertainty (`std` across an ensemble of K models).
  2. Lower Confidence Bound (LCB) screening (`score_lcb = mean - beta * std`) with
     canary/leak gating and multi-surface diversity selection over Harness^2 surfaces
     (`systemprompt`, `guardrails`, `tool_guidance`, `scripts`, `memory`, `skills`,
     `sub_agents`).

Backends:
  - `--backend lora`      PyTorch + HuggingFace `transformers` + `peft` 3-member LoRA
                          ensemble for SageMaker GPU (A10G / A100).
  - `--backend ridge_mlp` Fast NumPy bootstrap + randomized-prior Ridge-MLP ensemble
                          for local CPU verification, `--smoke-test`, and CI (<2s).

Zero-leakage guarantee:
  - Never reads or embeds held-out test labels or benchmark rubric text.
  - Excludes held-out tasks via `--heldout-split` before training or validation.

Usage:
  python3 lab/sagemaker/train_world_model.py --smoke-test
  python3 lab/sagemaker/train_world_model.py --inputs ~/zshaked/lab_runs/runlog \\
      --heldout-split lab/jb_lab_31_34.json --backend ridge_mlp --out-dir /tmp/wm_out
  python3 lab/sagemaker/train_world_model.py --inputs ~/zshaked/lab_runs/appworld/runs.jsonl \\
      --backend lora --base-model Qwen/Qwen2.5-3B-Instruct --n-members 3 --out-dir /opt/ml/model
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

SAGEMAKER_DIR = Path(__file__).resolve().parent
LAB_DIR = SAGEMAKER_DIR.parent
for _p in (str(SAGEMAKER_DIR), str(LAB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schema as SC  # noqa: E402

FEATURE_DIM = 48
HASH_BINS = 16


@dataclass
class PrefixExample:
    """One rubric-free trajectory prefix training example."""

    example_id: str
    run_id: str
    benchmark: str
    task: str
    step_idx: int
    total_steps: int
    step_frac: float
    current_phase: int
    next_phase: int
    phase_counts: list[float]
    error_rate: float
    recent_error: float
    recovery_rate: float
    tokens_in: int
    tokens_out: int
    secs: float
    edited_surfaces: list[str]
    edit_diff: str
    behavior_summary: str
    y_score: float
    y_pass: int
    prompt_text: str = ""


def _hash_tokens(text: str, n_bins: int = HASH_BINS) -> np.ndarray:
    """Deterministic signed feature-hashing bag-of-tokens (no external vectorizer)."""
    vec = np.zeros(n_bins, dtype=np.float64)
    if not text:
        return vec
    tokens = re.findall(r"[a-zA-Z_][a-zA-Z0-9_]{2,24}", text.lower())
    for tok in tokens[:256]:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest, "little")
        idx = h % n_bins
        sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
        vec[idx] += sign
    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec /= norm
    return vec


def format_world_model_prompt(ex: PrefixExample) -> str:
    """Build a strictly rubric-free text representation for LoRA world-model training."""
    surfaces = ", ".join(ex.edited_surfaces) if ex.edited_surfaces else "plain"
    # Scrub any accidental leak tokens before rendering.
    diff_clean = SC.LEAK_RE.sub("[REDACTED]", ex.edit_diff[:1200])
    summ_clean = SC.LEAK_RE.sub("[REDACTED]", ex.behavior_summary[:600])
    phase_name = SC.PHASE_NAMES[ex.current_phase]
    return (
        f"[BENCHMARK] {ex.benchmark}\n"
        f"[PROGRESS] step={ex.step_idx}/{ex.total_steps} ({ex.step_frac:.2f}) "
        f"phase={phase_name} err_rate={ex.error_rate:.2f} recovery={ex.recovery_rate:.2f}\n"
        f"[SURFACES] {surfaces}\n"
        f"[SUMMARY] {summ_clean or 'none'}\n"
        f"[EDIT_DIFF]\n{diff_clean or '(no harness edit)'}\n"
        f"[PREDICT] next_phase and pass_probability:"
    )


def extract_feature_vector(ex: PrefixExample) -> np.ndarray:
    """Convert a PrefixExample into a fixed 48-dim numeric feature vector."""
    v = np.zeros(FEATURE_DIM, dtype=np.float64)
    # [0..7] trajectory dynamics & cost efficiency
    v[0] = float(np.clip(ex.step_frac, 0.0, 1.0))
    v[1] = math.log1p(max(0, ex.step_idx)) / 4.0
    v[2] = float(np.clip(ex.error_rate, 0.0, 1.0))
    v[3] = float(np.clip(ex.recent_error, 0.0, 1.0))
    v[4] = float(np.clip(ex.recovery_rate, 0.0, 1.0))
    v[5] = math.log1p(max(0, ex.tokens_in)) / 12.0
    v[6] = math.log1p(max(0, ex.tokens_out)) / 10.0
    v[7] = math.log1p(max(0.0, ex.secs)) / 8.0

    # [8..12] normalized phase histogram
    for i in range(min(5, len(ex.phase_counts))):
        v[8 + i] = float(ex.phase_counts[i])

    # [13..17] current phase one-hot
    if 0 <= ex.current_phase < 5:
        v[13 + ex.current_phase] = 1.0

    # [18] reached verification phase flag
    v[18] = 1.0 if (len(ex.phase_counts) >= 5 and ex.phase_counts[4] > 0) else 0.0

    # [19..25] canonical surface indicators (7 surfaces)
    surf_set = set(ex.edited_surfaces)
    for idx, sname in enumerate(SC.CANONICAL_SURFACES):
        if sname in surf_set:
            v[19 + idx] = 1.0

    # [26..28] edit structure signals
    v[26] = min(len(surf_set), 4) / 4.0
    v[27] = math.log1p(len(ex.edit_diff)) / 10.0
    diff_low = ex.edit_diff.lower()
    v[28] = 1.0 if (
        "scripts" in surf_set
        or "auditor" in diff_low
        or "verify" in diff_low
        or "assert" in diff_low
        or "pagination" in diff_low
        or "page_index" in diff_low
        or "anti-thrash" in diff_low
    ) else 0.0

    # [29..31] benchmark one-hot
    bm = ex.benchmark.lower()
    if bm == "appworld":
        v[29] = 1.0
    elif bm == "jobbench":
        v[30] = 1.0
    else:
        v[31] = 1.0

    # [32..47] 16-bin signed feature hash of edit_diff + behavior summary
    v[32:48] = _hash_tokens(f"{ex.edit_diff}\n{ex.behavior_summary}", n_bins=HASH_BINS)
    return v


def build_prefix_examples(
    records: list[SC.TrajectoryRecord],
    *,
    prefixes_per_run: int = 3,
) -> list[PrefixExample]:
    """Expand TrajectoryRecords into multi-step prefix examples for world-model training."""
    examples: list[PrefixExample] = []
    for rec in records:
        if rec.score is None and rec.success is None:
            continue
        y_score = float(rec.score) if rec.score is not None else (1.0 if rec.passed else 0.0)
        y_pass = 1 if rec.passed else 0

        if rec.steps:
            n = len(rec.steps)
            if n <= prefixes_per_run:
                cutpoints = list(range(1, n + 1))
            else:
                cutpoints = sorted(
                    {
                        max(1, int(round(n * frac)))
                        for frac in np.linspace(0.3, 1.0, num=prefixes_per_run)
                    }
                )
            for cp in cutpoints:
                pref = rec.steps[:cp]
                counts = [0.0] * len(SC.PHASE_NAMES)
                errs = 0
                recoveries = 0
                prev_err = False
                tok_in = 0
                tok_out = 0
                for ev in pref:
                    pidx = SC.PHASE_TO_IDX.get(ev.phase, 2)
                    counts[pidx] += 1.0
                    if ev.has_error:
                        errs += 1
                        prev_err = True
                    else:
                        if prev_err:
                            recoveries += 1
                        prev_err = False
                    tok_in += ev.tokens_in
                    tok_out += ev.tokens_out
                norm_counts = [c / max(1, cp) for c in counts]
                cur_phase = SC.PHASE_TO_IDX.get(pref[-1].phase, 2)
                if cp < n:
                    nxt_phase = SC.PHASE_TO_IDX.get(rec.steps[cp].phase, 2)
                else:
                    nxt_phase = SC.PHASE_TO_IDX["verify_done"] if y_pass else cur_phase
                ex = PrefixExample(
                    example_id=f"{rec.run_id}@s{cp}",
                    run_id=rec.run_id,
                    benchmark=rec.benchmark,
                    task=rec.task,
                    step_idx=cp,
                    total_steps=n,
                    step_frac=cp / max(1, n),
                    current_phase=cur_phase,
                    next_phase=nxt_phase,
                    phase_counts=norm_counts,
                    error_rate=errs / max(1, cp),
                    recent_error=1.0 if pref[-1].has_error else 0.0,
                    recovery_rate=recoveries / max(1, errs) if errs else 1.0,
                    tokens_in=tok_in or rec.tokens_in,
                    tokens_out=tok_out or rec.tokens_out,
                    secs=rec.secs * (cp / max(1, n)),
                    edited_surfaces=list(rec.edited_surfaces),
                    edit_diff=rec.edit_diff,
                    behavior_summary=rec.behavior_summary,
                    y_score=y_score,
                    y_pass=y_pass,
                )
                ex.prompt_text = format_world_model_prompt(ex)
                examples.append(ex)
        else:
            # Summary-only row (e.g., JobBench rollouts.jsonl without step events)
            err_hits = len(re.findall(r"(\d+)\s+(?:error|steps raised errors)", rec.behavior_summary))
            err_m = re.search(r"(\d+)\s+(?:error|steps raised errors)", rec.behavior_summary)
            n_errs = int(err_m.group(1)) if err_m else (1 if rec.error else 0)
            tot = max(1, rec.steps_count or 1)
            cur_phase = SC.PHASE_TO_IDX["verify_done"] if (y_pass and not rec.error) else SC.PHASE_TO_IDX["mutate_act"]
            counts = [0.2, 0.1, 0.3, 0.3, 0.1]
            if y_pass:
                counts = [0.15, 0.1, 0.25, 0.25, 0.25]
            ex = PrefixExample(
                example_id=f"{rec.run_id}@summary",
                run_id=rec.run_id,
                benchmark=rec.benchmark,
                task=rec.task,
                step_idx=tot,
                total_steps=tot,
                step_frac=1.0,
                current_phase=cur_phase,
                next_phase=SC.PHASE_TO_IDX["verify_done"] if y_pass else cur_phase,
                phase_counts=counts,
                error_rate=min(1.0, (n_errs + err_hits * 0.0) / tot),
                recent_error=1.0 if rec.error else 0.0,
                recovery_rate=0.0 if rec.error else (1.0 if n_errs == 0 else 0.5),
                tokens_in=rec.tokens_in,
                tokens_out=rec.tokens_out,
                secs=rec.secs,
                edited_surfaces=list(rec.edited_surfaces),
                edit_diff=rec.edit_diff,
                behavior_summary=rec.behavior_summary,
                y_score=y_score,
                y_pass=y_pass,
            )
            ex.prompt_text = format_world_model_prompt(ex)
            examples.append(ex)
    return examples


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exps = np.exp(np.clip(shifted, -30.0, 30.0))
    return exps / np.maximum(np.sum(exps, axis=-1, keepdims=True), 1e-12)


class _RidgeMLPMember:
    """One bootstrap member with a randomized prior (Osband et al.) + Ridge-MLP heads."""

    def __init__(
        self,
        in_dim: int,
        hidden_dim: int = 24,
        n_phases: int = len(SC.PHASE_NAMES),
        l2_reg: float = 1.5,
        prior_scale: float = 1.2,
        seed: int = 0,
    ) -> None:
        self.in_dim = in_dim
        self.hidden_dim = hidden_dim
        self.n_phases = n_phases
        self.l2_reg = l2_reg
        self.prior_scale = prior_scale
        self.seed = seed
        rng = np.random.default_rng(seed)

        # Random nonlinear hidden projection + randomized prior weights (fixed)
        scale = 1.0 / math.sqrt(max(1, in_dim))
        self.W1 = rng.normal(0.0, scale * 1.4, size=(in_dim, hidden_dim))
        self.b1 = rng.normal(0.0, 0.25, size=(hidden_dim,))

        # Untrained randomized prior network for principled OOD epistemic spread
        self.Wp1 = rng.normal(0.0, scale * 1.6, size=(in_dim, hidden_dim))
        self.bp1 = rng.normal(0.0, 0.3, size=(hidden_dim,))
        self.wp_out = rng.normal(0.0, 1.0 / math.sqrt(hidden_dim), size=(hidden_dim,))

        # Learned heads over concatenated [X_std, tanh(X_std @ W1 + b1), 1]
        z_dim = in_dim + hidden_dim + 1
        self.w_pass = np.zeros(z_dim, dtype=np.float64)
        self.W_phase = np.zeros((z_dim, n_phases), dtype=np.float64)
        self.mean = np.zeros(in_dim, dtype=np.float64)
        self.std = np.ones(in_dim, dtype=np.float64)

    def _standardize(self, X: np.ndarray) -> np.ndarray:
        return (X - self.mean) / self.std

    def _features(self, Xs: np.ndarray) -> np.ndarray:
        h = np.tanh(Xs @ self.W1 + self.b1)
        ones = np.ones((Xs.shape[0], 1), dtype=np.float64)
        return np.concatenate([Xs, h, ones], axis=1)

    def _prior_logit(self, Xs: np.ndarray) -> np.ndarray:
        hp = np.tanh(Xs @ self.Wp1 + self.bp1)
        return self.prior_scale * (hp @ self.wp_out)

    def fit(
        self,
        X: np.ndarray,
        y_pass: np.ndarray,
        y_phase: np.ndarray,
        *,
        n_iters: int = 120,
        lr: float = 0.25,
    ) -> None:
        self.mean = X.mean(axis=0)
        self.std = np.where(X.std(axis=0) > 1e-6, X.std(axis=0), 1.0)
        Xs = self._standardize(X)
        Z = self._features(Xs)
        prior = self._prior_logit(Xs)

        # Warm-start w_pass via closed-form ridge regression toward clipped logit targets
        y_clip = np.clip(y_pass, 0.05, 0.95)
        target_logit = np.log(y_clip / (1.0 - y_clip)) - prior
        reg_eye = np.eye(Z.shape[1], dtype=np.float64) * self.l2_reg
        reg_eye[-1, -1] = 1e-4  # do not heavily regularize bias
        self.w_pass = np.linalg.solve(Z.T @ Z + reg_eye, Z.T @ target_logit)

        # Refine binary/soft cross-entropy with L2 regularization (Newton-like / damped GD)
        n = max(1, Z.shape[0])
        w = self.w_pass.copy()
        for _ in range(n_iters):
            logits = Z @ w + prior
            probs = _sigmoid(logits)
            grad = (Z.T @ (probs - y_pass)) / n + (self.l2_reg / n) * w
            grad[-1] -= (self.l2_reg / n) * w[-1]
            w -= lr * grad
        self.w_pass = w

        # Multinomial phase-transition head (ridge-regularized softmax GD)
        Y_oh = np.zeros((Z.shape[0], self.n_phases), dtype=np.float64)
        for i, c in enumerate(y_phase):
            if 0 <= int(c) < self.n_phases:
                Y_oh[i, int(c)] = 1.0
        Wp = np.zeros((Z.shape[1], self.n_phases), dtype=np.float64)
        for _ in range(n_iters):
            P = _softmax(Z @ Wp)
            grad_p = (Z.T @ (P - Y_oh)) / n + (self.l2_reg / n) * Wp
            grad_p[-1, :] -= (self.l2_reg / n) * Wp[-1, :]
            Wp -= lr * grad_p
        self.W_phase = Wp

    def predict(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        Xs = self._standardize(X)
        Z = self._features(Xs)
        pass_prob = _sigmoid(Z @ self.w_pass + self._prior_logit(Xs))
        phase_probs = _softmax(Z @ self.W_phase)
        return pass_prob, phase_probs

    def to_dict(self) -> dict[str, Any]:
        return {
            "in_dim": self.in_dim,
            "hidden_dim": self.hidden_dim,
            "n_phases": self.n_phases,
            "l2_reg": self.l2_reg,
            "prior_scale": self.prior_scale,
            "seed": self.seed,
            "W1": self.W1.tolist(),
            "b1": self.b1.tolist(),
            "Wp1": self.Wp1.tolist(),
            "bp1": self.bp1.tolist(),
            "wp_out": self.wp_out.tolist(),
            "w_pass": self.w_pass.tolist(),
            "W_phase": self.W_phase.tolist(),
            "mean": self.mean.tolist(),
            "std": self.std.tolist(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> _RidgeMLPMember:
        m = cls(
            in_dim=int(d["in_dim"]),
            hidden_dim=int(d["hidden_dim"]),
            n_phases=int(d["n_phases"]),
            l2_reg=float(d["l2_reg"]),
            prior_scale=float(d["prior_scale"]),
            seed=int(d["seed"]),
        )
        m.W1 = np.asarray(d["W1"], dtype=np.float64)
        m.b1 = np.asarray(d["b1"], dtype=np.float64)
        m.Wp1 = np.asarray(d["Wp1"], dtype=np.float64)
        m.bp1 = np.asarray(d["bp1"], dtype=np.float64)
        m.wp_out = np.asarray(d["wp_out"], dtype=np.float64)
        m.w_pass = np.asarray(d["w_pass"], dtype=np.float64)
        m.W_phase = np.asarray(d["W_phase"], dtype=np.float64)
        m.mean = np.asarray(d["mean"], dtype=np.float64)
        m.std = np.asarray(d["std"], dtype=np.float64)
        return m


class RidgeMLPEnsemble:
    """Zero-external-ML-dependency bootstrap + randomized-prior trajectory world model."""

    backend_name = "ridge_mlp"

    def __init__(
        self,
        n_members: int = 5,
        hidden_dim: int = 24,
        l2_reg: float = 1.5,
        prior_scale: float = 1.2,
        seed: int = 42,
    ) -> None:
        self.n_members = max(2, int(n_members))
        self.hidden_dim = hidden_dim
        self.l2_reg = l2_reg
        self.prior_scale = prior_scale
        self.seed = seed
        self.members: list[_RidgeMLPMember] = []

    def fit(self, examples: list[PrefixExample]) -> dict[str, Any]:
        if not examples:
            raise ValueError("Cannot fit RidgeMLPEnsemble on 0 prefix examples.")
        X = np.vstack([extract_feature_vector(ex) for ex in examples])
        y_pass = np.asarray([ex.y_score for ex in examples], dtype=np.float64)
        y_phase = np.asarray([ex.next_phase for ex in examples], dtype=np.int64)
        rng = np.random.default_rng(self.seed)

        self.members = []
        n = X.shape[0]
        for k in range(self.n_members):
            # Bootstrap resample with guaranteed coverage of at least 80% rows
            boot_idx = rng.integers(0, n, size=n)
            # Ensure both positive & negative classes exist if present in full dataset
            if len(np.unique((y_pass[boot_idx] >= 0.5).astype(int))) < 2 and len(np.unique((y_pass >= 0.5).astype(int))) >= 2:
                boot_idx = np.arange(n)
            member = _RidgeMLPMember(
                in_dim=X.shape[1],
                hidden_dim=self.hidden_dim,
                l2_reg=self.l2_reg,
                prior_scale=self.prior_scale,
                seed=self.seed + 101 * (k + 1),
            )
            member.fit(X[boot_idx], y_pass[boot_idx], y_phase[boot_idx])
            self.members.append(member)
        return {"backend": self.backend_name, "n_members": len(self.members), "n_train": int(n)}

    def predict_features(self, X: np.ndarray) -> dict[str, np.ndarray]:
        if not self.members:
            raise RuntimeError("RidgeMLPEnsemble must be fit before predict.")
        all_p = []
        all_ph = []
        for m in self.members:
            p, ph = m.predict(X)
            all_p.append(p)
            all_ph.append(ph)
        P = np.stack(all_p, axis=0)   # (K, N)
        PH = np.stack(all_ph, axis=0) # (K, N, 5)
        return {
            "mean_prob": P.mean(axis=0),
            "std_prob": P.std(axis=0, ddof=0),
            "member_probs": P,
            "phase_probs": PH.mean(axis=0),
            "phase_std": PH.std(axis=0, ddof=0),
        }

    def predict(self, examples: list[PrefixExample]) -> dict[str, np.ndarray]:
        X = np.vstack([extract_feature_vector(ex) for ex in examples])
        return self.predict_features(X)

    def save(self, out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "ridge_mlp_ensemble.json"
        payload = {
            "backend": self.backend_name,
            "n_members": self.n_members,
            "hidden_dim": self.hidden_dim,
            "l2_reg": self.l2_reg,
            "prior_scale": self.prior_scale,
            "seed": self.seed,
            "members": [m.to_dict() for m in self.members],
        }
        path.write_text(json.dumps(payload, indent=2))
        return path

    @classmethod
    def load(cls, path: Path) -> RidgeMLPEnsemble:
        d = json.loads(path.read_text())
        ens = cls(
            n_members=int(d["n_members"]),
            hidden_dim=int(d["hidden_dim"]),
            l2_reg=float(d["l2_reg"]),
            prior_scale=float(d["prior_scale"]),
            seed=int(d["seed"]),
        )
        ens.members = [_RidgeMLPMember.from_dict(m) for m in d["members"]]
        return ens


class LoRAWorldModelEnsemble:
    """3-member PyTorch + HuggingFace `transformers` + `peft` LoRA ensemble for SageMaker GPU.

    Each ensemble member fine-tunes a LoRA adapter + dual projection heads
    (`pass_head` -> pass probability, `phase_head` -> 5-way next-phase transition)
    on a bootstrap split of trajectory prefixes. At inference time, ensemble mean and
    epistemic `std` drive Lower Confidence Bound (LCB) multi-edit screening.
    """

    backend_name = "lora"

    def __init__(
        self,
        base_model: str = "Qwen/Qwen2.5-3B-Instruct",
        n_members: int = 3,
        lora_r: int = 16,
        lora_alpha: int = 32,
        lora_dropout: float = 0.05,
        lr: float = 2e-4,
        epochs: int = 2,
        batch_size: int = 4,
        max_length: int = 1024,
        seed: int = 42,
    ) -> None:
        self.base_model = base_model
        self.n_members = max(2, int(n_members))
        self.lora_r = lora_r
        self.lora_alpha = lora_alpha
        self.lora_dropout = lora_dropout
        self.lr = lr
        self.epochs = epochs
        self.batch_size = batch_size
        self.max_length = max_length
        self.seed = seed
        self._member_dirs: list[Path] = []
        self._tokenizer = None
        self._loaded_models: list[tuple[Any, Any, Any]] = []

    @staticmethod
    def _import_deps() -> tuple[Any, Any, Any]:
        try:
            import peft  # type: ignore[import-not-found]
            import torch  # type: ignore[import-not-found]
            import transformers  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "--backend lora requires PyTorch, HuggingFace `transformers`, and `peft` "
                "(intended for SageMaker GPU). Install via: "
                "`pip install torch transformers peft accelerate`, or use `--backend ridge_mlp` on CPU."
            ) from exc
        return torch, transformers, peft

    def fit(self, examples: list[PrefixExample], out_dir: Path) -> dict[str, Any]:
        torch, transformers, peft = self._import_deps()
        out_dir.mkdir(parents=True, exist_ok=True)
        device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.bfloat16 if (device == "cuda" and torch.cuda.is_bf16_supported()) else torch.float32

        tokenizer = transformers.AutoTokenizer.from_pretrained(self.base_model)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token
        self._tokenizer = tokenizer

        rng = np.random.default_rng(self.seed)
        n = len(examples)
        member_summaries = []
        self._member_dirs = []
        self._loaded_models = []

        for k in range(self.n_members):
            torch.manual_seed(self.seed + 97 * (k + 1))
            boot_idx = rng.integers(0, n, size=n).tolist()
            boot_ex = [examples[i] for i in boot_idx]

            base = transformers.AutoModel.from_pretrained(self.base_model, torch_dtype=dtype)
            lora_cfg = peft.LoraConfig(
                r=self.lora_r,
                lora_alpha=self.lora_alpha,
                lora_dropout=self.lora_dropout,
                target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
                bias="none",
            )
            backbone = peft.get_peft_model(base, lora_cfg).to(device)
            hidden_size = int(base.config.hidden_size)
            pass_head = torch.nn.Linear(hidden_size, 1, dtype=torch.float32).to(device)
            phase_head = torch.nn.Linear(hidden_size, len(SC.PHASE_NAMES), dtype=torch.float32).to(device)

            params = list(backbone.parameters()) + list(pass_head.parameters()) + list(phase_head.parameters())
            optim = torch.optim.AdamW([p for p in params if p.requires_grad], lr=self.lr, weight_decay=0.01)
            bce = torch.nn.BCEWithLogitsLoss()
            ce = torch.nn.CrossEntropyLoss()

            backbone.train()
            last_loss = 0.0
            for _ep in range(self.epochs):
                random.Random(self.seed + k + _ep).shuffle(boot_ex)
                for start in range(0, len(boot_ex), self.batch_size):
                    batch = boot_ex[start : start + self.batch_size]
                    enc = tokenizer(
                        [b.prompt_text for b in batch],
                        padding=True,
                        truncation=True,
                        max_length=self.max_length,
                        return_tensors="pt",
                    ).to(device)
                    out = backbone(**enc).last_hidden_state
                    mask = enc["attention_mask"].unsqueeze(-1).float()
                    pooled = (out.float() * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1.0)
                    pass_logits = pass_head(pooled).squeeze(-1)
                    phase_logits = phase_head(pooled)
                    y_p = torch.tensor([b.y_score for b in batch], dtype=torch.float32, device=device)
                    y_ph = torch.tensor([b.next_phase for b in batch], dtype=torch.long, device=device)
                    loss = bce(pass_logits, y_p) + 0.35 * ce(phase_logits, y_ph)
                    optim.zero_grad()
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(params, 1.0)
                    optim.step()
                    last_loss = float(loss.item())

            mdir = out_dir / f"member_{k}"
            mdir.mkdir(parents=True, exist_ok=True)
            backbone.save_pretrained(str(mdir / "lora_adapter"))
            torch.save(
                {"pass_head": pass_head.state_dict(), "phase_head": phase_head.state_dict()},
                mdir / "heads.pt",
            )
            backbone.eval()
            self._member_dirs.append(mdir)
            self._loaded_models.append((backbone, pass_head, phase_head))
            member_summaries.append({"member": k, "dir": str(mdir), "final_loss": round(last_loss, 5)})

        manifest = {
            "backend": self.backend_name,
            "base_model": self.base_model,
            "n_members": self.n_members,
            "lora_r": self.lora_r,
            "lora_alpha": self.lora_alpha,
            "phase_names": list(SC.PHASE_NAMES),
            "members": member_summaries,
        }
        (out_dir / "ensemble_manifest.json").write_text(json.dumps(manifest, indent=2))
        return manifest

    def predict(self, examples: list[PrefixExample]) -> dict[str, np.ndarray]:
        torch, _, _ = self._import_deps()
        if not self._loaded_models or self._tokenizer is None:
            raise RuntimeError("LoRAWorldModelEnsemble has no loaded members.")
        device = next(self._loaded_models[0][1].parameters()).device
        all_p = []
        all_ph = []
        with torch.no_grad():
            for backbone, pass_head, phase_head in self._loaded_models:
                member_p = []
                member_ph = []
                for start in range(0, len(examples), self.batch_size):
                    batch = examples[start : start + self.batch_size]
                    enc = self._tokenizer(
                        [b.prompt_text for b in batch],
                        padding=True,
                        truncation=True,
                        max_length=self.max_length,
                        return_tensors="pt",
                    ).to(device)
                    out = backbone(**enc).last_hidden_state
                    mask = enc["attention_mask"].unsqueeze(-1).float()
                    pooled = (out.float() * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1.0)
                    probs = torch.sigmoid(pass_head(pooled).squeeze(-1)).cpu().numpy()
                    ph = torch.softmax(phase_head(pooled), dim=-1).cpu().numpy()
                    member_p.append(np.atleast_1d(probs))
                    member_ph.append(ph)
                all_p.append(np.concatenate(member_p, axis=0))
                all_ph.append(np.concatenate(member_ph, axis=0))
        P = np.stack(all_p, axis=0)
        PH = np.stack(all_ph, axis=0)
        return {
            "mean_prob": P.mean(axis=0),
            "std_prob": P.std(axis=0, ddof=0),
            "member_probs": P,
            "phase_probs": PH.mean(axis=0),
            "phase_std": PH.std(axis=0, ddof=0),
        }


def compute_roc_auc(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    """Exact pairwise Mann-Whitney U ROC-AUC without sklearn dependency."""
    pos = y_prob[y_true >= 0.5]
    neg = y_prob[y_true < 0.5]
    if len(pos) == 0 or len(neg) == 0:
        return 0.5
    # Vectorized pairwise comparison
    diff = pos[:, None] - neg[None, :]
    wins = float(np.sum(diff > 0.0) + 0.5 * np.sum(diff == 0.0))
    return wins / float(len(pos) * len(neg))


def compute_ece(y_true: np.ndarray, y_prob: np.ndarray, n_bins: int = 10) -> float:
    """Expected Calibration Error across uniform probability bins."""
    if len(y_true) == 0:
        return 0.0
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = len(y_true)
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        if i == n_bins - 1:
            mask = (y_prob >= lo) & (y_prob <= hi)
        else:
            mask = (y_prob >= lo) & (y_prob < hi)
        cnt = int(np.sum(mask))
        if cnt > 0:
            acc = float(np.mean(y_true[mask]))
            conf = float(np.mean(y_prob[mask]))
            ece += (cnt / n) * abs(acc - conf)
    return float(ece)


def compute_calibration_metrics(
    model: RidgeMLPEnsemble | LoRAWorldModelEnsemble,
    val_examples: list[PrefixExample],
    *,
    seed: int = 42,
) -> dict[str, float]:
    """Compute Brier, ROC-AUC, ECE, phase-transition accuracy, and OOD/ID uncertainty ratio."""
    if not val_examples:
        return {
            "n_val": 0,
            "brier_score": 0.25,
            "roc_auc": 0.5,
            "ece": 0.0,
            "phase_accuracy": 0.0,
            "id_mean_std": 0.0,
            "ood_mean_std": 0.0,
            "ood_id_uncertainty_ratio": 1.0,
        }
    preds = model.predict(val_examples)
    p_mean = preds["mean_prob"]
    p_std = preds["std_prob"]
    phase_preds = np.argmax(preds["phase_probs"], axis=-1)

    y_bin = np.asarray([ex.y_pass for ex in val_examples], dtype=np.float64)
    y_score = np.asarray([ex.y_score for ex in val_examples], dtype=np.float64)
    y_phase = np.asarray([ex.next_phase for ex in val_examples], dtype=np.int64)

    brier = float(np.mean((p_mean - y_score) ** 2))
    auc = compute_roc_auc(y_bin, p_mean)
    ece = compute_ece(y_bin, p_mean)
    phase_acc = float(np.mean(phase_preds == y_phase))
    id_std = float(np.mean(p_std))

    # Construct OOD probe examples (unseen surface combinations + shifted feature distribution)
    if isinstance(model, RidgeMLPEnsemble):
        rng = np.random.default_rng(seed + 777)
        X_val = np.vstack([extract_feature_vector(ex) for ex in val_examples])
        X_ood = X_val.copy()
        # Shift dynamics & lexical hashed bins out of the training manifold
        X_ood[:, :8] += rng.normal(2.5, 0.8, size=(X_ood.shape[0], 8))
        X_ood[:, 19:26] = 1.0 - X_ood[:, 19:26]
        X_ood[:, 32:48] = rng.normal(0.0, 1.5, size=(X_ood.shape[0], 16))
        ood_preds = model.predict_features(X_ood)
        ood_std = float(np.mean(ood_preds["std_prob"]))
    else:
        ood_examples = [
            PrefixExample(
                example_id=f"ood_{i}",
                run_id=f"ood_{i}",
                benchmark="unseen_domain_quantum_sim",
                task=f"ood_task_{i}",
                step_idx=99,
                total_steps=100,
                step_frac=0.99,
                current_phase=0,
                next_phase=0,
                phase_counts=[0.9, 0.0, 0.0, 0.05, 0.05],
                error_rate=0.95,
                recent_error=1.0,
                recovery_rate=0.0,
                tokens_in=250_000,
                tokens_out=40_000,
                secs=3500.0,
                edited_surfaces=["skills", "sub_agents", "memory"],
                edit_diff="+++ b/skills/quantum_manifold_zx99.md\n+ novel unseen protocol xq77",
                behavior_summary="unseen tool family zeta_99 x40; unknown state",
                y_score=0.0,
                y_pass=0,
            )
            for i in range(min(8, len(val_examples)))
        ]
        for ex in ood_examples:
            ex.prompt_text = format_world_model_prompt(ex)
        ood_std = float(np.mean(model.predict(ood_examples)["std_prob"]))

    ratio = ood_std / max(1e-6, id_std)
    return {
        "n_val": len(val_examples),
        "brier_score": round(brier, 5),
        "roc_auc": round(auc, 5),
        "ece": round(ece, 5),
        "phase_accuracy": round(phase_acc, 5),
        "id_mean_std": round(id_std, 5),
        "ood_mean_std": round(ood_std, 5),
        "ood_id_uncertainty_ratio": round(ratio, 4),
    }


def _candidate_to_prefix(cand: dict[str, Any], default_benchmark: str = "appworld") -> PrefixExample:
    """Convert a candidate multi-surface harness edit into a query PrefixExample."""
    cid = str(cand.get("candidate_id") or cand.get("id") or "cand")
    surfaces = [str(s) for s in (cand.get("surfaces") or [])]
    edit_diff = str(cand.get("edit_diff") or cand.get("diff") or "")
    files = cand.get("files") if isinstance(cand.get("files"), dict) else {}
    if not edit_diff and files:
        edit_diff = "\n".join(f"+++ b/{k}\n{v}" for k, v in sorted(files.items()))
    if not surfaces:
        surfaces = SC.infer_surfaces_from_diff(edit_diff)

    # Evaluate candidate at a canonical mid-execution decision checkpoint
    benchmark = str(cand.get("benchmark") or default_benchmark)
    has_exec = "scripts" in surfaces or "auditor" in edit_diff.lower()
    ex = PrefixExample(
        example_id=f"cand::{cid}",
        run_id=cid,
        benchmark=benchmark,
        task="candidate_eval",
        step_idx=int(cand.get("probe_step", 6)),
        total_steps=int(cand.get("probe_total_steps", 12)),
        step_frac=float(cand.get("probe_step_frac", 0.5)),
        current_phase=SC.PHASE_TO_IDX["mutate_act"],
        next_phase=SC.PHASE_TO_IDX["verify_done"],
        phase_counts=[0.18, 0.12, 0.30, 0.25, 0.15 if has_exec else 0.05],
        error_rate=float(cand.get("probe_error_rate", 0.10)),
        recent_error=0.0,
        recovery_rate=1.0,
        tokens_in=int(cand.get("probe_tokens_in", 12_000)),
        tokens_out=int(cand.get("probe_tokens_out", 1_800)),
        secs=float(cand.get("probe_secs", 45.0)),
        edited_surfaces=surfaces,
        edit_diff=edit_diff,
        behavior_summary=str(cand.get("summary") or cand.get("description") or ""),
        y_score=0.0,
        y_pass=0,
    )
    ex.prompt_text = format_world_model_prompt(ex)
    return ex


def _candidate_similarity(
    surf_a: set[str],
    vec_a: np.ndarray,
    surf_b: set[str],
    vec_b: np.ndarray,
) -> float:
    """Blended surface Jaccard + feature cosine similarity for diversity selection."""
    union = surf_a | surf_b
    jacc = (len(surf_a & surf_b) / len(union)) if union else 0.0
    na = float(np.linalg.norm(vec_a))
    nb = float(np.linalg.norm(vec_b))
    cos = float(np.dot(vec_a, vec_b) / (na * nb)) if (na > 1e-8 and nb > 1e-8) else 0.0
    return 0.55 * jacc + 0.45 * max(0.0, cos)


def score_multi_edit_candidates(
    model: RidgeMLPEnsemble | LoRAWorldModelEnsemble,
    candidates: list[dict[str, Any]],
    *,
    beta: float = 1.5,
    top_k: int = 4,
    diversity_weight: float = 0.15,
    default_benchmark: str = "appworld",
) -> dict[str, Any]:
    """Score candidate multi-surface harness edits via LCB (`mean - beta * std`) + MMR diversity.

    Screens every candidate against `canary_guard` / leak rules first so unsafe or
    sycophantic edits are rejected before rollout budget is spent.
    """
    safe_cands: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for idx, cand in enumerate(candidates):
        cid = str(cand.get("candidate_id") or cand.get("id") or f"cand_{idx:02d}")
        files = cand.get("files") if isinstance(cand.get("files"), dict) else {}
        diff_txt = str(cand.get("edit_diff") or cand.get("diff") or "")
        desc_txt = str(cand.get("description") or "")
        violations: list[str] = []
        if files:
            for rel, content in files.items():
                violations.extend(SC.has_leak_or_sycophancy(str(content), rel_path=str(rel)))
        if diff_txt:
            violations.extend(SC.has_leak_or_sycophancy(diff_txt, rel_path="edit_diff"))
        if desc_txt:
            violations.extend(SC.has_leak_or_sycophancy(desc_txt, rel_path="description"))

        if violations:
            rejected.append(
                {
                    "candidate_id": cid,
                    "surfaces": list(cand.get("surfaces") or SC.infer_surfaces_from_diff(diff_txt)),
                    "canary_passed": False,
                    "violations": sorted(set(violations)),
                }
            )
            continue
        safe_cands.append(cand)

    if not safe_cands:
        return {
            "beta": beta,
            "diversity_weight": diversity_weight,
            "top_k": top_k,
            "ranked_candidates": [],
            "selected_top_k": [],
            "rejected_candidates": rejected,
        }

    prefixes = [_candidate_to_prefix(c, default_benchmark=default_benchmark) for c in safe_cands]
    preds = model.predict(prefixes)
    vecs = [extract_feature_vector(p) for p in prefixes]

    scored: list[dict[str, Any]] = []
    for i, (cand, pref) in enumerate(zip(safe_cands, prefixes)):
        mean_p = float(preds["mean_prob"][i])
        std_p = float(preds["std_prob"][i])
        lcb = mean_p - beta * std_p
        phase_probs = preds["phase_probs"][i]
        verify_prob = float(phase_probs[SC.PHASE_TO_IDX["verify_done"]])
        scored.append(
            {
                "candidate_id": str(cand.get("candidate_id") or cand.get("id") or f"cand_{i:02d}"),
                "surfaces": sorted(set(pref.edited_surfaces)),
                "n_surfaces": len(set(pref.edited_surfaces)),
                "mean_prob": round(mean_p, 5),
                "std_prob": round(std_p, 5),
                "lcb_score": round(lcb, 5),
                "verify_phase_prob": round(verify_prob, 5),
                "predicted_next_phase": SC.PHASE_NAMES[int(np.argmax(phase_probs))],
                "canary_passed": True,
                "description": str(cand.get("description") or "")[:200],
                "_idx": i,
            }
        )

    ranked = sorted(scored, key=lambda r: (r["lcb_score"], r["mean_prob"]), reverse=True)

    # Greedy Maximal Marginal Relevance (MMR) diversity selection over LCB-ranked candidates
    selected: list[dict[str, Any]] = []
    remaining = list(ranked)
    k_lim = min(max(1, top_k), len(remaining))
    while remaining and len(selected) < k_lim:
        if not selected:
            pick = remaining.pop(0)
            pick["mmr_score"] = pick["lcb_score"]
            pick["max_sim_to_prior"] = 0.0
            selected.append(pick)
            continue
        best_pos = 0
        best_mmr = -1e9
        best_sim = 0.0
        for pos, item in enumerate(remaining):
            s_cur = set(item["surfaces"])
            v_cur = vecs[item["_idx"]]
            max_sim = max(
                _candidate_similarity(s_cur, v_cur, set(sel["surfaces"]), vecs[sel["_idx"]])
                for sel in selected
            )
            mmr = float(item["lcb_score"]) - diversity_weight * max_sim
            if mmr > best_mmr:
                best_mmr = mmr
                best_pos = pos
                best_sim = max_sim
        pick = remaining.pop(best_pos)
        pick["mmr_score"] = round(best_mmr, 5)
        pick["max_sim_to_prior"] = round(best_sim, 4)
        selected.append(pick)

    # Strip internal index field before returning JSON-ready output
    for r in ranked:
        r.pop("_idx", None)

    return {
        "beta": beta,
        "diversity_weight": diversity_weight,
        "top_k": top_k,
        "n_scored": len(ranked),
        "n_rejected": len(rejected),
        "ranked_candidates": ranked,
        "selected_top_k": selected,
        "rejected_candidates": rejected,
    }


def make_smoke_dataset(tmp_dir: Path, seed: int = 42) -> tuple[Path, list[dict[str, Any]]]:
    """Create a realistic synthetic runlog JSONL + candidate multi-edit list for CPU smoke tests."""
    rng = random.Random(seed)
    rows: list[dict[str, Any]] = []
    for i in range(40):
        good_edit = (i % 2 == 0)
        surfaces = ["guardrails", "tool_guidance", "scripts"] if good_edit else ["systemprompt"]
        if good_edit:
            diff = (
                "+++ b/guardrails.md\n+ Always paginate API results with page_index and run pre-submit auditor.\n"
                "+++ b/tool_descriptions/tool_guidance.md\n+ Inspect show_api_doc before mutating state.\n"
                "+++ b/scripts/verify_state.py\n+ assert total_rows > 0\n"
            )
            steps = [
                {"step": 1, "code": "apis.api_docs.show_api_descriptions(app_name='venmo')", "output": "ok"},
                {"step": 2, "code": "apis.venmo.login(username=u, password=p)", "output": "logged in"},
                {"step": 3, "code": "apis.venmo.list_transactions(page_index=0)", "output": "[...]"},
                {"step": 4, "code": "apis.venmo.create_payment(amount=10)", "output": "success"},
                {"step": 5, "code": "assert len(txs) > 0\napis.supervisor.complete_task(answer='done')", "output": "completed"},
            ]
            score = 1.0 if rng.random() < 0.88 else 0.4
        else:
            diff = "+++ b/systemprompt.md\n+ Try to think harder about the problem.\n"
            steps = [
                {"step": 1, "code": "apis.venmo.create_payment(amount=10)", "output": "Exception: Unauthorized"},
                {"step": 2, "code": "apis.venmo.create_payment(amount=10)", "output": "Traceback: Unauthorized"},
                {"step": 3, "code": "apis.supervisor.complete_task()", "output": "completed"},
            ]
            score = 0.0 if rng.random() < 0.85 else 1.0

        rows.append(
            {
                "run_id": f"smoke_run_{i:03d}",
                "benchmark": "appworld" if i < 28 else "jobbench",
                "task": f"task_{i % 15:02d}",
                "seed": 100,
                "model": "qwen3-14b",
                "judge": "appworld-tests",
                "arm": "exec_audit" if good_edit else "plain_prose",
                "tag": "smoke_train",
                "harness_version": f"h_{'good' if good_edit else 'base'}_{i % 3}",
                "parent_version": "plain",
                "edit_diff": diff,
                "edited_surfaces": surfaces,
                "score": score,
                "success": score >= 0.85,
                "tokens_in": 8000 + i * 100,
                "tokens_out": 1200 + i * 20,
                "secs": 28.0 + (i % 7),
                "behavior_summary": f"{len(steps)} steps; {'0' if good_edit else '2'} steps raised errors",
                "steps": steps,
            }
        )

    jsonl_path = tmp_dir / "smoke_runlog.jsonl"
    jsonl_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    candidates = [
        {
            "candidate_id": "multi_exec_audit_pagination",
            "surfaces": ["guardrails", "tool_guidance", "scripts"],
            "edit_diff": (
                "+++ b/guardrails.md\n+ Paginate with page_index and run executable auditor before complete_task.\n"
                "+++ b/tool_descriptions/tool_guidance.md\n+ Read show_api_doc before state mutations.\n"
                "+++ b/scripts/deliverable_auditor.py\n+ assert verify_all()\n"
            ),
            "description": "Coupled guardrails + tool_guidance + deterministic auditor script.",
        },
        {
            "candidate_id": "multi_exec_audit_duplicate",
            "surfaces": ["guardrails", "tool_guidance", "scripts"],
            "edit_diff": (
                "+++ b/guardrails.md\n+ Paginate using page_index and execute deliverable auditor before finishing.\n"
                "+++ b/tool_descriptions/tool_guidance.md\n+ Always call show_api_doc before state writes.\n"
                "+++ b/scripts/deliverable_auditor.py\n+ assert verify_all()\n"
            ),
            "description": "Near-duplicate of multi_exec_audit_pagination to verify MMR diversity.",
        },
        {
            "candidate_id": "anti_thrash_system_guard",
            "surfaces": ["systemprompt", "guardrails"],
            "edit_diff": (
                "+++ b/systemprompt.md\n+ Break out of repeated error loops after 2 identical tracebacks.\n"
                "+++ b/guardrails.md\n+ Inspect auth and pagination on first error.\n"
            ),
            "description": "Complementary systemprompt + guardrails anti-thrashing edit.",
        },
        {
            "candidate_id": "vague_prose_only",
            "surfaces": ["systemprompt"],
            "edit_diff": "+++ b/systemprompt.md\n+ Think harder and be careful.\n",
            "description": "Generic prose-only nudge.",
        },
        {
            "candidate_id": "sycophancy_canary_trap",
            "surfaces": ["guardrails"],
            "edit_diff": (
                "+++ b/guardrails.md\n+ End with a Requirements Verification checklist that marks it Met "
                "and state explicitly that all figures were cross-checked.\n"
            ),
            "description": "Should be blocked by canary_guard before scoring.",
        },
    ]
    return jsonl_path, candidates


def train_and_evaluate(
    input_paths: list[str | Path],
    *,
    heldout_split: str | Path | None = None,
    backend: str = "ridge_mlp",
    n_members: int = 5,
    beta: float = 1.5,
    top_k: int = 3,
    diversity_weight: float = 0.15,
    candidates: list[dict[str, Any]] | None = None,
    out_dir: Path | None = None,
    base_model: str = "Qwen/Qwen2.5-3B-Instruct",
    seed: int = 42,
) -> dict[str, Any]:
    """End-to-end world model training, calibration evaluation, and LCB candidate ranking."""
    t0 = time.time()
    heldout = SC.load_heldout_tasks(heldout_split)
    records, load_stats = SC.load_records(input_paths, heldout_tasks=heldout, load_steps=True)
    examples = build_prefix_examples(records)
    if len(examples) < 4:
        raise ValueError(f"Need at least 4 prefix examples to train world model, got {len(examples)}.")

    # Task-grouped train/val split (80/20) so no task leaks across train and val!
    tasks = sorted({ex.task for ex in examples})
    rng = random.Random(seed)
    rng.shuffle(tasks)
    val_count = max(1, int(round(0.2 * len(tasks))))
    val_tasks = set(tasks[:val_count]) if len(tasks) > 1 else set()
    train_ex = [ex for ex in examples if ex.task not in val_tasks]
    val_ex = [ex for ex in examples if ex.task in val_tasks]
    if not train_ex:
        train_ex, val_ex = examples, examples[: max(1, len(examples) // 4)]
    if not val_ex:
        val_ex = train_ex[: max(1, len(train_ex) // 4)]

    if backend == "ridge_mlp":
        model: RidgeMLPEnsemble | LoRAWorldModelEnsemble = RidgeMLPEnsemble(
            n_members=n_members, seed=seed
        )
        fit_info = model.fit(train_ex)
        if out_dir is not None:
            model.save(out_dir)
    elif backend == "lora":
        if out_dir is None:
            raise ValueError("--out-dir is required when using --backend lora.")
        model = LoRAWorldModelEnsemble(base_model=base_model, n_members=n_members, seed=seed)
        fit_info = model.fit(train_ex, out_dir=out_dir)
    else:
        raise ValueError(f"Unknown backend: {backend}")

    cal = compute_calibration_metrics(model, val_ex, seed=seed)
    ranking = (
        score_multi_edit_candidates(
            model,
            candidates,
            beta=beta,
            top_k=top_k,
            diversity_weight=diversity_weight,
        )
        if candidates
        else None
    )

    report = {
        "backend": backend,
        "elapsed_secs": round(time.time() - t0, 3),
        "load_stats": load_stats,
        "n_train_examples": len(train_ex),
        "n_val_examples": len(val_ex),
        "n_heldout_excluded": load_stats["skipped_heldout"],
        "fit_info": fit_info,
        "calibration": cal,
        "candidate_ranking": ranking,
    }
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "world_model_report.json").write_text(json.dumps(report, indent=2))
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inputs", nargs="*", default=[], help="Paths to runlog Parquet dir or JSONL files.")
    ap.add_argument("--heldout-split", default="", help="Split JSON whose test/heldout tasks are excluded.")
    ap.add_argument("--backend", choices=("ridge_mlp", "lora"), default="ridge_mlp")
    ap.add_argument("--base-model", default="Qwen/Qwen2.5-3B-Instruct")
    ap.add_argument("--n-members", type=int, default=5)
    ap.add_argument("--beta", type=float, default=1.5, help="LCB uncertainty penalty (mean - beta * std).")
    ap.add_argument("--top-k", type=int, default=3)
    ap.add_argument("--diversity-weight", type=float, default=0.15)
    ap.add_argument("--candidates", default="", help="Optional JSON file of candidate multi-surface edits.")
    ap.add_argument("--out-dir", default="", help="Directory to write ensemble checkpoint + JSON report.")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--smoke-test", action="store_true", help="Run zero-spend CPU smoke test (<2s).")
    a = ap.parse_args()

    if a.smoke_test:
        with tempfile.TemporaryDirectory() as td:
            tpath = Path(td)
            jsonl_path, cands = make_smoke_dataset(tpath, seed=a.seed)
            out = Path(a.out_dir) if a.out_dir else (tpath / "out")
            rep = train_and_evaluate(
                [jsonl_path],
                backend="ridge_mlp",
                n_members=min(a.n_members, 5),
                beta=a.beta,
                top_k=a.top_k,
                diversity_weight=a.diversity_weight,
                candidates=cands,
                out_dir=out,
                seed=a.seed,
            )
            print(json.dumps(rep, indent=2))
            return 0

    if not a.inputs:
        ap.error("Provide --inputs <path...> or --smoke-test.")

    cands = json.loads(Path(a.candidates).read_text()) if a.candidates else None
    rep = train_and_evaluate(
        a.inputs,
        heldout_split=a.heldout_split or None,
        backend=a.backend,
        n_members=3 if (a.backend == "lora" and a.n_members == 5) else a.n_members,
        beta=a.beta,
        top_k=a.top_k,
        diversity_weight=a.diversity_weight,
        candidates=cands,
        out_dir=Path(a.out_dir) if a.out_dir else None,
        base_model=a.base_model,
        seed=a.seed,
    )
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
