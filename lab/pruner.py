"""Online Conformal Best-of-N Trajectory Pruner for OpenCode JobBench JSONL streams.

Reads strictly structural telemetry from OpenCode trajectory files (turn count, tool names,
error flags, cumulative tokens — ZERO rubric/prompt/answer text) to rank concurrent rollouts
at checkpoint turn t and prune clearly dominated rollouts under a finite-sample conformal margin.

    python lab/pruner.py --replay --checkpoint 40 --alpha 0.25
"""
from __future__ import annotations

import argparse
import json
import math
import os
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

LAB = Path(__file__).resolve().parent
RES = Path(os.environ.get("LAB_RESULTS", LAB / "results_openrouter"))
H2 = Path(os.environ.get("HARNESS2_ROOT", LAB.parents[1] / "external" / "harness2"))


@dataclass(frozen=True)
class PrefixTelemetry:
    turns: int
    tokens_in: int
    tokens_out: int
    file_tools: int
    bash_tools: int
    error_turns: int
    done: bool

    def to_features(self) -> list[float]:
        t = max(1, self.turns)
        return [
            1.0,
            math.log1p(self.turns),
            math.log1p(self.tokens_in / 1e6),
            math.log1p(self.tokens_out / 1e4),
            self.file_tools / t,
            self.bash_tools / t,
            self.error_turns / t,
        ]


def parse_opencode_prefix(jsonl_path: Path, max_turn: int) -> PrefixTelemetry:
    """Incrementally parse structural features up to `max_turn` without storing text content."""
    turns = 0
    tok_in = 0
    tok_out = 0
    file_tools = 0
    bash_tools = 0
    error_turns = 0
    done = False
    if not jsonl_path.is_file():
        return PrefixTelemetry(0, 0, 0, 0, 0, 0, False)

    for ln in jsonl_path.read_text(errors="replace").splitlines():
        if not ln.strip():
            continue
        try:
            e = json.loads(ln)
        except json.JSONDecodeError:
            continue
        part = e.get("part") if isinstance(e.get("part"), dict) else {}
        ptype = part.get("type") or e.get("type")
        if ptype == "tool":
            tool = str(part.get("tool") or "").lower()
            if tool in {"read", "edit", "write", "grep", "glob"}:
                file_tools += 1
            elif tool == "bash":
                bash_tools += 1
            st = part.get("state") or {}
            if isinstance(st, dict) and (st.get("status") == "error" or "Traceback" in str(st.get("output", ""))[:200]):
                error_turns += 1
        elif ptype in {"step-finish", "step_finish"}:
            turns += 1
            tk = part.get("tokens") or {}
            tok_in += int(tk.get("input") or 0) + int((tk.get("cache") or {}).get("read") or 0)
            tok_out += int(tk.get("output") or 0)
            if turns >= max_turn:
                break
        elif ptype == "result":
            done = True

    if turns < max_turn and turns > 0:
        done = True
    return PrefixTelemetry(turns, tok_in, tok_out, file_tools, bash_tools, error_turns, done)


def _solve_ridge(xs: list[list[float]], ys: list[float], lam: float = 3.0) -> list[float]:
    """Pure-Python small-matrix Ridge solver (zero external deps)."""
    d = len(xs[0])
    a = [[lam if i == j else 0.0 for j in range(d)] for i in range(d)]
    a[0][0] = 1e-6  # unpenalized intercept
    b = [0.0] * d
    for x, y in zip(xs, ys):
        for i in range(d):
            b[i] += x[i] * y
            for j in range(d):
                a[i][j] += x[i] * x[j]
    # Gauss-Jordan elimination
    aug = [a[i] + [b[i]] for i in range(d)]
    for col in range(d):
        piv = max(range(col, d), key=lambda r: abs(aug[r][col]))
        aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col] or 1e-9
        aug[col] = [v / div for v in aug[col]]
        for r in range(d):
            if r != col:
                f = aug[r][col]
                aug[r] = [aug[r][c] - f * aug[col][c] for c in range(d + 1)]
    return [aug[i][d] for i in range(d)]


class ConformalBestOfNPruner:
    """Conformal-calibrated Best-of-N trajectory pruner (never kills all or finished rollouts)."""

    def __init__(self, checkpoint_turn: int = 40, alpha: float = 0.25) -> None:
        self.checkpoint_turn = checkpoint_turn
        self.alpha = alpha
        self.weights: list[float] = [0.6, -0.05, -0.10, -0.04, 0.25, -0.05, -0.20]
        self.conformal_margin: float = 0.05

    def fit(self, features: list[list[float]], scores: list[float]) -> None:
        if len(features) < 4:
            return
        self.weights = _solve_ridge(features, scores, lam=2.0)
        preds = [self.predict(x) for x in features]
        # Calibrate pairwise gap threshold directly against empirical misranking gaps
        misrank_gaps: list[float] = []
        n = len(preds)
        for i in range(n):
            for j in range(i + 1, n):
                p_diff = preds[i] - preds[j]
                y_diff = scores[i] - scores[j]
                if p_diff * y_diff < 0:
                    misrank_gaps.append(abs(p_diff))
                else:
                    misrank_gaps.append(0.0)
        misrank_gaps.sort()
        q_idx = min(len(misrank_gaps) - 1, max(0, int(math.ceil((1.0 - self.alpha) * len(misrank_gaps))) - 1))
        self.conformal_margin = round(max(0.015, misrank_gaps[q_idx]), 4)

    def predict(self, feat: list[float]) -> float:
        return sum(w * x for w, x in zip(self.weights, feat))

    def decide_prune(self, candidates: dict[str, PrefixTelemetry]) -> dict[str, object]:
        """Return candidate IDs to KEEP vs PRUNE (never prunes all candidates or already-done rollouts)."""
        if len(candidates) < 2:
            return {"keep": list(candidates), "prune": [], "scores": {}}
        scored = {cid: round(self.predict(tel.to_features()), 4) for cid, tel in candidates.items()}
        best_cid = max(scored, key=lambda k: scored[k])
        best_score = scored[best_cid]
        keep = [best_cid]
        prune = []
        for cid, tel in candidates.items():
            if cid == best_cid:
                continue
            gap = best_score - scored[cid]
            if (not tel.done) and tel.turns >= self.checkpoint_turn and gap >= self.conformal_margin:
                prune.append(cid)
            else:
                keep.append(cid)
        return {
            "keep": keep,
            "prune": prune,
            "best": best_cid,
            "margin": self.conformal_margin,
            "scores": scored,
        }


def replay_real_logs(res_dir: Path, checkpoint_turn: int = 40, alpha: float = 0.25) -> dict[str, object]:
    """Leave-one-task-out counterfactual replay on completed paired rollouts in `$LAB_RESULTS/rollouts.jsonl`."""
    ro_path = res_dir / "rollouts.jsonl"
    if not ro_path.is_file():
        return {"error": f"missing {ro_path}"}
    rows = [json.loads(ln) for ln in ro_path.read_text().splitlines() if ln.strip()]
    by_task: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("score") is not None and r.get("run_dir"):
            by_task[str(r["task"])].append(r)

    # Locate matching trajectory JSONL per rollout
    dataset = []
    for task, rs in sorted(by_task.items()):
        for r in rs:
            run_dir = Path(r["run_dir"])
            label = run_dir.name
            traj_dir = run_dir.parents[1] / "model_traj" / label
            trajs = sorted(traj_dir.glob("*.jsonl")) if traj_dir.is_dir() else []
            tel = parse_opencode_prefix(trajs[-1], checkpoint_turn) if trajs else PrefixTelemetry(int(r.get("turns") or 0), int(r.get("tok_in") or 0), int(r.get("tok_out") or 0), 0, 0, 0, True)
            dataset.append({"task": task, "score": float(r["score"]), "tok_in": int(r.get("tok_in") or 1), "tel": tel})

    paired_tasks = [t for t, rs in sorted(by_task.items()) if len(rs) >= 2]
    pruned_count = 0
    saved_tok = 0
    total_tok = 0
    chosen_scores = []
    random_scores = []
    oracle_scores = []

    for task in paired_tasks:
        train_x = [d["tel"].to_features() for d in dataset if d["task"] != task]
        train_y = [d["score"] for d in dataset if d["task"] != task]
        pruner = ConformalBestOfNPruner(checkpoint_turn=checkpoint_turn, alpha=alpha)
        pruner.fit(train_x, train_y)

        pair = [d for d in dataset if d["task"] == task][:2]
        cands = {f"r{i}": p["tel"] for i, p in enumerate(pair)}
        dec = pruner.decide_prune(cands)
        pair_tok = sum(p["tok_in"] for p in pair)
        total_tok += pair_tok
        random_scores.append(sum(p["score"] for p in pair) / 2.0)
        oracle_scores.append(max(p["score"] for p in pair))
        if dec["prune"]:
            pruned_count += 1
            kept_idx = 0 if dec["best"] == "r0" else 1
            pruned_idx = 1 - kept_idx
            saved_tok += max(0, pair[pruned_idx]["tok_in"] - pair[pruned_idx]["tel"].tokens_in)
            chosen_scores.append(pair[kept_idx]["score"])
        else:
            chosen_scores.append(max(p["score"] for p in pair))

    return {
        "n_paired_tasks": len(paired_tasks),
        "checkpoint_turn": checkpoint_turn,
        "alpha": alpha,
        "pruned_pairs": pruned_count,
        "token_savings_pct": round(100.0 * saved_tok / max(1, total_tok), 2),
        "mean_pruned_score": round(sum(chosen_scores) / max(1, len(chosen_scores)), 4),
        "mean_random_score": round(sum(random_scores) / max(1, len(random_scores)), 4),
        "mean_oracle_score": round(sum(oracle_scores) / max(1, len(oracle_scores)), 4),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Conformal Best-of-N trajectory pruner for OpenCode rollouts.")
    ap.add_argument("--replay", action="store_true", help="Run LOTO counterfactual replay on $LAB_RESULTS/rollouts.jsonl")
    ap.add_argument("--results-dir", default=str(RES))
    ap.add_argument("--checkpoint", type=int, default=40)
    ap.add_argument("--alpha", type=float, default=0.25)
    a = ap.parse_args()
    if a.replay:
        print(json.dumps(replay_real_logs(Path(a.results_dir), a.checkpoint, a.alpha), indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
