#!/usr/bin/env python3
"""Standalone Live OpenCode Thrashing Circuit-Breaker for JobBench (`lab/thrashing_breaker.py`).

Grounded in real JobBench empirical discoveries:
- Rollout USD spend correlates negatively with score (r = -0.525)
- Rollout turn count correlates strongly with criterion flip rate (r = +0.922)

Monitors incremental OpenCode JSONL streams using ONLY structural telemetry and
deterministic hashed sliding-window embeddings (zero rubric/prompt/output text stored).
Detects:
  1. `bash_loop_stagnation`: >= 5 consecutive bash turns with zero file-tool progress + errors
  2. `latent_trajectory_stall`: sliding-window [t-6:t-3] vs [t-3:t] cosine >= 0.94 after turn 18
  3. `token_burn_divergence`: cumulative input tokens >= 4.0M with file-tool ratio < 0.15

Emits structured directives: `PIVOT_DECOMPOSE`, `RUN_DELIVERABLE_AUDITOR`, `STOP_AND_SUMMARIZE`.

    python3 lab/thrashing_breaker.py --replay [--results-dir $LAB_RESULTS]
    python3 lab/thrashing_breaker.py --traj /path/to/attempt1.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
from collections import Counter, deque
from dataclasses import asdict, dataclass
from pathlib import Path

LAB = Path(__file__).resolve().parent
RES = Path(os.environ.get("LAB_RESULTS", LAB / "results_openrouter"))
FILE_TOOLS = frozenset({"read", "edit", "write", "grep", "glob"})
_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_ERR_RE = re.compile(r"(Traceback|Error:|Exception:|ModuleNotFoundError|SyntaxError|KeyError|ValueError)", re.I)


@dataclass(frozen=True)
class TurnTelemetry:
    turn_idx: int
    tool_names: tuple[str, ...]
    has_file_tool: bool
    has_bash_tool: bool
    has_error: bool
    error_sig: str
    cum_tok_in: int
    cum_tok_out: int


@dataclass(frozen=True)
class BreakerDecision:
    triggered: bool
    directive: str  # "CONTINUE" | "PIVOT_DECOMPOSE" | "RUN_DELIVERABLE_AUDITOR" | "STOP_AND_SUMMARIZE"
    turn_idx: int
    signatures: list[str]
    window_cosine: float
    file_tool_ratio: float
    cum_tok_in: int


def _embed_turn(t: TurnTelemetry, dim: int = 64) -> list[float]:
    vec = [0.0] * dim
    feats = [f"tool:{name}" for name in t.tool_names] + [
        f"file:{int(t.has_file_tool)}",
        f"bash:{int(t.has_bash_tool)}",
        f"err:{int(t.has_error)}",
        f"esig:{t.error_sig}",
    ]
    for f in feats:
        h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
        vec[h % dim] += 1.0 if ((h >> 63) & 1) == 0 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def _mean_vec(vecs: list[list[float]]) -> list[float]:
    if not vecs:
        return []
    d = len(vecs[0])
    return [sum(v[i] for v in vecs) / len(vecs) for i in range(d)]


def parse_turns(jsonl_path: Path) -> list[TurnTelemetry]:
    turns: list[TurnTelemetry] = []
    if not jsonl_path.is_file():
        return turns
    cur_tools: list[str] = []
    cur_err = False
    cur_err_sig = "none"
    cum_in = 0
    cum_out = 0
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
            tname = str(part.get("tool") or "unknown").lower()
            cur_tools.append(tname)
            st = part.get("state") or {}
            if isinstance(st, dict):
                out_head = str(st.get("output") or "")[:300]
                m = _ERR_RE.search(out_head)
                if st.get("status") == "error" or m:
                    cur_err = True
                    sig_src = (m.group(1).lower() if m else "err") + ":" + tname
                    cur_err_sig = hashlib.sha256(sig_src.encode()).hexdigest()[:8]
        elif ptype in {"step-finish", "step_finish"}:
            tk = part.get("tokens") or {}
            cum_in += int(tk.get("input") or 0) + int((tk.get("cache") or {}).get("read") or 0)
            cum_out += int(tk.get("output") or 0)
            tset = set(cur_tools)
            turns.append(
                TurnTelemetry(
                    turn_idx=len(turns) + 1,
                    tool_names=tuple(cur_tools or ["none"]),
                    has_file_tool=bool(tset & FILE_TOOLS),
                    has_bash_tool="bash" in tset,
                    has_error=cur_err,
                    error_sig=cur_err_sig,
                    cum_tok_in=cum_in,
                    cum_tok_out=cum_out,
                )
            )
            cur_tools = []
            cur_err = False
            cur_err_sig = "none"
    return turns


class ThrashingCircuitBreaker:
    """Stateful incremental thrashing monitor emitting actionable pivot/stop directives."""

    def __init__(
        self,
        *,
        bash_streak_limit: int = 5,
        stall_min_turn: int = 18,
        stall_cosine_thresh: float = 0.94,
        stall_patience: int = 2,
        token_burn_thresh: int = 4_000_000,
        min_file_ratio: float = 0.15,
    ) -> None:
        self.bash_streak_limit = bash_streak_limit
        self.stall_min_turn = stall_min_turn
        self.stall_cosine_thresh = stall_cosine_thresh
        self.stall_patience = stall_patience
        self.token_burn_thresh = token_burn_thresh
        self.min_file_ratio = min_file_ratio
        self._embs: deque[list[float]] = deque(maxlen=6)
        self._bash_streak = 0
        self._err_sigs: list[str] = []
        self._stall_hits = 0
        self._file_turns = 0
        self._total_turns = 0

    def observe(self, turn: TurnTelemetry) -> BreakerDecision:
        self._total_turns += 1
        if turn.has_file_tool:
            self._file_turns += 1
            self._bash_streak = 0
        elif turn.has_bash_tool:
            self._bash_streak += 1
        if turn.has_error:
            self._err_sigs.append(turn.error_sig)
        self._embs.append(_embed_turn(turn))

        sigs: list[str] = []
        # 1. Bash-loop stagnation
        if self._bash_streak >= self.bash_streak_limit and (
            turn.has_error or (len(self._err_sigs) >= 2 and Counter(self._err_sigs[-5:]).most_common(1)[0][1] >= 2)
        ):
            sigs.append("bash_loop_stagnation")

        # 2. Latent trajectory stall
        w_cos = 0.0
        if len(self._embs) == 6 and turn.turn_idx >= self.stall_min_turn:
            prev_w = _mean_vec(list(self._embs)[:3])
            curr_w = _mean_vec(list(self._embs)[3:])
            w_cos = round(_cosine(prev_w, curr_w), 4)
            if w_cos >= self.stall_cosine_thresh:
                self._stall_hits += 1
            else:
                self._stall_hits = 0
            if self._stall_hits >= self.stall_patience:
                sigs.append("latent_trajectory_stall")

        # 3. Token-burn divergence
        file_ratio = self._file_turns / max(1, self._total_turns)
        if turn.cum_tok_in >= self.token_burn_thresh and file_ratio < self.min_file_ratio:
            sigs.append("token_burn_divergence")

        if not sigs:
            directive = "CONTINUE"
        elif turn.turn_idx >= 36 and (len(sigs) >= 2 or "token_burn_divergence" in sigs):
            directive = "STOP_AND_SUMMARIZE"
        elif "bash_loop_stagnation" in sigs:
            directive = "PIVOT_DECOMPOSE"
        else:
            directive = "RUN_DELIVERABLE_AUDITOR"

        return BreakerDecision(
            triggered=bool(sigs),
            directive=directive,
            turn_idx=turn.turn_idx,
            signatures=sigs,
            window_cosine=w_cos,
            file_tool_ratio=round(file_ratio, 4),
            cum_tok_in=turn.cum_tok_in,
        )


def analyze_trajectory(jsonl_path: Path) -> dict[str, object]:
    turns = parse_turns(jsonl_path)
    breaker = ThrashingCircuitBreaker()
    first_trigger: BreakerDecision | None = None
    first_hard_stop: BreakerDecision | None = None
    for t in turns:
        dec = breaker.observe(t)
        if dec.triggered and first_trigger is None:
            first_trigger = dec
        if dec.directive == "STOP_AND_SUMMARIZE" and first_hard_stop is None:
            first_hard_stop = dec
    return {
        "file": jsonl_path.name,
        "total_turns": len(turns),
        "total_tok_in": turns[-1].cum_tok_in if turns else 0,
        "first_trigger": asdict(first_trigger) if first_trigger else None,
        "first_hard_stop": asdict(first_hard_stop) if first_hard_stop else None,
    }


def replay_results(res_dir: Path) -> dict[str, object]:
    ro_path = res_dir / "rollouts.jsonl"
    if not ro_path.is_file():
        return {"error": f"missing {ro_path}"}
    rows = [json.loads(ln) for ln in ro_path.read_text().splitlines() if ln.strip()]
    summary = {"n_scored": 0, "fail_lt50_total": 0, "fail_lt50_triggered": 0, "fast_pass_total": 0, "fast_pass_hard_stops": 0, "turns_saved_first_trigger": 0, "total_turns": 0}
    for r in rows:
        if r.get("score") is None or not r.get("run_dir"):
            continue
        score = float(r["score"])
        run_dir = Path(r["run_dir"])
        traj_dir = run_dir.parents[1] / "model_traj" / run_dir.name
        trajs = sorted(traj_dir.glob("*.jsonl")) if traj_dir.is_dir() else []
        if not trajs:
            continue
        info = analyze_trajectory(trajs[-1])
        tot_t = int(info["total_turns"])
        summary["n_scored"] += 1
        summary["total_turns"] += tot_t
        ft = info["first_trigger"]
        hs = info["first_hard_stop"]
        if ft:
            summary["turns_saved_first_trigger"] += max(0, tot_t - int(ft["turn_idx"]))
        if score < 0.50:
            summary["fail_lt50_total"] += 1
            if ft:
                summary["fail_lt50_triggered"] += 1
        if score >= 0.70 and tot_t <= 35:
            summary["fast_pass_total"] += 1
            if hs:
                summary["fast_pass_hard_stops"] += 1
    summary["pct_turns_saved"] = round(100.0 * summary["turns_saved_first_trigger"] / max(1, summary["total_turns"]), 1)
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Live OpenCode thrashing circuit-breaker.")
    ap.add_argument("--traj", default="", help="Single OpenCode JSONL trajectory path")
    ap.add_argument("--replay", action="store_true", help="Replay over $LAB_RESULTS/rollouts.jsonl")
    ap.add_argument("--results-dir", default=str(RES))
    a = ap.parse_args()
    if a.traj:
        print(json.dumps(analyze_trajectory(Path(a.traj)), indent=2))
        return 0
    if a.replay:
        print(json.dumps(replay_results(Path(a.results_dir)), indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
