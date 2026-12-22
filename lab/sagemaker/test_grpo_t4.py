#!/usr/bin/env python3
"""Offline zero-spend CPU test suite for Track T4 GRPO/DAPO (`train_appworld_grpo.py`) & Stage R5.

Verifies:
  1. Verifiable reward calculation (`binary` & lexicographic `dense_plus_binary`).
  2. Group-relative advantage `A_i = (r_i - mean)/(std + eps)` and DAPO zero-variance group skipping.
  3. Schulman k3 KL anchor (`>= 0`, exact 0 at identity, overflow-safe).
  4. DAPO asymmetric Clip-Higher (`clip_low=0.20, clip_high=0.28`) surrogate loss & token masking.
  5. Exact T4 2x2 Evaluation Matrix (`base`, `base_harness`, `rl`, `rl_harness`), paired `RL - base`,
     `harness - base`, 2x2 interaction `(rl_harness - rl) - (base_harness - base)`, 10k task-clustered
     bootstrap 95% CIs, and exact two-sided McNemar p-values across additive, subtractive, and
     synergistic regimes.
  6. End-to-end CLI `--smoke-test`, both `code_bundle` & `appworld` dry-run pipelines, loopback-only
     client enforcement, `summarize_rsi.py` Stage R5 leak-scanned aggregation, and `run_rsi_pod.sh`
     split-GPU shell syntax.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SAGEMAKER_DIR = Path(__file__).resolve().parent
LAB_DIR = SAGEMAKER_DIR.parent
GPU_RSI_DIR = LAB_DIR / "gpu_rsi"
for _p in (str(SAGEMAKER_DIR), str(GPU_RSI_DIR), str(LAB_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import summarize_rsi as SUM  # noqa: E402
import train_appworld_grpo as GRPO  # noqa: E402


def test_verifiable_reward_modes() -> None:
    assert GRPO.compute_verifiable_reward(passed_count=5, total_count=5, all_passed=True, reward_mode="binary") == 1.0
    assert GRPO.compute_verifiable_reward(passed_count=4, total_count=5, all_passed=False, reward_mode="binary") == 0.0

    r_full = GRPO.compute_verifiable_reward(
        passed_count=5, total_count=5, all_passed=True, reward_mode="dense_plus_binary"
    )
    r_part = GRPO.compute_verifiable_reward(
        passed_count=4, total_count=5, all_passed=False, reward_mode="dense_plus_binary"
    )
    r_zero = GRPO.compute_verifiable_reward(
        passed_count=0, total_count=5, all_passed=False, reward_mode="dense_plus_binary"
    )
    assert abs(r_full - 1.0) < 1e-6
    assert abs(r_part - 0.4) < 1e-6
    assert abs(r_zero - 0.0) < 1e-6
    assert r_full > r_part > r_zero


def test_group_advantages_and_dapo_zero_var_skip() -> None:
    # Exact check on [1.0, 1.0, 0.0, 0.0]: mean=0.5, std=0.5
    g = GRPO.compute_group_advantages([1.0, 1.0, 0.0, 0.0], task_id="t_mix", eps=1e-6)
    assert g.skipped_zero_var is False
    assert abs(g.mean_reward - 0.5) < 1e-12
    assert abs(g.std_reward - 0.5) < 1e-12
    expected_pos = 0.5 / (0.5 + 1e-6)
    assert abs(g.advantages[0] - expected_pos) < 1e-9
    assert abs(g.advantages[2] + expected_pos) < 1e-9
    assert abs(sum(g.advantages)) < 1e-9

    # DAPO skips all-pass, all-fail, constant partial, and empty groups
    g_pass = GRPO.compute_group_advantages([1.0, 1.0, 1.0, 1.0], task_id="t_pass")
    assert g_pass.skipped_zero_var is True and g_pass.skip_reason == "all_pass_zero_var"
    assert g_pass.advantages == [0.0, 0.0, 0.0, 0.0]

    g_fail = GRPO.compute_group_advantages([0.0, 0.0, 0.0, 0.0], task_id="t_fail")
    assert g_fail.skipped_zero_var is True and g_fail.skip_reason == "all_fail_zero_var"
    assert g_fail.advantages == [0.0, 0.0, 0.0, 0.0]

    g_const = GRPO.compute_group_advantages([0.3, 0.3, 0.3], task_id="t_const")
    assert g_const.skipped_zero_var is True and g_const.skip_reason == "constant_zero_var"

    g_empty = GRPO.compute_group_advantages([], task_id="t_empty")
    assert g_empty.skipped_zero_var is True and g_empty.skip_reason == "empty"


def test_kl_k3_and_dapo_asymmetric_clipped_surrogate() -> None:
    # KL exactness & non-negativity
    assert GRPO.compute_dapo_kl_k3(-2.0, -2.0) == 0.0
    assert GRPO.compute_dapo_kl_k3(-1.5, -2.0) > 0.0
    assert GRPO.compute_dapo_kl_k3(-2.5, -2.0) > 0.0
    assert math.isfinite(GRPO.compute_dapo_kl_k3(-100.0, 100.0))

    # Asymmetric Clip-Higher check: ratio = 1.25 is inside [0.80, 1.28] -> NOT clipped!
    log_125 = math.log(1.25)
    res_unclipped = GRPO.compute_dapo_clipped_surrogate_loss(
        logp_cur=[[-9.9, -1.0 + log_125]],
        logp_old=[[-1.0, -1.0]],
        logp_ref=[[-1.0, -1.0]],
        advantages=[2.0],
        token_masks=[[0, 1]],  # First token masked out (prompt/REPL observation)
        clip_low=0.20,
        clip_high=0.28,
        kl_beta=0.04,
    )
    assert res_unclipped["n_active_tokens"] == 1.0
    assert res_unclipped["clip_high_frac"] == 0.0
    assert res_unclipped["clip_low_frac"] == 0.0
    # Unclipped policy loss = -(1.25 * 2.0) = -2.5
    assert abs(res_unclipped["policy_loss"] - (-2.5)) < 1e-5

    # Ratio = 1.40 > 1.28 -> clipped to 1.28 for positive advantage!
    log_140 = math.log(1.40)
    res_clip_hi = GRPO.compute_dapo_clipped_surrogate_loss(
        logp_cur=[[-1.0 + log_140]],
        logp_old=[[-1.0]],
        logp_ref=[[-1.0]],
        advantages=[2.0],
        token_masks=[[1]],
        clip_low=0.20,
        clip_high=0.28,
        kl_beta=0.0,
    )
    assert res_clip_hi["clip_high_frac"] == 1.0
    # Clipped policy loss = -(1.28 * 2.0) = -2.56 (not -2.80!)
    assert abs(res_clip_hi["policy_loss"] - (-2.56)) < 1e-5

    # Ratio = 0.65 < 0.80 with negative advantage -> clipped to 0.80!
    log_065 = math.log(0.65)
    res_clip_lo = GRPO.compute_dapo_clipped_surrogate_loss(
        logp_cur=[[-1.0 + log_065]],
        logp_old=[[-1.0]],
        logp_ref=[[-1.0]],
        advantages=[-2.0],
        token_masks=[[1]],
        clip_low=0.20,
        clip_high=0.28,
        kl_beta=0.0,
    )
    assert res_clip_lo["clip_low_frac"] == 1.0
    # min(0.65 * -2.0 = -1.30, 0.80 * -2.0 = -1.60) = -1.60 => policy_loss = +1.60
    assert abs(res_clip_lo["policy_loss"] - 1.60) < 1e-5


def _make_2x2_records(pattern_fn, n_tasks: int = 30, seeds: tuple[int, ...] = (100, 101)):
    recs = {arm: [] for arm in ("base", "base_harness", "rl", "rl_harness")}
    for i in range(n_tasks):
        for s in seeds:
            b, bh, r, rh = pattern_fn(i, s)
            for arm, ok in (("base", b), ("base_harness", bh), ("rl", r), ("rl_harness", rh)):
                recs[arm].append(
                    GRPO.EvalCellRecord(
                        arm=arm,
                        task_id=f"task_{i:02d}",
                        seed=s,
                        passed=ok,
                        score=1.0 if ok else 0.2,
                        llm_calls=3 if "harness" in arm else 1,
                    )
                )
    return recs


def test_2x2_evaluation_matrix_regimes_and_mcnemar() -> None:
    # Exact McNemar unit check: 8 vs 0 discordant pairs -> p = 2 / 2^8 = 0.0078125
    mc = GRPO.exact_mcnemar_p_value([True] * 8 + [False] * 2, [False] * 10)
    assert mc["a_wins"] == 8 and mc["b_wins"] == 0 and abs(mc["p_value"] - 0.007812) < 1e-5

    # Regime 1: Purely additive (harness gain +0.30 survives completely on RL -> interaction = 0.0)
    add_recs = _make_2x2_records(lambda i, _s: (i < 6, i < 15, i < 15, i < 24), n_tasks=30, seeds=(100, 101))
    add_mat = GRPO.compute_2x2_evaluation_matrix(add_recs, n_resamples=2000, pilot_mde=0.10, seed=1)
    assert add_mat["primary_rl_minus_base"]["clustered_by_task"] is True
    assert abs(add_mat["primary_rl_minus_base"]["pass_at_1_bootstrap_ci"]["mean_diff"] - 0.30) < 1e-4
    assert abs(add_mat["harness_on_base"]["pass_at_1_bootstrap_ci"]["mean_diff"] - 0.30) < 1e-4
    assert abs(add_mat["harness_on_rl"]["pass_at_1_bootstrap_ci"]["mean_diff"] - 0.30) < 1e-4
    assert abs(add_mat["interaction_2x2"]["pass_at_1_bootstrap_ci"]["mean_diff"] - 0.0) < 1e-4
    assert add_mat["interaction_2x2"]["harness_gain_survives_on_rl"] is True
    assert add_mat["interaction_2x2"]["interpretation"] == "additive_harness_gain_survives_on_rl"
    assert add_mat["pilot_mde_gate"]["passed"] is True

    # Regime 2: Subtractive / absorbed (RL absorbs entire harness gain -> interaction = -0.40, CI < 0)
    sub_recs = _make_2x2_records(lambda i, _s: (i < 6, i < 18, i < 18, i < 18), n_tasks=30, seeds=(100,))
    sub_mat = GRPO.compute_2x2_evaluation_matrix(sub_recs, n_resamples=2000, pilot_mde=0.10, seed=2)
    inter_sub = sub_mat["interaction_2x2"]
    assert abs(inter_sub["pass_at_1_bootstrap_ci"]["mean_diff"] - (-0.40)) < 1e-4
    assert inter_sub["pass_at_1_bootstrap_ci"]["ci_high"] < 0.0
    assert inter_sub["interpretation"] == "subtractive_harness_partially_absorbed_by_rl"

    # Regime 3: Synergistic (RL + harness unlocks much more than sum -> interaction = +0.50, CI > 0)
    syn_recs = _make_2x2_records(lambda i, _s: (i < 3, i < 6, i < 6, i < 24), n_tasks=30, seeds=(100,))
    syn_mat = GRPO.compute_2x2_evaluation_matrix(syn_recs, n_resamples=2000, pilot_mde=0.05, seed=3)
    inter_syn = syn_mat["interaction_2x2"]
    assert abs(inter_syn["pass_at_1_bootstrap_ci"]["mean_diff"] - 0.50) < 1e-4
    assert inter_syn["pass_at_1_bootstrap_ci"]["ci_low"] > 0.0
    assert inter_syn["interpretation"] == "synergistic_superadditive"


def test_loopback_only_rollout_client_guard() -> None:
    c = GRPO.VLLMRolloutClient(port=8766)
    assert c.base_url == "http://127.0.0.1:8766"
    try:
        GRPO.VLLMRolloutClient(base_url="https://api.openrouter.ai/v1")
        raise AssertionError("Expected ValueError for non-loopback URL")
    except ValueError:
        pass


def test_cli_smoke_test_and_summarize_r5_leak_guard() -> None:
    proc = subprocess.run(
        [sys.executable, str(SAGEMAKER_DIR / "train_appworld_grpo.py"), "--smoke-test"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    payload = json.loads(proc.stdout)
    assert payload["smoke_test_passed"] is True
    assert payload["elapsed_secs"] < 5.0
    assert payload["r5_summary"]["stage"] == "R5_t4_verifiable_grpo"

    # Verify both env modes integrate cleanly into summarize_rsi.py with zero leaks
    for env_name in ("code_bundle", "appworld"):
        with tempfile.TemporaryDirectory(prefix=f"grpo_r5_{env_name}_") as td:
            rd = Path(td)
            cfg = GRPO.GRPOConfig(
                env=env_name,
                backend="dry_run",
                group_size=4,
                max_turns=1,
                max_train_tasks=4,
                max_eval_tasks=10,
                eval_seeds=(100, 101),
                n_bootstrap=500,
                seed=7,
            )
            GRPO.run_grpo_t4_pipeline(cfg=cfg, runs_dir=rd, served_name="test-qwen3-14b", verbose=False)
            unified = SUM.build_safe_summary(rd)
            assert unified["leak_guard_passed"] is True
            assert unified["stages_present"] == ["r5"]
            assert unified["R5_t4_verifiable_grpo"]["env"] == env_name
            assert "interaction_2x2" in unified["R5_t4_verifiable_grpo"]["eval_2x2"]


def test_effective_system_prompt_parity_and_encoder_identity() -> None:
    # 1. Helper unit checks: flag off, flag on, already present, empty system, missing system.
    base_msgs = [{"role": "system", "content": "Base sys."}, {"role": "user", "content": "Hi"}]
    off = GRPO.apply_effective_system_directive(base_msgs, no_think=False)
    assert off == base_msgs and off is not base_msgs and off[0] is not base_msgs[0]

    on = GRPO.apply_effective_system_directive(base_msgs, no_think=True)
    assert on[0]["content"] == "Base sys.\n/no_think"
    assert GRPO.apply_effective_system_directive(on, no_think=True) == on  # idempotent

    already = [{"role": "system", "content": "Base sys.\n/no_think"}, {"role": "user", "content": "Hi"}]
    already_on = GRPO.apply_effective_system_directive(already, no_think=True)
    assert already_on[0]["content"].count("/no_think") == 1
    assert GRPO.apply_effective_system_directive(already, no_think=False)[0]["content"].count("/no_think") == 1

    empty_sys = GRPO.apply_effective_system_directive([{"role": "system", "content": ""}], no_think=True)
    assert empty_sys == [{"role": "system", "content": "/no_think"}]

    no_sys = GRPO.apply_effective_system_directive([{"role": "user", "content": "Hi"}], no_think=True)
    assert no_sys[0] == {"role": "system", "content": "/no_think"}
    assert GRPO.apply_effective_system_directive(no_sys, no_think=True) == no_sys

    # Deterministic byte-level stub tokenizers for both chat_template and fallback paths.
    class _ChatTemplateTokenizer:
        chat_template = "stub"

        def __init__(self) -> None:
            self.seen_histories: list[list[dict[str, str]]] = []

        def apply_chat_template(
            self,
            sub: list[dict[str, str]],
            *,
            tokenize: bool = True,
            add_generation_prompt: bool = False,
        ) -> list[int]:
            assert tokenize is True and add_generation_prompt is False
            self.seen_histories.append([dict(m) for m in sub])
            rendered = "".join(f"<{m['role']}>{m['content']}</{m['role']}>" for m in sub)
            return list(rendered.encode("utf-8"))

    class _FallbackTokenizer:
        def encode(self, text: str, add_special_tokens: bool = False) -> list[int]:
            assert add_special_tokens is False
            return list(text.encode("utf-8"))

    # 2. Multi-turn AppWorldGRPOEnv parity (3 turns) + training encoder identity.
    class _StubAppWorld:
        def __init__(self, **kw: object) -> None:
            self.task = SimpleNamespace(
                instruction="synthetic",
                supervisor=SimpleNamespace(first_name="a", last_name="b", email="e", phone_number="p"),
            )
            self.n = 0

        def __enter__(self) -> "_StubAppWorld":
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def execute(self, _code: str) -> str:
            self.n += 1
            return f"obs_{self.n}"

        def task_completed(self) -> bool:
            return self.n >= 3

        def evaluate(self) -> SimpleNamespace:
            return SimpleNamespace(pass_count=1, total_count=1, success=True)

    for no_think, sys_text, exp_count in (
        (False, "Base system.", 0),
        (True, "Base system.", 1),
        (True, "Base system.\n/no_think", 1),
        (False, "Base system.\n/no_think", 1),
    ):
        client = GRPO.VLLMRolloutClient(default_model="stub", no_think=no_think)
        sent: list[list[dict[str, str]]] = []

        def _intercept(path: str, payload: dict[str, object]) -> dict[str, object]:
            assert path == "/v1/chat/completions"
            msgs_sent = [dict(m) for m in payload["messages"]]  # type: ignore[index]
            sent.append(msgs_sent)
            turn_i = len(sent)
            return {
                "model": "stub",
                "choices": [{"message": {"content": f"```python\nx = {turn_i}\n```"}}],
            }

        client._post_json = _intercept  # type: ignore[method-assign]
        env = GRPO.AppWorldGRPOEnv(max_turns=5)
        with patch.dict(
            sys.modules,
            {"agent": SimpleNamespace(SYSTEM=sys_text), "appworld": SimpleNamespace(AppWorld=_StubAppWorld)},
        ):
            traj = env.run_episode(
                "stub_task",
                client=client,
                model="stub",
                seed=7,
                temperature=0.0,
                max_tokens=32,
            )

        assert len(sent) == 3 and len(traj.messages) == 8
        for payload_msgs in sent:
            assert traj.messages[: len(payload_msgs)] == payload_msgs
            assert payload_msgs[0]["content"].count("/no_think") == exp_count
        assert traj.messages[0]["content"] == sent[0][0]["content"]
        assert traj.messages[0]["content"].count("/no_think") == exp_count

        # Verify LoRAGRPOTrainer._encode_messages_with_assistant_mask receives identical prompt.
        for use_template in (True, False):
            trainer = object.__new__(GRPO.LoRAGRPOTrainer)
            trainer.cfg = GRPO.GRPOConfig(max_seq_length=4096)
            tok = _ChatTemplateTokenizer() if use_template else _FallbackTokenizer()
            trainer.tokenizer = tok
            ids, mask = trainer._encode_messages_with_assistant_mask(traj.messages)
            assert len(ids) == len(mask) and sum(mask) > 0
            decoded_full = bytes(ids).decode("utf-8")
            decoded_asst = bytes(b for b, m in zip(ids, mask) if m == 1).decode("utf-8")
            decoded_ctx = bytes(b for b, m in zip(ids, mask) if m == 0).decode("utf-8")
            assert sent[0][0]["content"] in decoded_ctx
            assert decoded_ctx.count("/no_think") == exp_count
            assert "/no_think" not in decoded_asst
            for t_idx in (1, 2, 3):
                assert f"x = {t_idx}" in decoded_asst
            if use_template:
                assert tok.seen_histories[-1] == traj.messages
                for payload_msgs in sent:
                    assert tok.seen_histories[len(payload_msgs) - 1] == payload_msgs
            assert decoded_full  # non-empty

    # 3. Multi-turn CodeBundleGRPOEnv parity (2 turns) for both flag settings.
    code_env = GRPO.CodeBundleGRPOEnv(max_turns=2)
    sample_task = code_env.TB.TRAIN_30[0]
    for no_think, exp_count in ((False, 0), (True, 1)):
        client = GRPO.VLLMRolloutClient(default_model="stub", no_think=no_think)
        sent_cb: list[list[dict[str, str]]] = []

        def _intercept_cb(path: str, payload: dict[str, object]) -> dict[str, object]:
            assert path == "/v1/chat/completions"
            sent_cb.append([dict(m) for m in payload["messages"]])  # type: ignore[index]
            return {
                "model": "stub",
                "choices": [{"message": {"content": "```python\ndef broken():\n    return None\n```"}}],
            }

        client._post_json = _intercept_cb  # type: ignore[method-assign]
        trajs = code_env.rollout_group(
            sample_task,
            client=client,
            model="stub",
            group_size=1,
            temperature=0.0,
            max_tokens=32,
            base_seed=11,
        )
        assert len(trajs) == 1 and len(sent_cb) == 2
        tr_cb = trajs[0]
        for payload_msgs in sent_cb:
            assert tr_cb.messages[: len(payload_msgs)] == payload_msgs
            assert payload_msgs[0]["content"].count("/no_think") == exp_count
        assert tr_cb.messages[0]["content"] == sent_cb[0][0]["content"]


def test_opt_in_baseline_contract_consumer_and_forced_miss_retry() -> None:
    # 1. Fail-closed validation: obs_char_limit without contract, bool cap, malformed contract, missing module.
    for bad_call in (
        lambda: GRPO.resolve_baseline_contract(None, 6000),
        lambda: GRPO.AppWorldGRPOEnv(baseline_obs_char_limit=6000),
        lambda: GRPO.resolve_baseline_contract("aw-base-1+g1", True),
        lambda: GRPO.validate_baseline_contract(SimpleNamespace(version_id="bad")),
    ):
        try:
            bad_call()
            raise AssertionError("Expected ValueError/TypeError on invalid contract args")
        except (ValueError, TypeError):
            pass

    # Duck-typed opt-in contract mirroring Claude's 1aff19d baseline.py protocol (no cross-branch dependency).
    import re as _re

    _py_block = _re.compile(r"```(?:python|py)\s*\n(.*?)```", _re.S)
    _py_open = _re.compile(r"```(?:python|py)\s*\n")

    class _StubContract:
        version_id = "aw-base-1+g1"
        system = "CONTRACT_SYSTEM_V1"
        stop = ("```output", "Output:\n```")
        obs_char_limit = 6000

        def parse_action(self, reply: str) -> SimpleNamespace:
            m = _py_block.search(reply or "")
            if m:
                body = m.group(1)
                if not body.strip():
                    return SimpleNamespace(code=None, status="empty_block")
                rest = reply[m.end() :].split("\n", 1)[0]
                if bool(_re.fullmatch(r"[\w+-]+\s*", rest)) or (body != "" and not body.endswith("\n")):
                    return SimpleNamespace(code=None, status="ambiguous_boundary")
                extra = len(_py_block.findall(reply)) > 1
                return SimpleNamespace(code=body, status="ok_extra_blocks" if extra else "ok")
            if _py_open.search(reply or ""):
                return SimpleNamespace(code=None, status="unclosed_block")
            return SimpleNamespace(code=None, status="unlabelled_fence" if "```" in (reply or "") else "no_fence")

        def format_feedback(self, action: SimpleNamespace) -> str:
            assert action.code is None
            return f"CONTRACT_FEEDBACK:{action.status}"

        def clip(self, obs: str) -> str:
            n = self.obs_char_limit
            return obs if len(obs) <= n else obs[:n] + f"\n...[truncated {len(obs) - n} chars]"

        def identity(self) -> dict[str, object]:
            return {
                "version_id": self.version_id,
                "format": "v1",
                "answer": "v1",
                "parser": "first_closed_python_block/v1/g1",
                "boundary_guard": "g1",
                "feedback": "feedback/v1",
                "obs_char_limit": self.obs_char_limit,
                "stop": list(self.stop),
                "system_sha": "aaaabbbbccccdddd",
                "feedback_sha": "1111222233334444",
                "parser_sha": "5555666677778888",
                "hash": "9999aaaabbbbcccc",
            }

    contract = _StubContract()
    safe_ident = GRPO.sanitize_baseline_identity(
        contract.identity(), no_think=True, max_seq_length=4096, max_turns=40
    )
    assert safe_ident["version_id"] == "aw-base-1+g1"
    assert safe_ident["obs_char_limit"] == 6000
    assert safe_ident["stop_count"] == 2
    assert SUM.scan_summary_for_leaks({"effective_baseline": safe_ident}) == []

    # 2. Multi-turn forced miss (unlabelled_fence -> ambiguous_boundary -> valid retry with 6,500-char obs -> ok_extra_blocks).
    scripted_replies = [
        "```\nprint('miss')\n```",  # Turn 1: unlabelled_fence (must NOT execute)
        "```python\nx = 1\n```python\ny = 2\n```",  # Turn 2: ambiguous_boundary under +g1 (must NOT execute)
        "```python\nres = 'ok_retry'\n```",  # Turn 3: valid retry -> returns 6,500 chars -> clipped at 6,000
        "```python\ndone = 1\n```\n```python\nextra = 2\n```",  # Turn 4: ok_extra_blocks -> completes
    ]

    class _StubAppWorld:
        executed: list[str] = []

        def __init__(self, **kw: object) -> None:
            self.task = SimpleNamespace(
                instruction="synthetic",
                supervisor=SimpleNamespace(first_name="a", last_name="b", email="e", phone_number="p"),
            )
            self.exec_calls: list[str] = []

        def __enter__(self) -> "_StubAppWorld":
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def execute(self, code: str) -> str:
            self.exec_calls.append(code)
            _StubAppWorld.executed.append(code)
            return "Z" * 6500 if len(self.exec_calls) == 1 else "completed"

        def task_completed(self) -> bool:
            return len(self.exec_calls) >= 2

        def evaluate(self) -> SimpleNamespace:
            return SimpleNamespace(pass_count=1, total_count=1, success=True)

    for no_think in (False, True):
        _StubAppWorld.executed = []
        client = GRPO.VLLMRolloutClient(default_model="stub", no_think=no_think)
        sent: list[list[dict[str, str]]] = []
        stops_seen: list[list[str] | None] = []

        def _intercept(path: str, payload: dict[str, object]) -> dict[str, object]:
            assert path == "/v1/chat/completions"
            idx = len(sent)
            sent.append([dict(m) for m in payload["messages"]])  # type: ignore[index]
            stops_seen.append(payload.get("stop"))  # type: ignore[arg-type]
            return {"model": "stub", "choices": [{"message": {"content": scripted_replies[idx]}}]}

        client._post_json = _intercept  # type: ignore[method-assign]
        env = GRPO.AppWorldGRPOEnv(max_turns=6, baseline_contract=contract)
        with patch.dict(sys.modules, {"appworld": SimpleNamespace(AppWorld=_StubAppWorld)}):
            traj = env.run_episode("stub_task", client=client, model="stub", seed=13, temperature=0.0, max_tokens=64)

        assert len(sent) == 4 and len(traj.messages) == 10
        assert all(s == ["```output", "Output:\n```"] for s in stops_seen)
        # Forced misses on turns 1 & 2 never executed code; only turns 3 & 4 executed.
        assert _StubAppWorld.executed == ["res = 'ok_retry'\n", "done = 1\n"]
        assert traj.action_statuses == ["unlabelled_fence", "ambiguous_boundary", "ok", "ok_extra_blocks"]
        # Exact feedback messages and 6,000-char cap (500 truncated, NOT 2,500!).
        assert traj.messages[3]["content"] == "Output:\n```\nCONTRACT_FEEDBACK:unlabelled_fence\n```"
        assert traj.messages[5]["content"] == "Output:\n```\nCONTRACT_FEEDBACK:ambiguous_boundary\n```"
        assert "truncated 500 chars" in traj.messages[7]["content"]
        # Full outgoing-vs-stored parity across all 4 turns (including forced miss + retry).
        for payload_msgs in sent:
            assert traj.messages[: len(payload_msgs)] == payload_msgs
        assert traj.messages[0]["content"] == ("CONTRACT_SYSTEM_V1\n/no_think" if no_think else "CONTRACT_SYSTEM_V1")


def test_run_rsi_pod_split_gpu_and_r5_wired() -> None:
    launcher = GPU_RSI_DIR / "run_rsi_pod.sh"
    subprocess.run(["bash", "-n", str(launcher)], check=True)
    text = launcher.read_text(encoding="utf-8")
    for token in (
        "SPLIT_GPU=",
        "SERVE_GPUS=",
        "TRAIN_GPUS=",
        "VLLM_ALLOW_RUNTIME_LORA_UPDATING=True",
        "hot_load_lora",
        "if has r5; then",
        "lab/sagemaker/train_appworld_grpo.py",
    ):
        assert token in text, f"Expected token {token!r} in run_rsi_pod.sh"


def main() -> int:
    test_verifiable_reward_modes()
    test_group_advantages_and_dapo_zero_var_skip()
    test_kl_k3_and_dapo_asymmetric_clipped_surrogate()
    test_2x2_evaluation_matrix_regimes_and_mcnemar()
    test_loopback_only_rollout_client_guard()
    test_cli_smoke_test_and_summarize_r5_leak_guard()
    test_effective_system_prompt_parity_and_encoder_identity()
    test_opt_in_baseline_contract_consumer_and_forced_miss_retry()
    test_run_rsi_pod_split_gpu_and_r5_wired()
    print("ALL_T4_GRPO_TESTS_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
