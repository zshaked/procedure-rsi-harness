#!/usr/bin/env python3
"""Offline Coding Ledger v0.1 Producer and Process-Isolated Stub Audit Scorer.

Implements the frozen Coding Ledger v0.1 contract (`~/lab-coord/analysis/LEDGER_V01.md`)
strictly for offline synthetic integration and verification:
  - Producer captures raw server telemetry (`raw_finish_reason`, server integer usage,
    positive latency, `cache_hit=False`, `dispatch_seq`, `reasoning_tokens`) BEFORE any
    legacy defaults, failing closed on missing/defaulted stop reasons or non-server usage
    while preserving failed-work costs in `rejected_runs.jsonl`.
  - Raw code bytes are written strictly to a restricted local artifact directory keyed by
    `attempt_id` (`artifacts/<attempt_id>.py`) — zero code, task text, or audit labels
    enter `candidates.jsonl`.
  - Enforces exact candidate-ID resolution (`select_candidate_by_id`) to prevent sparse
    filtered-ID positional remapping.
  - Isolated audit scorer (`audit_closed_ledger` / `--audit` CLI) reads ONLY frozen
    `manifest.json`, `candidates.jsonl`, and `artifacts/`, runs `paired_reference(close(...))`
    before reading any labels, verifies `sha256(bytes) == code_sha256` for EVERY complete
    physical attempt (including discarded candidates), and returns aggregate diagnostics only.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

DEFAULT_VALIDATOR_DIR = Path.home() / "lab-coord" / "analysis"
TWO_DRAW_CONTEXT_LIMIT = 4096
TWO_DRAW_MAX_TOKENS = 1536
TWO_DRAW_TEMPERATURE = 0.5
TWO_DRAW_BUDGET_TOKENS = 10240
TWO_DRAW_ALLOWED_STOPS: tuple[str, ...] = ("failure", "public_pass", "call_ceiling", "token_ceiling")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class RawCompletion:
    """Raw server response captured upstream of any legacy defaults."""

    model_returned: str | None
    raw_text: str
    extracted_code: str
    raw_finish_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    usage_source: str
    wall_time_s: float
    cache_hit: bool | None = False
    reasoning_tokens: int | None = None


class RawTransport(Protocol):
    """Minimal raw completion transport for offline fixtures or future live adapters."""

    def request(
        self,
        *,
        task_id: str,
        prompt: str,
        model: str,
        temperature: float,
        seed: int,
        max_tokens: int,
    ) -> RawCompletion: ...


class CountingTransport:
    """Independent server-side request counter wrapping a RawTransport.

    `server_request_count` is recorded from actual transport dispatches, never
    computed from `len(physical)` inside the ledger.
    """

    def __init__(self, inner: RawTransport) -> None:
        self._inner = inner
        self.server_request_count: int = 0
        self.dispatch_receipts: list[dict[str, Any]] = []

    def request(
        self,
        *,
        task_id: str,
        prompt: str,
        model: str,
        temperature: float,
        seed: int,
        max_tokens: int,
    ) -> RawCompletion:
        self.server_request_count += 1
        receipt = {
            "server_seq": self.server_request_count - 1,
            "task_id": task_id,
            "prompt_sha256": sha256_text(prompt),
            "model": model,
            "temperature": temperature,
            "seed": seed,
            "max_tokens": max_tokens,
        }
        self.dispatch_receipts.append(receipt)
        return self._inner.request(
            task_id=task_id,
            prompt=prompt,
            model=model,
            temperature=temperature,
            seed=seed,
            max_tokens=max_tokens,
        )


@dataclass(frozen=True)
class SyntheticTaskSpec:
    """Opaque development task specification (zero hidden tests visible to producer)."""

    task_id: str
    template_id: str
    family: str
    base_prompt: str


PublicEvaluator = Callable[[SyntheticTaskSpec, str], tuple[str, str]]
"""Returns `(public_flags, invariant_flags)` where `public_flags` in
{'valid_pass', 'valid_miss', 'invalid'} and `invariant_flags` in {'pass', 'fail', 'unchecked'}."""

RepairPromptBuilder = Callable[[SyntheticTaskSpec, str], str]
"""Builds the repair prompt from the task spec and first candidate code (must append context)."""


def _classify_raw_completion(
    raw: RawCompletion,
    *,
    expected_model: str,
    max_tokens: int,
    context_limit: int | None = None,
) -> tuple[str, str, str | None]:
    """Validate raw response strictly before defaults; returns `(status, finish_reason, code_sha256)`."""
    if raw.model_returned != expected_model:
        raise ValueError(f"Model mismatch: expected {expected_model!r}, got {raw.model_returned!r}")
    if raw.cache_hit is not False:
        raise ValueError(f"Cache must be explicitly disabled (cache_hit=False), got {raw.cache_hit!r}")
    if raw.usage_source != "server":
        raise ValueError(f"Usage source must be 'server', got {raw.usage_source!r}")
    if type(raw.prompt_tokens) is not int or raw.prompt_tokens <= 0:
        raise ValueError(f"Invalid server prompt_tokens: {raw.prompt_tokens!r}")
    if type(raw.completion_tokens) is not int or raw.completion_tokens < 0 or raw.completion_tokens > max_tokens:
        raise ValueError(f"Invalid server completion_tokens: {raw.completion_tokens!r} (max={max_tokens})")
    if context_limit is not None and raw.prompt_tokens + max_tokens > context_limit:
        raise ValueError(
            f"Context overflow: prompt_tokens ({raw.prompt_tokens}) + max_tokens ({max_tokens}) > {context_limit}"
        )
    if not (isinstance(raw.wall_time_s, (int, float)) and math.isfinite(raw.wall_time_s) and raw.wall_time_s > 0):
        raise ValueError(f"wall_time_s must be finite and > 0, got {raw.wall_time_s!r}")
    if raw.reasoning_tokens is not None:
        if type(raw.reasoning_tokens) is not int or not (0 <= raw.reasoning_tokens <= raw.completion_tokens):
            raise ValueError(f"Invalid reasoning_tokens: {raw.reasoning_tokens!r}")
    if raw.raw_finish_reason not in ("stop", "length"):
        raise ValueError(f"Missing or unsupported raw_finish_reason: {raw.raw_finish_reason!r}")

    if raw.raw_finish_reason == "length":
        return "truncated", "length", None
    if not raw.extracted_code.strip():
        return "empty", "stop", None
    if raw.completion_tokens <= 0:
        raise ValueError("Complete candidate must have completion_tokens > 0")
    return "complete", "stop", sha256_text(raw.extracted_code)


@dataclass
class PhysicalAttempt:
    attempt_id: str
    dispatch_seq: int
    task_id: str
    template_id: str
    family: str
    shared_prefix_id: str
    model_returned: str
    model_revision: str
    temperature: float
    seed_sent: int
    prompt_sha256: str
    code_sha256: str | None
    cache_hit: bool
    status: str
    raw_finish_reason: str
    finish_reason: str
    prompt_tokens: int
    completion_tokens: int
    usage_source: str
    reasoning_tokens: int | None
    max_tokens: int
    wall_time_s: float
    public_flags: str
    invariant_flags: str
    extracted_code: str


class CodingLedgerProducer:
    """Produces Coding Ledger v0.1 JSONL rows, frozen manifest, and restricted artifacts."""

    def __init__(
        self,
        *,
        out_dir: Path,
        run_id: str,
        model: str,
        revision: str,
        transport: CountingTransport,
        public_eval: PublicEvaluator,
        repair_prompt_builder: RepairPromptBuilder | None = None,
    ) -> None:
        self.out_dir = Path(out_dir)
        self.artifacts_dir = self.out_dir / "artifacts"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.model = model
        self.revision = revision
        self.transport = transport
        self.public_eval = public_eval
        self.repair_prompt_builder = repair_prompt_builder or (
            lambda spec, code: f"{spec.base_prompt}\n\n# Failed attempt:\n{code}\n# Fix public discrepancy."
        )
        self._dispatch_seq = 0
        self._seed_cursors: dict[str, int] = {}
        self.rejected_runs_path = self.out_dir / "rejected_runs.jsonl"

    def _log_rejected_attempt(self, payload: dict[str, Any]) -> None:
        with self.rejected_runs_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, sort_keys=True) + "\n")

    def _dispatch(
        self,
        spec: SyntheticTaskSpec,
        *,
        prompt: str,
        temperature: float,
        seed_schedule: dict[str, list[int]],
        max_tokens: int,
        shared_prefix_id: str | None,
        context_limit: int | None = None,
    ) -> PhysicalAttempt:
        idx = self._seed_cursors.get(spec.task_id, 0)
        seeds = seed_schedule[spec.task_id]
        if idx >= len(seeds):
            raise ValueError(f"Seed schedule exhausted for task {spec.task_id}")
        seed = seeds[idx]
        self._seed_cursors[spec.task_id] = idx + 1

        seq = self._dispatch_seq
        self._dispatch_seq += 1
        attempt_id = f"{self.run_id}_d{seq:04d}_{spec.task_id}"
        prefix_id = attempt_id if shared_prefix_id is None else shared_prefix_id

        raw = self.transport.request(
            task_id=spec.task_id,
            prompt=prompt,
            model=self.model,
            temperature=temperature,
            seed=seed,
            max_tokens=max_tokens,
        )
        try:
            status, finish_reason, code_digest = _classify_raw_completion(
                raw,
                expected_model=self.model,
                max_tokens=max_tokens,
                context_limit=context_limit,
            )
        except ValueError as exc:
            self._log_rejected_attempt(
                {
                    "run_id": self.run_id,
                    "task_id": spec.task_id,
                    "attempt_id": attempt_id,
                    "dispatch_seq": seq,
                    "seed_sent": seed,
                    "model_returned": raw.model_returned,
                    "raw_finish_reason": raw.raw_finish_reason,
                    "prompt_tokens": raw.prompt_tokens,
                    "completion_tokens": raw.completion_tokens,
                    "usage_source": raw.usage_source,
                    "wall_time_s": raw.wall_time_s,
                    "error": str(exc),
                }
            )
            raise

        if status == "complete":
            pub_flags, inv_flags = self.public_eval(spec, raw.extracted_code)
            if pub_flags not in ("valid_pass", "valid_miss", "invalid"):
                raise ValueError(f"Invalid public_flags from evaluator: {pub_flags!r}")
            if inv_flags not in ("pass", "fail", "unchecked"):
                raise ValueError(f"Invalid invariant_flags from evaluator: {inv_flags!r}")
            (self.artifacts_dir / f"{attempt_id}.py").write_text(raw.extracted_code, encoding="utf-8")
        else:
            pub_flags, inv_flags = "unscored", "unchecked"

        assert raw.prompt_tokens is not None and raw.completion_tokens is not None
        assert raw.raw_finish_reason is not None and raw.model_returned is not None
        return PhysicalAttempt(
            attempt_id=attempt_id,
            dispatch_seq=seq,
            task_id=spec.task_id,
            template_id=spec.template_id,
            family=spec.family,
            shared_prefix_id=prefix_id,
            model_returned=raw.model_returned,
            model_revision=self.revision,
            temperature=temperature,
            seed_sent=seed,
            prompt_sha256=sha256_text(prompt),
            code_sha256=code_digest,
            cache_hit=False,
            status=status,
            raw_finish_reason=raw.raw_finish_reason,
            finish_reason=finish_reason,
            prompt_tokens=raw.prompt_tokens,
            completion_tokens=raw.completion_tokens,
            usage_source="server",
            reasoning_tokens=raw.reasoning_tokens,
            max_tokens=max_tokens,
            wall_time_s=float(raw.wall_time_s),
            public_flags=pub_flags,
            invariant_flags=inv_flags,
            extracted_code=raw.extracted_code if status == "complete" else "",
        )

    def _to_row(
        self,
        att: PhysicalAttempt,
        *,
        arm: str,
        call_idx: int,
        cum_tokens: int,
        selected_by_policy: bool,
        stopped_reason: str | None,
        next_prompt_tokens: int | None = None,
    ) -> dict[str, Any]:
        return {
            "benchmark": "coding",
            "version": "0.1",
            "split": "development",
            "run_id": self.run_id,
            "task_id": att.task_id,
            "template_id": att.template_id,
            "family": att.family,
            "arm": arm,
            "call_idx": call_idx,
            "attempt_id": att.attempt_id,
            "shared_prefix_id": att.shared_prefix_id,
            "dispatch_seq": att.dispatch_seq,
            "model_returned": att.model_returned,
            "model_revision": att.model_revision,
            "temperature": att.temperature,
            "seed_sent": att.seed_sent,
            "prompt_sha256": att.prompt_sha256,
            "code_sha256": att.code_sha256,
            "cache_hit": att.cache_hit,
            "status": att.status,
            "raw_finish_reason": att.raw_finish_reason,
            "finish_reason": att.finish_reason,
            "prompt_tokens": att.prompt_tokens,
            "completion_tokens": att.completion_tokens,
            "usage_source": att.usage_source,
            "reasoning_tokens": att.reasoning_tokens,
            "max_tokens": att.max_tokens,
            "cum_tokens": cum_tokens,
            "next_prompt_tokens": next_prompt_tokens,
            "wall_time_s": att.wall_time_s,
            "public_flags": att.public_flags,
            "invariant_flags": att.invariant_flags,
            "selected_by_policy": selected_by_policy,
            "stopped_reason": stopped_reason,
        }

    def run_two_draw_diagnostic(
        self,
        *,
        specs: list[SyntheticTaskSpec],
        seed_schedule: dict[str, list[int]],
        branch_order: dict[str, list[str]],
    ) -> tuple[Path, Path]:
        """Run the frozen Two-Draw Diagnostic (`fresh` vs `repair`) and freeze files on disk.

        Writes `candidates.jsonl` and `manifest.json` (with independent `server_request_count`).
        Returns `(ledger_path, manifest_path)` strictly BEFORE any audit scoring.
        """
        rows: list[dict[str, Any]] = []
        arms = {
            "fresh": [2, TWO_DRAW_BUDGET_TOKENS, TWO_DRAW_TEMPERATURE],
            "repair": [2, TWO_DRAW_BUDGET_TOKENS, TWO_DRAW_TEMPERATURE],
        }
        allowed_stops = {
            "fresh": list(TWO_DRAW_ALLOWED_STOPS),
            "repair": list(TWO_DRAW_ALLOWED_STOPS),
        }

        for spec in specs:
            order = branch_order[spec.task_id]
            if sorted(order) != ["fresh", "repair"]:
                raise ValueError(f"Invalid branch_order for {spec.task_id}: {order!r}")

            c0 = self._dispatch(
                spec,
                prompt=spec.base_prompt,
                temperature=TWO_DRAW_TEMPERATURE,
                seed_schedule=seed_schedule,
                max_tokens=TWO_DRAW_MAX_TOKENS,
                shared_prefix_id=None,
                context_limit=TWO_DRAW_CONTEXT_LIMIT,
            )
            c0_tok = c0.prompt_tokens + c0.completion_tokens

            # Case 1: Empty or truncated first response -> both stop with `failure`
            if c0.status != "complete":
                for arm in ("fresh", "repair"):
                    rows.append(
                        self._to_row(
                            c0,
                            arm=arm,
                            call_idx=0,
                            cum_tokens=c0_tok,
                            selected_by_policy=False,
                            stopped_reason="failure",
                        )
                    )
                continue

            # Case 2: Valid public pass -> both select c0 and stop with `public_pass`
            if c0.public_flags == "valid_pass":
                for arm in ("fresh", "repair"):
                    rows.append(
                        self._to_row(
                            c0,
                            arm=arm,
                            call_idx=0,
                            cum_tokens=c0_tok,
                            selected_by_policy=True,
                            stopped_reason="public_pass",
                        )
                    )
                continue

            # Case 3: Complete invalid -> single shared fresh fallback at original prompt
            if c0.public_flags == "invalid":
                fb = self._dispatch(
                    spec,
                    prompt=spec.base_prompt,
                    temperature=TWO_DRAW_TEMPERATURE,
                    seed_schedule=seed_schedule,
                    max_tokens=TWO_DRAW_MAX_TOKENS,
                    shared_prefix_id=c0.attempt_id,
                    context_limit=TWO_DRAW_CONTEXT_LIMIT,
                )
                fb_cum = c0_tok + fb.prompt_tokens + fb.completion_tokens
                fb_wins = fb.status == "complete" and fb.public_flags in ("valid_pass", "valid_miss")
                fb_stop = "public_pass" if fb.public_flags == "valid_pass" else "call_ceiling"
                for arm in ("fresh", "repair"):
                    rows.append(
                        self._to_row(
                            c0,
                            arm=arm,
                            call_idx=0,
                            cum_tokens=c0_tok,
                            selected_by_policy=(not fb_wins),
                            stopped_reason=None,
                        )
                    )
                    rows.append(
                        self._to_row(
                            fb,
                            arm=arm,
                            call_idx=1,
                            cum_tokens=fb_cum,
                            selected_by_policy=fb_wins,
                            stopped_reason=fb_stop,
                        )
                    )
                continue

            # Case 4: Valid miss -> separate draws in planned `branch_order[task_id]`
            assert c0.public_flags == "valid_miss"
            second_by_arm: dict[str, PhysicalAttempt] = {}
            for arm in order:
                if arm == "fresh":
                    next_prompt = spec.base_prompt
                else:
                    next_prompt = self.repair_prompt_builder(spec, c0.extracted_code)
                att = self._dispatch(
                    spec,
                    prompt=next_prompt,
                    temperature=TWO_DRAW_TEMPERATURE,
                    seed_schedule=seed_schedule,
                    max_tokens=TWO_DRAW_MAX_TOKENS,
                    shared_prefix_id=c0.attempt_id,
                    context_limit=TWO_DRAW_CONTEXT_LIMIT,
                )
                if arm == "repair" and att.prompt_tokens <= c0.prompt_tokens:
                    raise ValueError(
                        f"Repair prompt_tokens ({att.prompt_tokens}) must exceed root ({c0.prompt_tokens})"
                    )
                second_by_arm[arm] = att

            for arm in ("fresh", "repair"):
                c1 = second_by_arm[arm]
                c1_cum = c0_tok + c1.prompt_tokens + c1.completion_tokens
                c1_passes = c1.status == "complete" and c1.public_flags == "valid_pass"
                c1_stop = "public_pass" if c1_passes else "call_ceiling"
                rows.append(
                    self._to_row(
                        c0,
                        arm=arm,
                        call_idx=0,
                        cum_tokens=c0_tok,
                        selected_by_policy=(not c1_passes),
                        stopped_reason=None,
                    )
                )
                rows.append(
                    self._to_row(
                        c1,
                        arm=arm,
                        call_idx=1,
                        cum_tokens=c1_cum,
                        selected_by_policy=c1_passes,
                        stopped_reason=c1_stop,
                    )
                )

        ledger_path = self.out_dir / "candidates.jsonl"
        manifest_path = self.out_dir / "manifest.json"
        ledger_path.write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows),
            encoding="utf-8",
        )
        manifest = {
            "run_id": self.run_id,
            "model": self.model,
            "revision": self.revision,
            "tasks": {s.task_id: [s.template_id, s.family] for s in specs},
            "arms": arms,
            "seed_schedule": seed_schedule,
            "branch_order": branch_order,
            "allowed_stops": allowed_stops,
            "server_request_count": self.transport.server_request_count,
        }
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return ledger_path, manifest_path


# ---------------------------------------------------------------------------
# Isolated Audit Scorer (reads frozen files only; never imported by producer)
# ---------------------------------------------------------------------------


def _load_frozen_validator(validator_dir: Path | None = None):
    vdir = Path(validator_dir) if validator_dir is not None else DEFAULT_VALIDATOR_DIR
    vfile = vdir / "candidate_ledger.py"
    if not vfile.is_file():
        raise FileNotFoundError(f"Frozen candidate_ledger.py not found at {vfile}")
    spec = importlib.util.spec_from_file_location("frozen_candidate_ledger", str(vfile))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load validator module from {vfile}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


StubAuditOracle = Callable[[str, str, str], bool]
"""Deterministic stub scorer `(task_id, attempt_id, code_text) -> bool`."""


def default_stub_oracle(task_id: str, attempt_id: str, code_text: str) -> bool:
    """Deterministic marker-based stub oracle for zero-benchmark offline fixtures."""
    return "# AUDIT_PASS" in code_text


def audit_closed_ledger(
    *,
    ledger_path: Path,
    manifest_path: Path,
    artifacts_dir: Path,
    oracle: StubAuditOracle = default_stub_oracle,
    require_paired_reference: bool = True,
    validator_dir: Path | None = None,
) -> dict[str, Any]:
    """Verify frozen manifest + ledger closure, check every artifact digest, score ALL complete
    physical attempts (selected AND discarded), and return aggregate-only diagnostics.
    """
    validator = _load_frozen_validator(validator_dir)
    rows = [
        json.loads(line)
        for line in Path(ledger_path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    # Convert JSON lists back to tuples where validator expects tuples
    manifest_kwargs = dict(manifest)
    manifest_kwargs["tasks"] = {k: tuple(v) for k, v in manifest["tasks"].items()}
    manifest_kwargs["arms"] = {k: tuple(v) for k, v in manifest["arms"].items()}

    closed = validator.close(rows, **manifest_kwargs)
    if require_paired_reference:
        closed = validator.paired_reference(closed)

    physical, _ = closed
    audit_tuples: list[tuple[str, str, bool]] = []
    # Score EVERY unique complete physical attempt — never short-circuit on discarded programs!
    for attempt_id in sorted(physical):
        meta = physical[attempt_id]
        if meta["status"] != "complete":
            continue
        expected_digest = meta["code_sha256"]
        art_file = Path(artifacts_dir) / f"{attempt_id}.py"
        if not art_file.is_file():
            raise ValueError(f"Missing candidate artifact for complete attempt {attempt_id}")
        raw_bytes = art_file.read_bytes()
        actual_digest = sha256_bytes(raw_bytes)
        if actual_digest != expected_digest:
            raise ValueError(
                f"Artifact digest mismatch for {attempt_id}: expected {expected_digest}, got {actual_digest}"
            )
        passed = bool(oracle(meta["task_id"], attempt_id, raw_bytes.decode("utf-8")))
        audit_tuples.append((attempt_id, actual_digest, passed))

    return validator.aggregate(closed, audit_tuples)


def main() -> int:
    ap = argparse.ArgumentParser(description="Process-isolated Coding Ledger v0.1 stub audit CLI.")
    ap.add_argument("--audit", action="store_true", required=True)
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--artifacts", required=True)
    ap.add_argument("--validator-dir", default=str(DEFAULT_VALIDATOR_DIR))
    ap.add_argument("--no-paired-reference", action="store_true")
    args = ap.parse_args()

    summary = audit_closed_ledger(
        ledger_path=Path(args.ledger),
        manifest_path=Path(args.manifest),
        artifacts_dir=Path(args.artifacts),
        require_paired_reference=not args.no_paired_reference,
        validator_dir=Path(args.validator_dir),
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
