#!/usr/bin/env python3
"""Offline CPU-only integration & regression suite for Coding Ledger v0.1.

Strictly zero network, zero GPU, zero real benchmark tasks. Verifies:
  1. Frozen `LEDGER_V01.sha256` checksum integrity (when present locally).
  2. Full synthetic Two-Draw Diagnostic (`fresh` vs `repair`) across all 4 first-response
     states (`valid_pass`, `valid_miss`, `invalid` with shared fallback, `empty` & `truncated`),
     closing cleanly via `paired_reference(close(...))` and scoring EVERY discarded candidate.
  3. Process-isolated CLI `--audit` execution reading only frozen files + fail-closed rejection
     on artifact digest tampering or omitted discarded-candidate score.
  4. Rejected missing `raw_finish_reason` (both in `VLLMClient.generate` raw capture AND in
     `CodingLedgerProducer`, logging failed-work cost to `rejected_runs.jsonl`) plus exact-cap
     `raw_finish_reason="stop"` flagging (`stopped_at_output_cap`).
  5. Sparse / noncontiguous candidate ID regression (Level-2 bug class: filtered subsets
     `[1, 2]`, `[0, 2]`, `[2, 3]`, `[0, 2, 3]`, `[1, 3, 5]`), confirming naive positional
     indexing fails/remaps while `select_candidate_by_id` preserves exact ID and digest.
"""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

GPU_RSI_DIR = Path(__file__).resolve().parent
if str(GPU_RSI_DIR) not in sys.path:
    sys.path.insert(0, str(GPU_RSI_DIR))

import coding_ledger as CL  # noqa: E402
import sound_harness as SH  # noqa: E402


def _blocked(*args, **kwargs):
    raise AssertionError("Network/socket access is prohibited in offline coding_ledger tests")


class ScriptedTransport:
    """Deterministic synthetic RawTransport keyed by `(task_id, call_sequence_for_task)`."""

    def __init__(self, script: dict[tuple[str, int], CL.RawCompletion]) -> None:
        self._script = script
        self._counts: dict[str, int] = {}

    def request(
        self,
        *,
        task_id: str,
        prompt: str,
        model: str,
        temperature: float,
        seed: int,
        max_tokens: int,
    ) -> CL.RawCompletion:
        idx = self._counts.get(task_id, 0)
        self._counts[task_id] = idx + 1
        return self._script[(task_id, idx)]


def _rc(
    code: str,
    *,
    prompt_tokens: int = 120,
    completion_tokens: int = 80,
    raw_finish_reason: str | None = "stop",
    usage_source: str = "server",
    wall_time_s: float = 0.25,
    cache_hit: bool | None = False,
    reasoning_tokens: int | None = None,
    model: str = "stub-14b",
) -> CL.RawCompletion:
    return CL.RawCompletion(
        model_returned=model,
        raw_text=code if code else "Here is some explanation without code.",
        extracted_code=code,
        raw_finish_reason=raw_finish_reason,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        usage_source=usage_source,
        wall_time_s=wall_time_s,
        cache_hit=cache_hit,
        reasoning_tokens=reasoning_tokens,
    )


def _stub_public_eval(spec: CL.SyntheticTaskSpec, code: str) -> tuple[str, str]:
    if "# PUB_PASS" in code:
        return "valid_pass", "pass"
    if "# PUB_MISS" in code:
        return "valid_miss", "pass"
    return "invalid", "unchecked"


def test_frozen_ledger_checksums() -> None:
    sha_file = CL.DEFAULT_VALIDATOR_DIR / "LEDGER_V01.sha256"
    if not sha_file.is_file():
        return
    for line in sha_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        expected, rel = line.split()
        actual = hashlib.sha256((CL.DEFAULT_VALIDATOR_DIR / rel).read_bytes()).hexdigest()
        assert actual == expected, f"Frozen LEDGER_V01 checksum mismatch for {rel}"


def test_two_draw_roundtrip_discarded_scoring_and_isolated_cli() -> None:
    specs = [
        # t1: valid_miss c0 -> fresh Call 1 is DISCARDED (valid_miss) YET passes audit!
        #     repair Call 1 passes public check (selected) YET fails audit (overfit)!
        CL.SyntheticTaskSpec("syn_t1", "tpl_a", "fam_rules", "base prompt t1"),
        # t2: valid_pass c0 -> both stop at Call 0 (`public_pass`)
        CL.SyntheticTaskSpec("syn_t2", "tpl_b", "fam_algo", "base prompt t2"),
        # t3: invalid c0 -> shared valid fallback wins for both
        CL.SyntheticTaskSpec("syn_t3", "tpl_c", "fam_rules", "base prompt t3"),
        # t4: empty first response (raw stop + prose only) -> both stop with `failure`
        CL.SyntheticTaskSpec("syn_t4", "tpl_d", "fam_algo", "base prompt t4"),
        # t5: truncated first response (raw length) -> both stop with `failure`
        CL.SyntheticTaskSpec("syn_t5", "tpl_e", "fam_algo", "base prompt t5"),
    ]
    # Note: branch_order for syn_t1 is ["repair", "fresh"] to exercise non-alphabetical order!
    branch_order = {
        "syn_t1": ["repair", "fresh"],
        "syn_t2": ["fresh", "repair"],
        "syn_t3": ["repair", "fresh"],
        "syn_t4": ["fresh", "repair"],
        "syn_t5": ["repair", "fresh"],
    }
    seed_schedule = {
        "syn_t1": [101, 102, 103],
        "syn_t2": [201, 202, 203],
        "syn_t3": [301, 302, 303],
        "syn_t4": [401, 402, 403],
        "syn_t5": [501, 502, 503],
    }
    script = {
        # syn_t1: c0 valid_miss (audit fail); seq1=repair valid_pass (audit fail, exact-cap stop!);
        #         seq2=fresh valid_miss (DISCARDED by public rule, AUDIT_PASS!)
        ("syn_t1", 0): _rc("def f(): return 0  # PUB_MISS", prompt_tokens=100, completion_tokens=60),
        ("syn_t1", 1): _rc(
            "def f(): return 1  # PUB_PASS",
            prompt_tokens=165,
            completion_tokens=1536,  # exact-cap stop -> flagged in stopped_at_output_cap
            reasoning_tokens=400,
        ),
        ("syn_t1", 2): _rc("def f(): return 2  # PUB_MISS # AUDIT_PASS", prompt_tokens=100, completion_tokens=70),
        # syn_t2: c0 valid_pass + AUDIT_PASS
        ("syn_t2", 0): _rc("def g(): return 1  # PUB_PASS # AUDIT_PASS", prompt_tokens=110, completion_tokens=50),
        # syn_t3: c0 invalid -> shared fallback valid_pass + AUDIT_PASS
        ("syn_t3", 0): _rc("def h(:\n  pass  # INVALID", prompt_tokens=90, completion_tokens=40),
        ("syn_t3", 1): _rc("def h(): return 3  # PUB_PASS # AUDIT_PASS", prompt_tokens=90, completion_tokens=55),
        # syn_t4: raw stop with empty extracted code -> status="empty"
        ("syn_t4", 0): _rc("", prompt_tokens=95, completion_tokens=30, raw_finish_reason="stop"),
        # syn_t5: raw length -> status="truncated"
        ("syn_t5", 0): _rc("def k(): return", prompt_tokens=95, completion_tokens=1536, raw_finish_reason="length"),
    }

    with tempfile.TemporaryDirectory(prefix="coding_ledger_rt_") as td:
        out_dir = Path(td)
        transport = CL.CountingTransport(ScriptedTransport(script))
        with patch("socket.socket.connect", side_effect=_blocked), patch(
            "urllib.request.urlopen", side_effect=_blocked
        ):
            producer = CL.CodingLedgerProducer(
                out_dir=out_dir,
                run_id="syn_run_01",
                model="stub-14b",
                revision="rev_stub_01",
                transport=transport,
                public_eval=_stub_public_eval,
            )
            ledger_path, manifest_path = producer.run_two_draw_diagnostic(
                specs=specs,
                seed_schedule=seed_schedule,
                branch_order=branch_order,
            )

            # 8 physical requests total (3 + 1 + 2 + 1 + 1)
            assert transport.server_request_count == 8
            summary = CL.audit_closed_ledger(
                ledger_path=ledger_path,
                manifest_path=manifest_path,
                artifacts_dir=out_dir / "artifacts",
                require_paired_reference=True,
            )

        assert summary["physical"]["calls"] == 8
        fresh = summary["arms"]["fresh"]
        repair = summary["arms"]["repair"]
        # Discarded fresh Call-1 on syn_t1 MUST be scored as available_solve and lost_with_incorrect_prefix!
        assert fresh["tasks"] == 5
        assert fresh["selected_solves"] == 2  # syn_t2 + syn_t3
        assert fresh["available_solves"] == 3  # syn_t1 discarded Call-1 + syn_t2 + syn_t3!
        assert fresh["lost_with_incorrect_prefix"] == 1
        assert fresh["empty"] == 1 and fresh["truncated"] == 1

        # Repair Call-1 on syn_t1 overfit public check (selected, audit fail) and hit exact output cap
        assert repair["selected_solves"] == 2
        assert repair["available_solves"] == 2
        assert repair["stopped_at_output_cap"] == 1
        assert repair["reasoning_observed"] == 1 and repair["reasoning_tokens_observed"] == 400

        # Exact availability identity holds per arm
        for arm_stats in summary["arms"].values():
            assert (
                arm_stats["selected_solves"]
                == arm_stats["available_solves"]
                - arm_stats["lost_with_correct_prefix"]
                - arm_stats["lost_with_incorrect_prefix"]
            )

        # Pairwise `all` stratum confirms second-answer win on triggered syn_t1 goes to fresh (arm_a)
        all_pair = next(p for p in summary["pairs"] if p["group"] == "all")
        assert all_pair["triggered_pairs"] == 1
        assert all_pair["second_a_wins"] == 1 and all_pair["second_b_wins"] == 0
        assert all_pair["different_code"] == 1

        # Separate-process CLI audit reproduces identical aggregate JSON
        proc = subprocess.run(
            [
                sys.executable,
                str(GPU_RSI_DIR / "coding_ledger.py"),
                "--audit",
                "--ledger",
                str(ledger_path),
                "--manifest",
                str(manifest_path),
                "--artifacts",
                str(out_dir / "artifacts"),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        assert json.loads(proc.stdout) == summary

        # Tampering with a discarded candidate's artifact bytes MUST fail closed on digest check
        fresh_discarded = next(
            json.loads(ln)["attempt_id"]
            for ln in ledger_path.read_text(encoding="utf-8").splitlines()
            if json.loads(ln)["task_id"] == "syn_t1"
            and json.loads(ln)["arm"] == "fresh"
            and json.loads(ln)["call_idx"] == 1
        )
        (out_dir / "artifacts" / f"{fresh_discarded}.py").write_text("def tampered(): return 99", encoding="utf-8")
        try:
            CL.audit_closed_ledger(
                ledger_path=ledger_path,
                manifest_path=manifest_path,
                artifacts_dir=out_dir / "artifacts",
            )
            raise AssertionError("Expected ValueError on tampered discarded candidate artifact")
        except ValueError as exc:
            assert "digest mismatch" in str(exc).lower()


def test_missing_raw_finish_reason_and_raw_vllm_capture() -> None:
    # 1. VLLMClient.generate MUST NOT conceal missing finish_reason or missing server usage
    body_missing = {
        "model": "stub-14b",
        "choices": [{"message": {"content": "```python\ndef f(): return 1\n```"}}],
    }
    with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(body_missing).encode())):
        res = SH.VLLMClient(default_model="stub-14b").generate(prompt="fixture", seed=11)
        assert res.raw_finish_reason is None
        assert res.usage_source == "unknown"
        assert res.raw_prompt_tokens is None and res.raw_completion_tokens is None

    # 2. VLLMClient.generate preserves exact server finish_reason, usage, and reasoning_tokens
    body_server = {
        "model": "stub-14b",
        "choices": [{"message": {"content": "```python\ndef f(): return 1\n```"}, "finish_reason": "length"}],
        "usage": {
            "prompt_tokens": 123,
            "completion_tokens": 1536,
            "completion_tokens_details": {"reasoning_tokens": 900},
        },
    }
    with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(body_server).encode())):
        res2 = SH.VLLMClient(default_model="stub-14b").generate(prompt="fixture", seed=12)
        assert res2.raw_finish_reason == "length"
        assert res2.usage_source == "server"
        assert res2.raw_prompt_tokens == 123 and res2.raw_completion_tokens == 1536
        assert res2.reasoning_tokens == 900 and res2.latency_s > 0

    # 3. CodingLedgerProducer MUST reject missing raw_finish_reason and log cost to rejected_runs.jsonl
    spec = CL.SyntheticTaskSpec("syn_bad", "tpl_x", "fam_x", "base prompt")
    with tempfile.TemporaryDirectory(prefix="coding_ledger_rej_") as td:
        out_dir = Path(td)
        transport = CL.CountingTransport(
            ScriptedTransport(
                {("syn_bad", 0): _rc("def f(): return 1  # PUB_PASS", raw_finish_reason=None)}
            )
        )
        producer = CL.CodingLedgerProducer(
            out_dir=out_dir,
            run_id="syn_rej",
            model="stub-14b",
            revision="rev_01",
            transport=transport,
            public_eval=_stub_public_eval,
        )
        try:
            producer.run_two_draw_diagnostic(
                specs=[spec],
                seed_schedule={"syn_bad": [1, 2, 3]},
                branch_order={"syn_bad": ["fresh", "repair"]},
            )
            raise AssertionError("Expected ValueError on missing raw_finish_reason")
        except ValueError as exc:
            assert "raw_finish_reason" in str(exc)
        assert transport.server_request_count == 1
        rej_rows = [json.loads(ln) for ln in producer.rejected_runs_path.read_text(encoding="utf-8").splitlines()]
        assert len(rej_rows) == 1 and rej_rows[0]["raw_finish_reason"] is None
        assert not (out_dir / "candidates.jsonl").exists()


def test_sparse_candidate_id_regression() -> None:
    """Level-2 candidate-ID defect regression: sparse/noncontiguous filtered candidate pools."""
    dummy_se = SH.SoundCheckResult(
        syntax_ok=True,
        forbid_eval_ok=True,
        func_defined=True,
        public_passed_count=1,
        public_total_count=1,
        public_all_passed=True,
        non_mutation_ok=True,
        idempotency_ok=True,
        calls_observed=1,
        timed_out=False,
        global_error="",
        public_results=(),
        non_mutation_errors=(),
        idempotency_errors=(),
    )

    # All noncontiguous filtered subsets (including the exact Level-2 case [1, 2] with winner=1!)
    sparse_subsets = (
        [1, 2],
        [0, 2],
        [2, 3],
        [0, 2, 3],
        [1, 3, 5],
    )
    naive_remaps = 0
    naive_index_errors = 0
    for ids in sparse_subsets:
        filtered = [
            SH.CandidateRecord(
                candidate_idx=cid,
                origin=f"cand_{cid}",
                code=f"def solve(): return {cid}",
                sound_eval=dummy_se,
                prompt_tokens=100,
                completion_tokens=40,
                wall_time_s=0.1,
            )
            for cid in ids
        ]
        for winner_id in ids:
            # Verify naive positional indexing (`filtered[winner_id]`) exhibits the exact Level-2 bug
            if winner_id < len(filtered):
                if filtered[winner_id].candidate_idx != winner_id:
                    naive_remaps += 1
            else:
                naive_index_errors += 1

            # Safe ID-based lookup MUST always return the exact intended candidate and code digest
            chosen = SH.select_candidate_by_id(filtered, winner_id, eligible_ids=ids)
            assert chosen.candidate_idx == winner_id
            assert chosen.code == f"def solve(): return {winner_id}"
            assert CL.sha256_text(chosen.code) == CL.sha256_text(f"def solve(): return {winner_id}")

        # Out-of-eligible-set ID MUST fail closed
        try:
            SH.select_candidate_by_id(filtered, max(ids) + 1, eligible_ids=ids)
            raise AssertionError("Expected ValueError for non-eligible candidate_idx")
        except ValueError:
            pass

    # Confirm the fixture actually reproduced both failure modes (remapping AND IndexError)
    assert naive_remaps >= 2 and naive_index_errors >= 5


def main() -> int:
    test_frozen_ledger_checksums()
    test_two_draw_roundtrip_discarded_scoring_and_isolated_cli()
    test_missing_raw_finish_reason_and_raw_vllm_capture()
    test_sparse_candidate_id_regression()
    print("ALL_CODING_LEDGER_V01_TESTS_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
