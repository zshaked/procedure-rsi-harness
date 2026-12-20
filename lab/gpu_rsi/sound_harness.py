"""100%-Sound Executable Verification Harness, MBR Consensus, Anti-Anchoring, and vLLM Client.

Pure Python stdlib (zero external packages required on SageMaker GPU pods).
Strictly enforces:
  - Local loopback vLLM HTTP calls ONLY (`http://127.0.0.1:$PORT/v1/chat/completions`).
  - Zero Hugging Face downloads at runtime.
  - Zero hidden-test leakage into any generation, repair, or selection step.
  - 0.0% false-negative preflight gate on all 60 reference solutions (TRAIN_30 + TEST_30).
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

GPU_RSI_DIR = Path(__file__).resolve().parent
if str(GPU_RSI_DIR) not in sys.path:
    sys.path.insert(0, str(GPU_RSI_DIR))

from tasks_bundle import (  # noqa: E402
    CATEGORIES,
    CORE_15,
    EXT_15,
    TEST_30,
    TRAIN_30,
    BenchmarkTask,
    assert_zero_train_test_overlap,
    evaluate_code_in_subprocess,
)
from tasks_powered_100 import (  # noqa: E402
    TEST_100,
    TEST_SPLIT_CHOICES,
    assert_powered_100_disjointness,
    compute_split_mde_table,
    estimate_paired_mde,
    get_test_split,
)

ANTI_ANCHORING_COSINE_THRESHOLD = 0.85
BEST_OF_K_SEEDS: tuple[int, ...] = (42, 43, 44, 45)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE)
_CODE_BLOCK_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9_]+")

PROSE_GUARDRAILS_MD = """# Engineering Guardrails (guardrails.md)
Before writing your final Python implementation, carefully verify EVERY invariant mentally:
1. **Never silently overwrite contradictions**: Explicitly detect duplicates, conflicts, invalid values,
   and state violations; flag or reject them per spec without mutating valid balances/state.
2. **Boundary inclusivity**: Double-check `<=` vs `<`, `>=` vs `>`, half-open `[start, end)` intervals,
   exact cutoff dates, exact window expirations, and `None`/empty-input edge cases.
3. **Deterministic ordering & tie-breaking**: Sort output keys, error/flagged lists, and tie-breakers
   EXACTLY as specified (alphabetical, `(seq, id)`, highest priority then smallest label, etc.).
4. **Atomic validation before mutation**: Validate ALL constraints before applying state changes so
   rejected items never leak partial side effects into accumulators, queues, or caller inputs.
5. **Exact numeric & type hygiene**: Handle floating-point rounding (`round(..., 2)` or `round(..., 4)`),
   reject `bool` where numeric values are required (`isinstance(x, bool)` is a subclass of `int` in Python),
   and guard against `NaN`/`inf`/division-by-zero cleanly without uncaught exceptions.
6. **Pure standard library Python**: Never use `eval`/`exec`/`compile` when forbidden; include all needed
   stdlib imports (`math`, `re`, `heapq`, `collections`, `datetime`) at the top of your code block.
"""


# ---------------------------------------------------------------------------
# Pure-Stdlib Cosine N-Gram Hash Encoder (Clean-Slate Anti-Anchoring)
# ---------------------------------------------------------------------------


class CosineNgramEncoder:
    """Deterministic, zero-dependency signed n-gram hash encoder in R^dim."""

    def __init__(self, dim: int = 64, seed: int = 202604) -> None:
        if dim < 16:
            raise ValueError("Embedding dimension must be >= 16")
        self.dim = dim
        self.seed = seed

    def _hash_token(self, token: str) -> tuple[int, float]:
        digest = hashlib.blake2b(f"{self.seed}:{token}".encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "big")
        bucket = val % self.dim
        sign = 1.0 if ((val >> 63) & 1) == 0 else -1.0
        return bucket, sign

    def encode_text(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = _TOKEN_RE.findall(text.lower())[:256]
        for tok in tokens:
            idx, sign = self._hash_token(f"txt:{tok}")
            vec[idx] += sign
        for i in range(len(tokens) - 1):
            idx, sign = self._hash_token(f"txt2:{tokens[i]}_{tokens[i + 1]}")
            vec[idx] += sign
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0.0:
            vec = [round(x / norm, 6) for x in vec]
        return vec


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    na = math.sqrt(sum(a * a for a in vec_a))
    nb = math.sqrt(sum(b * b for b in vec_b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


# ---------------------------------------------------------------------------
# Text Cleaning & Code Extraction
# ---------------------------------------------------------------------------


def strip_think_tags(text: str) -> str:
    """Remove `<think>...</think>` reasoning blocks cleanly."""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    if "<think>" in cleaned.lower():
        cleaned = _UNCLOSED_THINK_RE.sub("", cleaned)
    return cleaned.strip()


def extract_python_code(text: str) -> str:
    """Extract the most likely Python code payload from an LLM response."""
    cleaned = strip_think_tags(text)
    blocks = [m.group(1).strip() for m in _CODE_BLOCK_RE.finditer(cleaned) if m.group(1).strip()]
    if blocks:
        valid_blocks: list[str] = []
        for blk in blocks:
            try:
                ast.parse(blk)
                valid_blocks.append(blk)
            except SyntaxError:
                continue
        if valid_blocks:
            with_def = [b for b in valid_blocks if "def " in b]
            pool = with_def if with_def else valid_blocks
            return max(pool, key=len)
        return max(blocks, key=len)

    unclosed = re.sub(
        r"^.*?```(?:python|py)?\s*\n", "", cleaned, count=1, flags=re.DOTALL | re.IGNORECASE
    )
    if unclosed != cleaned:
        cleaned = unclosed.replace("```", "").strip()

    try:
        ast.parse(cleaned)
        return cleaned
    except SyntaxError:
        pass

    lines = cleaned.splitlines()
    for idx, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith(("def ", "import ", "from ")):
            return "\n".join(lines[idx:]).strip()
    return cleaned


def default_no_think() -> bool:
    """Read `POD_NO_THINK` env var (defaults to True for Qwen3 `/no_think`)."""
    raw = os.environ.get("POD_NO_THINK", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


# ---------------------------------------------------------------------------
# OpenAI-Compatible Local vLLM Client + Deterministic MockPodClient
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GenerationResult:
    """Structured result of a single local vLLM (or mock) generation call."""

    model: str
    raw_text: str
    cleaned_text: str
    extracted_code: str
    prompt_tokens: int
    completion_tokens: int
    latency_s: float
    finish_reason: str = "stop"
    raw_finish_reason: str | None = None
    raw_prompt_tokens: int | None = None
    raw_completion_tokens: int | None = None
    usage_source: str = "estimated"
    reasoning_tokens: int | None = None

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class PodLLMClient(Protocol):
    """Protocol satisfied by VLLMClient and MockPodClient."""

    def generate(
        self,
        *,
        prompt: str,
        model: str | None = None,
        system: str = "",
        temperature: float = 0.0,
        seed: int = 42,
        max_tokens: int = 1536,
        no_think: bool | None = None,
        timeout: float = 300.0,
    ) -> GenerationResult: ...


class VLLMClient:
    """Zero-dependency OpenAI-compatible HTTP client restricted strictly to local loopback vLLM."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        port: int | None = None,
        default_model: str | None = None,
        no_think: bool | None = None,
        timeout: float = 300.0,
        max_retries: int = 4,
    ) -> None:
        if base_url is None:
            p = port if port is not None else int(os.environ.get("PORT", "8766"))
            base_url = os.environ.get("LAB_PROXY_URL", f"http://127.0.0.1:{p}")
        normalized = base_url.rstrip("/")
        if not (
            normalized.startswith("http://127.0.0.1:")
            or normalized.startswith("http://localhost:")
            or normalized in ("http://127.0.0.1", "http://localhost")
        ):
            raise ValueError(
                f"VLLMClient is restricted strictly to local loopback URLs; got {base_url!r}"
            )
        self.base_url = normalized
        self.default_model = default_model or os.environ.get("SERVED_NAME", "qwen3-rsi")
        self.no_think = default_no_think() if no_think is None else bool(no_think)
        self.timeout = timeout
        self.max_retries = max_retries

    def list_models(self, timeout: float = 10.0) -> list[str]:
        req = urllib.request.Request(
            f"{self.base_url}/v1/models",
            headers={"Authorization": "Bearer local-proxy-no-key"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return [str(m.get("id", "")) for m in body.get("data", []) if isinstance(m, dict)]

    def generate(
        self,
        *,
        prompt: str,
        model: str | None = None,
        system: str = "",
        temperature: float = 0.0,
        seed: int = 42,
        max_tokens: int = 1536,
        no_think: bool | None = None,
        timeout: float | None = None,
    ) -> GenerationResult:
        use_model = model or self.default_model
        use_no_think = self.no_think if no_think is None else bool(no_think)
        use_timeout = self.timeout if timeout is None else timeout

        messages: list[dict[str, str]] = []
        if system:
            sys_content = f"{system}\n/no_think" if use_no_think else system
            messages.append({"role": "system", "content": sys_content})
        elif use_no_think:
            messages.append({"role": "system", "content": "/no_think"})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": use_model,
            "messages": messages,
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
            "seed": int(seed),
        }

        data = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": "Bearer local-proxy-no-key",
        }
        url = f"{self.base_url}/v1/chat/completions"

        t0 = time.perf_counter()
        last_err: str = ""
        body: dict[str, Any] | None = None
        for attempt in range(self.max_retries):
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=use_timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                err_txt = exc.read().decode("utf-8", errors="replace")[:300]
                last_err = f"HTTP {exc.code}: {err_txt}"
                if exc.code == 400 and "seed" in payload and "seed" in err_txt.lower():
                    raise RuntimeError("Server rejected the requested decoding seed") from exc
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                last_err = str(exc)
            time.sleep(min(10.0, 2.0 * (attempt + 1)))

        if body is None:
            raise RuntimeError(f"vLLM call failed on {self.base_url} ({use_model}): {last_err}")

        elapsed = time.perf_counter() - t0
        if body.get("model") != use_model:
            raise RuntimeError("Response model identity differs from requested model")
        choices = body.get("choices") or [{}]
        choice0 = choices[0] if isinstance(choices[0], dict) else {}
        msg = choice0.get("message") or {}
        raw_text = str(msg.get("content") or "")
        # Preserve raw server finish_reason BEFORE applying any legacy default.
        raw_fr_val = choice0.get("finish_reason")
        raw_finish_reason: str | None = str(raw_fr_val) if isinstance(raw_fr_val, str) and raw_fr_val else None
        finish_reason = raw_finish_reason if raw_finish_reason is not None else "stop"

        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        raw_pt_val = usage.get("prompt_tokens")
        raw_ct_val = usage.get("completion_tokens")
        raw_prompt_tokens: int | None = raw_pt_val if type(raw_pt_val) is int else None
        raw_completion_tokens: int | None = raw_ct_val if type(raw_ct_val) is int else None
        if raw_prompt_tokens is not None and raw_completion_tokens is not None:
            usage_source = "server"
            prompt_tokens = raw_prompt_tokens
            completion_tokens = raw_completion_tokens
        else:
            usage_source = "unknown"
            prompt_tokens = raw_prompt_tokens if raw_prompt_tokens is not None else max(1, len(prompt) // 4)
            completion_tokens = (
                raw_completion_tokens if raw_completion_tokens is not None else max(1, len(raw_text) // 4)
            )

        details = usage.get("completion_tokens_details")
        raw_reason_val = (
            details.get("reasoning_tokens")
            if isinstance(details, dict) and "reasoning_tokens" in details
            else usage.get("reasoning_tokens")
        )
        reasoning_tokens: int | None = raw_reason_val if type(raw_reason_val) is int else None

        cleaned = strip_think_tags(raw_text)
        extracted = extract_python_code(raw_text)
        return GenerationResult(
            model=use_model,
            raw_text=raw_text,
            cleaned_text=cleaned,
            extracted_code=extracted,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_s=max(1e-6, round(elapsed, 6)),
            finish_reason=finish_reason,
            raw_finish_reason=raw_finish_reason,
            raw_prompt_tokens=raw_prompt_tokens,
            raw_completion_tokens=raw_completion_tokens,
            usage_source=usage_source,
            reasoning_tokens=reasoning_tokens,
        )


def _make_buggy_stub(task: BenchmarkTask, variant: int = 0) -> str:
    """Create a deterministic buggy implementation for offline `--mock` verification."""
    fn = task.function_name
    if variant == 0:
        # Crashes / fails public examples cleanly
        return f"def {fn}(*args, **kwargs):\n    return {{}}\n"
    if variant == 1:
        # Mutates list/dict input in-place and returns wrong answer (tests non-mutation detector)
        return (
            f"def {fn}(*args, **kwargs):\n"
            "    for a in args:\n"
            "        if isinstance(a, list) and a:\n"
            "            a.append(None)\n"
            "        elif isinstance(a, dict):\n"
            "            a['__mutated__'] = True\n"
            "    return None\n"
        )
    # Syntax error variant (tests syntax + clean-slate pivot)
    return f"def {fn}(*args:\n    return None\n"


class MockPodClient:
    """Deterministic zero-GPU mock client for CPU verification of R1, R2, R3."""

    def __init__(self, tasks: tuple[BenchmarkTask, ...] | list[BenchmarkTask] | None = None) -> None:
        base_test = list(TEST_100) if TEST_100 else list(TEST_30)
        all_tasks = list(tasks) if tasks is not None else base_test + list(TRAIN_30)
        self._by_fn: dict[str, BenchmarkTask] = {t.function_name: t for t in all_tasks}
        self._idx_by_fn: dict[str, int] = {t.function_name: i for i, t in enumerate(all_tasks)}
        self.calls: list[dict[str, Any]] = []

    def _find_task(self, prompt: str) -> BenchmarkTask | None:
        m = re.search(r"function\s+`([a-zA-Z_][a-zA-Z0-9_]*)`", prompt)
        if m and m.group(1) in self._by_fn:
            return self._by_fn[m.group(1)]
        for fn, task in self._by_fn.items():
            if f"`{fn}`" in prompt or f"def {fn}(" in prompt or f"{fn}(" in prompt:
                return task
        return None

    def generate(
        self,
        *,
        prompt: str,
        model: str | None = None,
        system: str = "",
        temperature: float = 0.0,
        seed: int = 42,
        max_tokens: int = 1536,
        no_think: bool | None = None,
        timeout: float = 300.0,
    ) -> GenerationResult:
        use_model = model or "mock-pod-27b"
        self.calls.append(
            {
                "model": use_model,
                "temperature": temperature,
                "seed": seed,
                "max_tokens": max_tokens,
                "no_think": no_think,
            }
        )

        # Level-2 verifier synthesis prompt detection
        if "SYNTHESIZE_LEVEL2_CHECKERS" in prompt or "def check(" in prompt:
            raw_text = (
                "```python\n"
                "def check_non_empty_return(code, task_meta, pub_ok, non_mut, idemp, ag_ok):\n"
                "    return bool(non_mut and idemp)\n"
                "```\n"
            )
            return GenerationResult(
                model=use_model,
                raw_text=raw_text,
                cleaned_text=raw_text,
                extracted_code=extract_python_code(raw_text),
                prompt_tokens=max(20, len(prompt) // 4),
                completion_tokens=max(10, len(raw_text) // 4),
                latency_s=0.001,
            )

        task = self._find_task(prompt)
        if task is None:
            raw = "```python\ndef placeholder(*args, **kwargs):\n    return None\n```"
            return GenerationResult(
                model=use_model,
                raw_text=raw,
                cleaned_text=raw,
                extracted_code=extract_python_code(raw),
                prompt_tokens=20,
                completion_tokens=10,
                latency_s=0.001,
            )

        t_idx = self._idx_by_fn[task.function_name]
        is_repair = ("CLEAN-SLATE" in prompt) or ("TARGETED DIAGNOSTIC REPAIR" in prompt)
        is_prose = "Engineering Guardrails (guardrails.md)" in prompt or "Engineering Guardrails" in system
        is_task_agnostic_repair = "TASK-AGNOSTIC" in prompt

        # Deterministic generation-aware competence curve for Self-HPO R2 testing
        low_m = use_model.lower()
        gen_bonus = 0
        if "unsound" in low_m:
            gen_bonus = -2
        elif "gen3" in low_m:
            gen_bonus = 6
        elif "gen2" in low_m:
            gen_bonus = 4
        elif "gen1" in low_m:
            gen_bonus = 2

        # Base deterministic pattern across task indices mod 10:
        #   mod in {0,1,2,3}: solved 1-shot by Gen 0 (40% baseline)
        #   mod in {4,5}: solved by Gen 1 (60%) or by repair / sampling
        #   mod in {6,7}: solved by Gen 2 (80%) or by clean-slate repair
        #   mod in {8}: solved by Gen 3 (90%) or repair_2
        #   mod in {9}: hard task, only solved on specific clean-slate seed
        slot = t_idx % 10
        solve = False
        if "unsound" in low_m:
            solve = slot in (0, 1, 2)
        elif is_task_agnostic_repair:
            # Task-agnostic repair lacks public expected-output feedback -> only solves easy slots
            solve = slot in (0, 1, 2, 3)
        elif is_repair:
            # Sound repair recovers slots 4..8 reliably (and 9 on second repair / clean-slate)
            if "CLEAN-SLATE" in prompt:
                solve = slot <= 8 or (seed % 2 == 1)
            else:
                solve = slot <= 7
        else:
            threshold = 3 + gen_bonus
            if is_prose and gen_bonus == 0:
                threshold = 3  # Prose guardrails ~equal to plain on mock
            if temperature >= 0.4:
                # Diverse sampling solves a slightly wider set on certain seeds
                if slot <= threshold:
                    solve = True
                elif slot <= threshold + 2 and (seed + t_idx) % 2 == 0:
                    solve = True
            else:
                solve = slot <= threshold

        if solve:
            code = task.reference_solution
        else:
            variant = 1 if (slot in (5, 7) and not is_repair) else (2 if slot == 9 and seed % 3 == 0 else 0)
            code = _make_buggy_stub(task, variant=variant)

        raw = f"```python\n{code}\n```"
        return GenerationResult(
            model=use_model,
            raw_text=raw,
            cleaned_text=raw,
            extracted_code=extract_python_code(raw),
            prompt_tokens=max(40, len(prompt) // 4),
            completion_tokens=max(20, len(raw) // 4),
            latency_s=0.001,
        )


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SoundCheckResult:
    """Outcome of 100%-sound executable verification on a single candidate."""

    syntax_ok: bool
    forbid_eval_ok: bool
    func_defined: bool
    public_passed_count: int
    public_total_count: int
    public_all_passed: bool
    non_mutation_ok: bool
    idempotency_ok: bool
    calls_observed: int
    timed_out: bool
    global_error: str
    public_results: tuple[dict[str, Any], ...]
    non_mutation_errors: tuple[str, ...]
    idempotency_errors: tuple[str, ...]

    @property
    def all_sound_passed(self) -> bool:
        return (
            self.syntax_ok
            and self.forbid_eval_ok
            and self.func_defined
            and not self.timed_out
            and self.public_all_passed
            and self.non_mutation_ok
            and self.idempotency_ok
            and self.calls_observed >= 1
        )

    @property
    def sound_checks_passed_count(self) -> int:
        return (
            int(self.syntax_ok)
            + int(self.forbid_eval_ok)
            + int(self.func_defined)
            + self.public_passed_count
            + int(self.non_mutation_ok and self.calls_observed >= 1)
            + int(self.idempotency_ok and self.calls_observed >= 1)
        )

    def ranking_key(self) -> tuple[int, int, int, int, int]:
        return (
            1 if self.all_sound_passed else 0,
            1 if self.public_all_passed else 0,
            self.public_passed_count,
            self.sound_checks_passed_count,
            1 if (self.syntax_ok and self.forbid_eval_ok and self.func_defined) else 0,
        )


@dataclass(frozen=True)
class TaskAgnosticCheckResult:
    """Outcome of purely task-agnostic checks on unlabelled smoke inputs (NO public assertions)."""

    syntax_ok: bool
    forbid_eval_ok: bool
    func_defined: bool
    smoke_exec_ok: bool
    non_mutation_ok: bool
    idempotency_ok: bool
    no_nonfinite_outputs: bool
    calls_observed: int
    timed_out: bool
    global_error: str
    smoke_errors: tuple[str, ...]
    non_mutation_errors: tuple[str, ...]
    idempotency_errors: tuple[str, ...]
    nonfinite_errors: tuple[str, ...]

    @property
    def all_task_agnostic_passed(self) -> bool:
        return (
            self.syntax_ok
            and self.forbid_eval_ok
            and self.func_defined
            and not self.timed_out
            and self.smoke_exec_ok
            and self.non_mutation_ok
            and self.idempotency_ok
            and self.no_nonfinite_outputs
            and self.calls_observed >= 1
        )

    @property
    def task_agnostic_checks_passed_count(self) -> int:
        active = self.calls_observed >= 1 and self.smoke_exec_ok
        return (
            int(self.syntax_ok)
            + int(self.forbid_eval_ok)
            + int(self.func_defined)
            + int(active)
            + int(active and self.non_mutation_ok)
            + int(active and self.idempotency_ok)
            + int(active and self.no_nonfinite_outputs)
        )

    def ranking_key(self) -> tuple[int, int, int, int, int]:
        return (
            1 if self.all_task_agnostic_passed else 0,
            self.task_agnostic_checks_passed_count,
            1 if (self.smoke_exec_ok and self.calls_observed >= 1) else 0,
            1 if (self.syntax_ok and self.forbid_eval_ok and self.func_defined) else 0,
            0,
        )

    def to_consensus_adapter(self) -> TaskAgnosticSoundAdapter:
        return TaskAgnosticSoundAdapter(
            syntax_ok=self.syntax_ok,
            forbid_eval_ok=self.forbid_eval_ok,
            func_defined=self.func_defined,
            public_passed_count=0,
            public_total_count=0,
            public_all_passed=False,
            non_mutation_ok=self.non_mutation_ok,
            idempotency_ok=self.idempotency_ok,
            calls_observed=self.calls_observed,
            timed_out=self.timed_out,
            global_error=self.global_error,
            public_results=(),
            non_mutation_errors=self.non_mutation_errors,
            idempotency_errors=self.idempotency_errors,
            task_agnostic=self,
        )


@dataclass(frozen=True)
class TaskAgnosticSoundAdapter(SoundCheckResult):
    """Adapts TaskAgnosticCheckResult for MBR selection without public-example grading."""

    task_agnostic: TaskAgnosticCheckResult | None = None

    @property
    def all_sound_passed(self) -> bool:
        assert self.task_agnostic is not None
        return self.task_agnostic.all_task_agnostic_passed

    def ranking_key(self) -> tuple[int, int, int, int, int]:
        assert self.task_agnostic is not None
        return self.task_agnostic.ranking_key()


@dataclass
class CandidateRecord:
    """One generated candidate and its verification outcome."""

    candidate_idx: int
    origin: str
    code: str
    sound_eval: SoundCheckResult
    prompt_tokens: int
    completion_tokens: int
    wall_time_s: float
    failure_trace: str = ""
    repair_cos_sim: float | None = None
    clean_slate_pivot: bool = False


@dataclass
class ArmRunResult:
    """Complete execution telemetry for one (arm, task) evaluation."""

    arm_name: str
    model: str
    task_id: str
    category: str
    final_code: str
    prompt_tokens: int
    completion_tokens: int
    wall_time_s: float
    llm_calls: int
    public_passed: bool
    public_pass_fraction: float
    hidden_passed: bool
    hidden_pass_fraction: float
    hidden_passed_count: int
    hidden_total_count: int
    syntax_ok: bool
    timed_out: bool
    pool_oracle_passed: bool = False
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


# ---------------------------------------------------------------------------
# Subprocess 1: 100%-Sound Executable Checker
# ---------------------------------------------------------------------------

_SOUND_CHECK_RUNNER = r'''
import ast
import copy
import json
import math
import sys
import traceback

code_path = sys.argv[1]
tests_path = sys.argv[2]
func_name = sys.argv[3]
forbid_eval = sys.argv[4] == "1"

with open(code_path, "r", encoding="utf-8") as f:
    source = f.read()
with open(tests_path, "r", encoding="utf-8") as f:
    assertions = json.load(f)


def _nan_safe_equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return True
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if (isinstance(a, float) and math.isnan(a)) or (isinstance(b, float) and math.isnan(b)):
            return False
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_nan_safe_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_nan_safe_equal(a[k], b[k]) for k in a)
    if isinstance(a, set):
        return a == b
    return a == b


out = {
    "syntax_ok": True,
    "forbid_eval_ok": True,
    "func_defined": False,
    "non_mutation_ok": True,
    "idempotency_ok": True,
    "calls_observed": 0,
    "global_error": "",
    "public_results": [],
    "non_mutation_errors": [],
    "idempotency_errors": [],
}

try:
    tree = ast.parse(source)
except SyntaxError as exc:
    err = f"SyntaxError (line {exc.lineno}): {exc.msg}"
    out["syntax_ok"] = False
    out["global_error"] = err
    for idx in range(len(assertions)):
        out["public_results"].append({"index": idx, "passed": False, "error": err, "line": exc.lineno})
    print(json.dumps(out))
    sys.exit(0)

if forbid_eval:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in ("eval", "exec", "compile"):
                out["forbid_eval_ok"] = False
                out["global_error"] = f"Forbidden builtin call: {node.func.id}()"
                for idx in range(len(assertions)):
                    out["public_results"].append(
                        {"index": idx, "passed": False, "error": out["global_error"], "line": node.lineno}
                    )
                print(json.dumps(out))
                sys.exit(0)

base_ns = {}
try:
    exec(compile(tree, "<candidate>", "exec"), base_ns, base_ns)
except Exception:
    err = traceback.format_exc(limit=4).strip()
    out["global_error"] = err
    for idx in range(len(assertions)):
        out["public_results"].append({"index": idx, "passed": False, "error": err, "line": None})
    print(json.dumps(out))
    sys.exit(0)

target_fn = base_ns.get(func_name)
if not callable(target_fn):
    err = f"Function `{func_name}` not defined or not callable"
    out["global_error"] = err
    for idx in range(len(assertions)):
        out["public_results"].append({"index": idx, "passed": False, "error": err, "line": None})
    print(json.dumps(out))
    sys.exit(0)

out["func_defined"] = True

state = {
    "in_call": False,
    "calls": 0,
    "non_mutation_ok": True,
    "idempotency_ok": True,
    "non_mutation_errors": [],
    "idempotency_errors": [],
}


def _sound_proxy(*args, **kwargs):
    if state["in_call"]:
        return target_fn(*args, **kwargs)
    state["in_call"] = True
    try:
        state["calls"] += 1
        call_num = state["calls"]
        orig_args = copy.deepcopy(args)
        orig_kwargs = copy.deepcopy(kwargs)
        res1 = target_fn(*args, **kwargs)
        if not _nan_safe_equal(args, orig_args) or not _nan_safe_equal(kwargs, orig_kwargs):
            state["non_mutation_ok"] = False
            state["non_mutation_errors"].append(
                f"Call #{call_num}: caller input arguments were mutated in-place"
            )
        try:
            res2 = target_fn(*copy.deepcopy(orig_args), **copy.deepcopy(orig_kwargs))
            if not _nan_safe_equal(res1, res2):
                state["idempotency_ok"] = False
                state["idempotency_errors"].append(
                    f"Call #{call_num}: non-idempotent output across identical calls "
                    f"(first={repr(res1)[:160]} vs second={repr(res2)[:160]})"
                )
        except Exception as exc2:
            state["idempotency_ok"] = False
            state["idempotency_errors"].append(
                f"Call #{call_num}: second identical call raised {type(exc2).__name__}: {exc2}"
            )
        return res1
    finally:
        state["in_call"] = False


for idx, stmt in enumerate(assertions):
    ns = dict(base_ns)
    ns[func_name] = _sound_proxy
    try:
        exec(compile(stmt, f"<public_{idx}>", "exec"), ns, ns)
        out["public_results"].append({"index": idx, "passed": True, "error": "", "line": None})
    except AssertionError as exc:
        tb = exc.__traceback__
        deep_tb = tb
        while deep_tb and deep_tb.tb_next:
            deep_tb = deep_tb.tb_next
        frame_locals = dict(deep_tb.tb_frame.f_locals) if deep_tb else {}
        fail_lineno = deep_tb.tb_lineno if deep_tb else None
        stmt_lines = stmt.splitlines()
        failing_line = (
            stmt_lines[fail_lineno - 1].strip()
            if (fail_lineno and 1 <= fail_lineno <= len(stmt_lines))
            else ""
        )
        detail_parts = []
        if failing_line:
            detail_parts.append(f"failed_assert=`{failing_line}`")
            try:
                atree = ast.parse(failing_line)
                if (
                    atree.body
                    and isinstance(atree.body[0], ast.Assert)
                    and isinstance(atree.body[0].test, ast.Compare)
                ):
                    cmp_node = atree.body[0].test
                    eval_env = dict(ns)
                    eval_env[func_name] = target_fn
                    eval_env.update(frame_locals)
                    lhs_val = eval(compile(ast.Expression(cmp_node.left), "<lhs>", "eval"), eval_env, eval_env)
                    rhs_val = eval(
                        compile(ast.Expression(cmp_node.comparators[0]), "<rhs>", "eval"),
                        eval_env,
                        eval_env,
                    )
                    detail_parts.append(f"ACTUAL={repr(lhs_val)[:320]}")
                    detail_parts.append(f"EXPECTED={repr(rhs_val)[:320]}")
            except Exception:
                pass
        if len(detail_parts) <= 1:
            preview = {}
            for k, v in frame_locals.items():
                if k not in base_ns and not k.startswith("__") and not callable(v):
                    try:
                        preview[k] = repr(v)[:240]
                    except Exception:
                        pass
            if preview:
                detail_parts.append(f"locals={preview}")
        msg = "AssertionError"
        if str(exc):
            msg += f" ({exc})"
        if detail_parts:
            msg += " | " + " ; ".join(detail_parts)
        out["public_results"].append({"index": idx, "passed": False, "error": msg, "line": None})
    except Exception as exc:
        tb_list = traceback.extract_tb(exc.__traceback__)
        cand_line = None
        for fr in reversed(tb_list):
            if fr.filename == "<candidate>":
                cand_line = fr.lineno
                break
        tb = traceback.format_exc(limit=4).strip()
        out["public_results"].append({"index": idx, "passed": False, "error": tb[-450:], "line": cand_line})

out["calls_observed"] = state["calls"]
out["non_mutation_ok"] = state["non_mutation_ok"]
out["idempotency_ok"] = state["idempotency_ok"]
out["non_mutation_errors"] = state["non_mutation_errors"][:3]
out["idempotency_errors"] = state["idempotency_errors"][:3]

print(json.dumps(out))
'''


def run_sound_checks(
    code: str,
    task: BenchmarkTask,
    *,
    timeout_s: float = 5.0,
) -> SoundCheckResult:
    """Execute ONLY 100%-sound checks on candidate code in an isolated `python -I` subprocess."""
    pub_list = list(task.public_examples)
    if not code.strip():
        return SoundCheckResult(
            syntax_ok=False,
            forbid_eval_ok=True,
            func_defined=False,
            public_passed_count=0,
            public_total_count=len(pub_list),
            public_all_passed=False,
            non_mutation_ok=False,
            idempotency_ok=False,
            calls_observed=0,
            timed_out=False,
            global_error="Empty code",
            public_results=tuple(
                {"index": i, "passed": False, "error": "Empty code", "line": None}
                for i in range(len(pub_list))
            ),
            non_mutation_errors=(),
            idempotency_errors=(),
        )

    try:
        ast.parse(code)
    except SyntaxError as exc:
        err = f"SyntaxError (line {exc.lineno}): {exc.msg}"
        return SoundCheckResult(
            syntax_ok=False,
            forbid_eval_ok=True,
            func_defined=False,
            public_passed_count=0,
            public_total_count=len(pub_list),
            public_all_passed=False,
            non_mutation_ok=False,
            idempotency_ok=False,
            calls_observed=0,
            timed_out=False,
            global_error=err,
            public_results=tuple(
                {"index": i, "passed": False, "error": err, "line": exc.lineno}
                for i in range(len(pub_list))
            ),
            non_mutation_errors=(),
            idempotency_errors=(),
        )

    with tempfile.TemporaryDirectory(prefix="gpu_rsi_sound_") as tmpdir:
        tmp = Path(tmpdir)
        rf = tmp / "sound_runner.py"
        cf = tmp / "candidate.py"
        tf = tmp / "public_tests.json"
        rf.write_text(_SOUND_CHECK_RUNNER, encoding="utf-8")
        cf.write_text(code, encoding="utf-8")
        tf.write_text(json.dumps(pub_list), encoding="utf-8")
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(rf),
                    str(cf),
                    str(tf),
                    task.function_name,
                    "1" if task.forbid_eval else "0",
                ],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            err = f"TimeoutExpired: execution exceeded {timeout_s}s"
            return SoundCheckResult(
                syntax_ok=True,
                forbid_eval_ok=True,
                func_defined=False,
                public_passed_count=0,
                public_total_count=len(pub_list),
                public_all_passed=False,
                non_mutation_ok=False,
                idempotency_ok=False,
                calls_observed=0,
                timed_out=True,
                global_error=err,
                public_results=tuple(
                    {"index": i, "passed": False, "error": err, "line": None}
                    for i in range(len(pub_list))
                ),
                non_mutation_errors=(),
                idempotency_errors=(),
            )

        stdout = proc.stdout.strip()
        if not stdout:
            err = proc.stderr.strip() or f"Subprocess exited with code {proc.returncode}"
            return SoundCheckResult(
                syntax_ok=True,
                forbid_eval_ok=True,
                func_defined=False,
                public_passed_count=0,
                public_total_count=len(pub_list),
                public_all_passed=False,
                non_mutation_ok=False,
                idempotency_ok=False,
                calls_observed=0,
                timed_out=False,
                global_error=err,
                public_results=tuple(
                    {"index": i, "passed": False, "error": err, "line": None}
                    for i in range(len(pub_list))
                ),
                non_mutation_errors=(),
                idempotency_errors=(),
            )

        try:
            payload = json.loads(stdout.splitlines()[-1])
        except json.JSONDecodeError:
            err = f"Invalid runner output: {stdout[-250:]}"
            return SoundCheckResult(
                syntax_ok=True,
                forbid_eval_ok=True,
                func_defined=False,
                public_passed_count=0,
                public_total_count=len(pub_list),
                public_all_passed=False,
                non_mutation_ok=False,
                idempotency_ok=False,
                calls_observed=0,
                timed_out=False,
                global_error=err,
                public_results=tuple(
                    {"index": i, "passed": False, "error": err, "line": None}
                    for i in range(len(pub_list))
                ),
                non_mutation_errors=(),
                idempotency_errors=(),
            )

        pub_results = tuple(payload.get("public_results", []))
        pub_passed_cnt = sum(1 for r in pub_results if r.get("passed"))
        pub_all = len(pub_list) > 0 and pub_passed_cnt == len(pub_list)

        return SoundCheckResult(
            syntax_ok=bool(payload.get("syntax_ok", False)),
            forbid_eval_ok=bool(payload.get("forbid_eval_ok", True)),
            func_defined=bool(payload.get("func_defined", False)),
            public_passed_count=pub_passed_cnt,
            public_total_count=len(pub_list),
            public_all_passed=pub_all,
            non_mutation_ok=bool(payload.get("non_mutation_ok", False)),
            idempotency_ok=bool(payload.get("idempotency_ok", False)),
            calls_observed=int(payload.get("calls_observed", 0)),
            timed_out=False,
            global_error=str(payload.get("global_error", "")),
            public_results=pub_results,
            non_mutation_errors=tuple(payload.get("non_mutation_errors", [])),
            idempotency_errors=tuple(payload.get("idempotency_errors", [])),
        )


# ---------------------------------------------------------------------------
# Subprocess 2: Task-Agnostic Checker (NO Public Assertion Grading)
# ---------------------------------------------------------------------------

_TASK_AGNOSTIC_CHECK_RUNNER = r'''
import ast
import copy
import json
import math
import sys
import traceback

code_path = sys.argv[1]
examples_path = sys.argv[2]
func_name = sys.argv[3]
forbid_eval = sys.argv[4] == "1"

with open(code_path, "r", encoding="utf-8") as f:
    source = f.read()
with open(examples_path, "r", encoding="utf-8") as f:
    example_snippets = json.load(f)


def _nan_safe_equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return True
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if (isinstance(a, float) and math.isnan(a)) or (isinstance(b, float) and math.isnan(b)):
            return False
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_nan_safe_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_nan_safe_equal(a[k], b[k]) for k in a)
    if isinstance(a, set):
        return a == b
    return a == b


def _has_nonfinite(val, seen=None, depth=0):
    if depth > 64:
        return False
    if seen is None:
        seen = set()
    if isinstance(val, float):
        return math.isnan(val) or math.isinf(val)
    if isinstance(val, complex):
        return math.isnan(val.real) or math.isinf(val.real) or math.isnan(val.imag) or math.isinf(val.imag)
    if isinstance(val, (list, tuple, set, dict)):
        oid = id(val)
        if oid in seen:
            return False
        seen.add(oid)
        if isinstance(val, dict):
            return any(_has_nonfinite(k, seen, depth + 1) or _has_nonfinite(v, seen, depth + 1) for k, v in val.items())
        return any(_has_nonfinite(x, seen, depth + 1) for x in val)
    return False


out = {
    "syntax_ok": True,
    "forbid_eval_ok": True,
    "func_defined": False,
    "smoke_exec_ok": False,
    "non_mutation_ok": True,
    "idempotency_ok": True,
    "no_nonfinite_outputs": True,
    "calls_observed": 0,
    "global_error": "",
    "smoke_errors": [],
    "non_mutation_errors": [],
    "idempotency_errors": [],
    "nonfinite_errors": [],
}

try:
    tree = ast.parse(source)
except SyntaxError as exc:
    out["syntax_ok"] = False
    out["global_error"] = f"SyntaxError (line {exc.lineno}): {exc.msg}"
    print(json.dumps(out))
    sys.exit(0)

if forbid_eval:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in ("eval", "exec", "compile"):
                out["forbid_eval_ok"] = False
                out["global_error"] = f"Forbidden builtin call: {node.func.id}()"
                print(json.dumps(out))
                sys.exit(0)

base_ns = {}
try:
    exec(compile(tree, "<candidate>", "exec"), base_ns, base_ns)
except Exception:
    out["global_error"] = traceback.format_exc(limit=4).strip()
    print(json.dumps(out))
    sys.exit(0)

target_fn = base_ns.get(func_name)
if not callable(target_fn):
    out["global_error"] = f"Function `{func_name}` not defined or not callable"
    print(json.dumps(out))
    sys.exit(0)

out["func_defined"] = True

captured_calls = []


def _recorder(*args, **kwargs):
    captured_calls.append((copy.deepcopy(args), copy.deepcopy(kwargs)))
    return None


for snippet in example_snippets:
    try:
        stree = ast.parse(snippet)
    except SyntaxError:
        continue
    rec_env = {func_name: _recorder}
    for stmt in stree.body:
        if isinstance(stmt, ast.Assert):
            for node in ast.walk(stmt.test):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == func_name:
                    try:
                        eval(compile(ast.Expression(node), "<smoke_call>", "eval"), rec_env, rec_env)
                    except Exception:
                        pass
        else:
            try:
                exec(compile(ast.Module(body=[stmt], type_ignores=[]), "<smoke_setup>", "exec"), rec_env, rec_env)
            except Exception:
                pass

if not captured_calls:
    out["global_error"] = "No unlabelled smoke inputs captured"
    print(json.dumps(out))
    sys.exit(0)

smoke_ok = True
for idx, (raw_args, raw_kwargs) in enumerate(captured_calls, start=1):
    orig_args = copy.deepcopy(raw_args)
    orig_kwargs = copy.deepcopy(raw_kwargs)
    args1 = copy.deepcopy(raw_args)
    kwargs1 = copy.deepcopy(raw_kwargs)
    try:
        res1 = target_fn(*args1, **kwargs1)
    except Exception as exc:
        smoke_ok = False
        tb = traceback.format_exc(limit=3).strip()
        out["smoke_errors"].append(f"Smoke #{idx} raised {type(exc).__name__}: {exc} | {tb[-220:]}")
        continue

    out["calls_observed"] += 1
    if not _nan_safe_equal(args1, orig_args) or not _nan_safe_equal(kwargs1, orig_kwargs):
        out["non_mutation_ok"] = False
        out["non_mutation_errors"].append(f"Smoke #{idx}: caller input arguments were mutated in-place")
    if _has_nonfinite(res1):
        out["no_nonfinite_outputs"] = False
        out["nonfinite_errors"].append(f"Smoke #{idx}: output contains NaN or Inf")
    try:
        res2 = target_fn(*copy.deepcopy(orig_args), **copy.deepcopy(orig_kwargs))
        if not _nan_safe_equal(res1, res2):
            out["idempotency_ok"] = False
            out["idempotency_errors"].append(f"Smoke #{idx}: non-idempotent output across identical calls")
    except Exception as exc2:
        out["idempotency_ok"] = False
        out["idempotency_errors"].append(f"Smoke #{idx}: second identical call raised {type(exc2).__name__}: {exc2}")

out["smoke_exec_ok"] = smoke_ok and out["calls_observed"] >= 1
out["smoke_errors"] = out["smoke_errors"][:3]
out["non_mutation_errors"] = out["non_mutation_errors"][:3]
out["idempotency_errors"] = out["idempotency_errors"][:3]
out["nonfinite_errors"] = out["nonfinite_errors"][:3]
print(json.dumps(out))
'''


def run_task_agnostic_checks(
    code: str,
    task: BenchmarkTask,
    *,
    timeout_s: float = 5.0,
) -> TaskAgnosticCheckResult:
    """Execute ONLY task-agnostic invariants in `python -I` (ZERO public assertion grading)."""
    if not code.strip():
        return TaskAgnosticCheckResult(
            syntax_ok=False,
            forbid_eval_ok=True,
            func_defined=False,
            smoke_exec_ok=False,
            non_mutation_ok=False,
            idempotency_ok=False,
            no_nonfinite_outputs=False,
            calls_observed=0,
            timed_out=False,
            global_error="Empty code",
            smoke_errors=(),
            non_mutation_errors=(),
            idempotency_errors=(),
            nonfinite_errors=(),
        )

    try:
        ast.parse(code)
    except SyntaxError as exc:
        return TaskAgnosticCheckResult(
            syntax_ok=False,
            forbid_eval_ok=True,
            func_defined=False,
            smoke_exec_ok=False,
            non_mutation_ok=False,
            idempotency_ok=False,
            no_nonfinite_outputs=False,
            calls_observed=0,
            timed_out=False,
            global_error=f"SyntaxError (line {exc.lineno}): {exc.msg}",
            smoke_errors=(),
            non_mutation_errors=(),
            idempotency_errors=(),
            nonfinite_errors=(),
        )

    with tempfile.TemporaryDirectory(prefix="gpu_rsi_agnostic_") as tmpdir:
        tmp = Path(tmpdir)
        rf = tmp / "agnostic_runner.py"
        cf = tmp / "candidate.py"
        ef = tmp / "examples.json"
        rf.write_text(_TASK_AGNOSTIC_CHECK_RUNNER, encoding="utf-8")
        cf.write_text(code, encoding="utf-8")
        ef.write_text(json.dumps(list(task.public_examples)), encoding="utf-8")
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(rf),
                    str(cf),
                    str(ef),
                    task.function_name,
                    "1" if task.forbid_eval else "0",
                ],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return TaskAgnosticCheckResult(
                syntax_ok=True,
                forbid_eval_ok=True,
                func_defined=False,
                smoke_exec_ok=False,
                non_mutation_ok=False,
                idempotency_ok=False,
                no_nonfinite_outputs=False,
                calls_observed=0,
                timed_out=True,
                global_error=f"TimeoutExpired ({timeout_s}s)",
                smoke_errors=(),
                non_mutation_errors=(),
                idempotency_errors=(),
                nonfinite_errors=(),
            )

        stdout = proc.stdout.strip()
        if not stdout:
            return TaskAgnosticCheckResult(
                syntax_ok=True,
                forbid_eval_ok=True,
                func_defined=False,
                smoke_exec_ok=False,
                non_mutation_ok=False,
                idempotency_ok=False,
                no_nonfinite_outputs=False,
                calls_observed=0,
                timed_out=False,
                global_error=proc.stderr.strip() or f"Exit {proc.returncode}",
                smoke_errors=(),
                non_mutation_errors=(),
                idempotency_errors=(),
                nonfinite_errors=(),
            )
        try:
            p = json.loads(stdout.splitlines()[-1])
        except json.JSONDecodeError:
            return TaskAgnosticCheckResult(
                syntax_ok=True,
                forbid_eval_ok=True,
                func_defined=False,
                smoke_exec_ok=False,
                non_mutation_ok=False,
                idempotency_ok=False,
                no_nonfinite_outputs=False,
                calls_observed=0,
                timed_out=False,
                global_error=stdout[-250:],
                smoke_errors=(),
                non_mutation_errors=(),
                idempotency_errors=(),
                nonfinite_errors=(),
            )

        return TaskAgnosticCheckResult(
            syntax_ok=bool(p.get("syntax_ok", False)),
            forbid_eval_ok=bool(p.get("forbid_eval_ok", True)),
            func_defined=bool(p.get("func_defined", False)),
            smoke_exec_ok=bool(p.get("smoke_exec_ok", False)),
            non_mutation_ok=bool(p.get("non_mutation_ok", False)),
            idempotency_ok=bool(p.get("idempotency_ok", False)),
            no_nonfinite_outputs=bool(p.get("no_nonfinite_outputs", False)),
            calls_observed=int(p.get("calls_observed", 0)),
            timed_out=False,
            global_error=str(p.get("global_error", "")),
            smoke_errors=tuple(p.get("smoke_errors", [])),
            non_mutation_errors=tuple(p.get("non_mutation_errors", [])),
            idempotency_errors=tuple(p.get("idempotency_errors", [])),
            nonfinite_errors=tuple(p.get("nonfinite_errors", [])),
        )


# ---------------------------------------------------------------------------
# Strict 0.0%-FN Preflight Gates
# ---------------------------------------------------------------------------


def verify_sound_checks_zero_false_negatives(
    tasks: tuple[BenchmarkTask, ...] | list[BenchmarkTask],
) -> dict[str, Any]:
    """Verify 100.0% pass rate (0.0% FN) of `run_sound_checks` on reference solutions."""
    failures: list[str] = []
    for task in tasks:
        res = run_sound_checks(task.reference_solution, task, timeout_s=5.0)
        if not res.all_sound_passed:
            failures.append(task.task_id)
    total = len(tasks)
    return {
        "total_tasks": total,
        "passed_tasks": total - len(failures),
        "false_negative_count": len(failures),
        "false_negative_rate": round(len(failures) / total, 6) if total else 0.0,
        "all_zero_false_negatives": len(failures) == 0,
        "failed_task_ids": failures,
    }


def verify_task_agnostic_checks_zero_false_negatives(
    tasks: tuple[BenchmarkTask, ...] | list[BenchmarkTask],
) -> dict[str, Any]:
    """Verify 100.0% pass rate (0.0% FN) of `run_task_agnostic_checks` on reference solutions."""
    failures: list[str] = []
    for task in tasks:
        res = run_task_agnostic_checks(task.reference_solution, task, timeout_s=5.0)
        if not res.all_task_agnostic_passed:
            failures.append(task.task_id)
    total = len(tasks)
    return {
        "total_tasks": total,
        "passed_tasks": total - len(failures),
        "false_negative_count": len(failures),
        "false_negative_rate": round(len(failures) / total, 6) if total else 0.0,
        "all_zero_false_negatives": len(failures) == 0,
        "failed_task_ids": failures,
    }


def run_strict_preflight(
    *,
    check_train: bool = True,
    check_test: bool = True,
    test_split: str = "test30",
) -> dict[str, Any]:
    """Enforce zero train/test overlap AND 0.0%-FN soundness on Train-30 + selected test split."""
    overlap = assert_zero_train_test_overlap()
    report: dict[str, Any] = {"splits": overlap, "test_split": test_split}
    if test_split in ("fresh70", "powered100"):
        p100_disj = assert_powered_100_disjointness()
        report["powered_100_disjointness"] = p100_disj
    if check_train:
        tr = verify_sound_checks_zero_false_negatives(TRAIN_30)
        report["train_30_sound_preflight"] = tr
        if not tr["all_zero_false_negatives"]:
            raise RuntimeError(f"TRAIN_30 preflight failed: {tr}")
    if check_test:
        target_tasks = get_test_split(test_split)
        te = verify_sound_checks_zero_false_negatives(target_tasks)
        ag = verify_task_agnostic_checks_zero_false_negatives(target_tasks)
        report["test_sound_preflight"] = te
        report["test_task_agnostic_preflight"] = ag
        # Backwards-compatible aliases
        report["test_30_sound_preflight"] = te
        report["test_30_task_agnostic_preflight"] = ag
        if not (te["all_zero_false_negatives"] and ag["all_zero_false_negatives"]):
            raise RuntimeError(f"{test_split} preflight failed: sound={te}, agnostic={ag}")
    return report


def run_pre_run_base_repeat_mde(
    client: PodLLMClient,
    tasks: list[BenchmarkTask] | tuple[BenchmarkTask, ...],
    *,
    model: str,
    n_tasks_total: int | None = None,
    repeat_tasks: int = 5,
    repeats_per_task: int = 2,
    temperature: float = 0.5,
    max_tokens: int = 1536,
    seeds_per_task: int = 1,
) -> dict[str, Any]:
    """Measure pre-run base repeat noise on a small pilot slice and compute paired MDE via `estimate_paired_mde`."""
    total_n = int(n_tasks_total if n_tasks_total is not None else len(tasks))
    sample_tasks = list(tasks[: max(0, min(int(repeat_tasks), len(tasks)))])
    k_rep = max(2, int(repeats_per_task)) if sample_tasks else 0

    bin_repeats: list[list[float]] = []
    asrt_repeats: list[list[float]] = []
    for task in sample_tasks:
        b_row: list[float] = []
        a_row: list[float] = []
        for r_idx in range(k_rep):
            res = run_plain_arm(
                client,
                task,
                model=model,
                arm_name="mde_base_repeat",
                temperature=temperature,
                seed=101 + r_idx,
                max_tokens=max_tokens,
                eval_hidden=True,
            )
            b_row.append(1.0 if res.hidden_passed else 0.0)
            a_row.append(float(res.hidden_pass_fraction))
        bin_repeats.append(b_row)
        asrt_repeats.append(a_row)

    pass_mde = estimate_paired_mde(
        total_n,
        base_repeat_scores=bin_repeats if sample_tasks else None,
        seeds_per_task=seeds_per_task,
    )
    asrt_mde = estimate_paired_mde(
        total_n,
        base_repeat_scores=asrt_repeats if sample_tasks else None,
        seeds_per_task=seeds_per_task,
    )
    return {
        "n_tasks_total": total_n,
        "seeds_per_task": int(seeds_per_task),
        "repeat_tasks_sampled": len(sample_tasks),
        "repeats_per_task": k_rep,
        "repeat_temperature": float(temperature),
        "pass_at_1_mde": pass_mde,
        "assertion_score_mde": asrt_mde,
        "split_mde_table": compute_split_mde_table(seeds_per_task=seeds_per_task),
    }


# ---------------------------------------------------------------------------
# Subprocess 3: Spec-Derived Perturbation Probes & MBR Execution Consensus
# ---------------------------------------------------------------------------

_PERTURBATION_CONSENSUS_RUNNER = r'''
import ast
import copy
import json
import math
import sys
import traceback

code_path = sys.argv[1]
public_tests_path = sys.argv[2]
func_name = sys.argv[3]
forbid_eval = sys.argv[4] == "1"

with open(code_path, "r", encoding="utf-8") as f:
    source = f.read()
with open(public_tests_path, "r", encoding="utf-8") as f:
    public_snippets = json.load(f)


def _nan_safe_equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return True
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if (isinstance(a, float) and math.isnan(a)) or (isinstance(b, float) and math.isnan(b)):
            return False
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_nan_safe_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_nan_safe_equal(a[k], b[k]) for k in a)
    if isinstance(a, set):
        return a == b
    return a == b


def _canonicalize(val):
    if val is None or isinstance(val, (bool, str, int)):
        return val
    if isinstance(val, float):
        if math.isnan(val):
            return {"__float__": "NaN"}
        if math.isinf(val):
            return {"__float__": "Inf" if val > 0 else "-Inf"}
        if val == 0.0:
            return 0.0
        return round(val, 8)
    if isinstance(val, list):
        return [_canonicalize(x) for x in val]
    if isinstance(val, tuple):
        return {"__tuple__": [_canonicalize(x) for x in val]}
    if isinstance(val, dict):
        return {str(k): _canonicalize(v) for k, v in sorted(val.items(), key=lambda kv: str(kv[0]))}
    if isinstance(val, set):
        return {"__set__": sorted(_canonicalize(x) for x in val)}
    return repr(val)


captured_calls = []


def _recorder(*args, **kwargs):
    captured_calls.append((copy.deepcopy(args), copy.deepcopy(kwargs)))
    return None


for snippet in public_snippets:
    try:
        stree = ast.parse(snippet)
    except SyntaxError:
        continue
    env = {func_name: _recorder}
    for stmt in stree.body:
        try:
            exec(compile(ast.Module(body=[stmt], type_ignores=[]), "<pub_probe>", "exec"), env, env)
        except Exception:
            pass

probes = []


def _add_probe(name, args, kwargs):
    probes.append((name, copy.deepcopy(args), copy.deepcopy(kwargs)))


for c_idx, (c_args, c_kwargs) in enumerate(captured_calls[:3]):
    _add_probe(f"public_orig_{c_idx}", c_args, c_kwargs)

if captured_calls:
    base_args, base_kwargs = captured_calls[0]
    list_indices = [i for i, a in enumerate(base_args) if isinstance(a, list)]
    dict_indices = [i for i, a in enumerate(base_args) if isinstance(a, dict)]

    if list_indices:
        li = list_indices[0]
        primary_list = base_args[li]
        a_empty = list(copy.deepcopy(base_args))
        a_empty[li] = []
        _add_probe("empty_primary_list", tuple(a_empty), base_kwargs)
        if len(primary_list) >= 2:
            a_rev = list(copy.deepcopy(base_args))
            a_rev[li] = list(reversed(a_rev[li]))
            _add_probe("reversed_primary_list", tuple(a_rev), base_kwargs)
            a_first = list(copy.deepcopy(base_args))
            a_first[li] = [a_first[li][0]]
            _add_probe("single_first_item", tuple(a_first), base_kwargs)
            a_last = list(copy.deepcopy(base_args))
            a_last[li] = [a_last[li][-1]]
            _add_probe("single_last_item", tuple(a_last), base_kwargs)
        if len(primary_list) >= 1:
            a_dup = list(copy.deepcopy(base_args))
            a_dup[li] = [copy.deepcopy(a_dup[li][0]), copy.deepcopy(a_dup[li][0])] + a_dup[li][1:]
            _add_probe("duplicate_first_item", tuple(a_dup), base_kwargs)
        if primary_list and isinstance(primary_list[0], dict):
            for key, val in primary_list[0].items():
                if isinstance(val, (int, float)) and not isinstance(val, bool) and not (isinstance(val, float) and math.isnan(val)):
                    a_zero = list(copy.deepcopy(base_args))
                    a_zero[li][0][key] = 0 if isinstance(val, int) else 0.0
                    _add_probe(f"boundary_zero_{key}", tuple(a_zero), base_kwargs)
                    if val != 0:
                        a_neg = list(copy.deepcopy(base_args))
                        a_neg[li][0][key] = -val
                        _add_probe(f"boundary_neg_{key}", tuple(a_neg), base_kwargs)
                    break
        if len(list_indices) >= 2:
            li2 = list_indices[1]
            a_empty2 = list(copy.deepcopy(base_args))
            a_empty2[li2] = []
            _add_probe("empty_second_list", tuple(a_empty2), base_kwargs)
    elif base_args and isinstance(base_args[0], str):
        expr = base_args[0]
        for label, new_expr in [
            ("str_parenthesized", f"({expr})"),
            ("str_negated", f"-({expr})"),
            ("str_empty", ""),
            ("str_whitespace", f"  {expr}  "),
        ]:
            a_str = list(copy.deepcopy(base_args))
            a_str[0] = new_expr
            _add_probe(label, tuple(a_str), base_kwargs)
    elif dict_indices:
        di = dict_indices[0]
        primary_dict = base_args[di]
        a_empty = list(copy.deepcopy(base_args))
        a_empty[di] = {}
        _add_probe("empty_primary_dict", tuple(a_empty), base_kwargs)
        if len(primary_dict) >= 2:
            keys = list(primary_dict.keys())
            a_rev = list(copy.deepcopy(base_args))
            a_rev[di] = {k: primary_dict[k] for k in reversed(keys)}
            _add_probe("reversed_dict_keys", tuple(a_rev), base_kwargs)
            a_one = list(copy.deepcopy(base_args))
            a_one[di] = {keys[0]: copy.deepcopy(primary_dict[keys[0]])}
            _add_probe("single_dict_entry", tuple(a_one), base_kwargs)

probes = probes[:10]

out = {"ok": False, "global_error": "", "probe_results": []}
try:
    tree = ast.parse(source)
    if forbid_eval:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in ("eval", "exec", "compile"):
                    out["global_error"] = f"Forbidden builtin call: {node.func.id}()"
                    print(json.dumps(out))
                    sys.exit(0)
    ns = {}
    exec(compile(tree, "<candidate>", "exec"), ns, ns)
    fn = ns.get(func_name)
    if not callable(fn):
        out["global_error"] = f"Function {func_name} not callable"
        print(json.dumps(out))
        sys.exit(0)
except Exception:
    out["global_error"] = traceback.format_exc(limit=3).strip()
    print(json.dumps(out))
    sys.exit(0)

out["ok"] = True
for name, p_args, p_kwargs in probes:
    try:
        a1 = copy.deepcopy(p_args)
        kw1 = copy.deepcopy(p_kwargs)
        r1 = fn(*a1, **kw1)
        non_mut = _nan_safe_equal(a1, p_args) and _nan_safe_equal(kw1, p_kwargs)
        r2 = fn(*copy.deepcopy(p_args), **copy.deepcopy(p_kwargs))
        idemp = _nan_safe_equal(r1, r2)
        canon = json.dumps(_canonicalize(r1), sort_keys=True)
        out["probe_results"].append(
            {
                "name": name,
                "ok": True,
                "non_mutating": non_mut,
                "idempotent": idemp,
                "canonical_output": canon,
                "error": "",
            }
        )
    except Exception as exc:
        out["probe_results"].append(
            {
                "name": name,
                "ok": False,
                "non_mutating": False,
                "idempotent": False,
                "canonical_output": "",
                "error": f"{type(exc).__name__}: {str(exc)[:180]}",
            }
        )

print(json.dumps(out))
'''


def run_perturbation_probes(
    code: str,
    task: BenchmarkTask,
    *,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Run candidate on generic perturbations derived purely from `task.public_examples`."""
    if not code.strip():
        return {"ok": False, "global_error": "Empty code", "probe_results": []}
    with tempfile.TemporaryDirectory(prefix="gpu_rsi_probe_") as tmpdir:
        tmp = Path(tmpdir)
        rf = tmp / "probe_runner.py"
        cf = tmp / "candidate.py"
        pf = tmp / "public_tests.json"
        rf.write_text(_PERTURBATION_CONSENSUS_RUNNER, encoding="utf-8")
        cf.write_text(code, encoding="utf-8")
        pf.write_text(json.dumps(list(task.public_examples)), encoding="utf-8")
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(rf),
                    str(cf),
                    str(pf),
                    task.function_name,
                    "1" if task.forbid_eval else "0",
                ],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "global_error": f"TimeoutExpired ({timeout_s}s)", "probe_results": []}
        stdout = proc.stdout.strip()
        if not stdout:
            return {"ok": False, "global_error": proc.stderr.strip() or f"Exit {proc.returncode}", "probe_results": []}
        try:
            return json.loads(stdout.splitlines()[-1])
        except json.JSONDecodeError:
            return {"ok": False, "global_error": stdout[-250:], "probe_results": []}


def select_by_execution_consensus(
    candidates: list[CandidateRecord],
    task: BenchmarkTask,
    *,
    timeout_s: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    """Minimum Bayes Risk selection across sound-passing candidates via perturbation consensus."""
    passing = [c for c in candidates if c.sound_eval.all_sound_passed]
    if len(passing) == 1:
        w = passing[0].candidate_idx
        return w, {"mode": "single_sound_pass", "passing_count": 1, "selected_idx": w, "probe_count": 0}
    if len(passing) == 0:
        best = max(candidates, key=lambda c: (c.sound_eval.ranking_key(), -c.candidate_idx))
        return best.candidate_idx, {
            "mode": "fallback_best_sound_score",
            "passing_count": 0,
            "selected_idx": best.candidate_idx,
            "probe_count": 0,
        }

    probes_by_idx: dict[int, list[dict[str, Any]]] = {}
    for c in passing:
        probes_by_idx[c.candidate_idx] = run_perturbation_probes(c.code, task, timeout_s=timeout_s).get(
            "probe_results", []
        )

    probe_names: list[str] = []
    for plist in probes_by_idx.values():
        if len(plist) > len(probe_names):
            probe_names = [p["name"] for p in plist]
    probe_map = {cid: {p["name"]: p for p in plist} for cid, plist in probes_by_idx.items()}

    consensus_scores: dict[int, dict[str, int]] = {}
    for c in passing:
        cid = c.candidate_idx
        agreements = 0
        clean_probes = 0
        non_crash = 0
        for pname in probe_names:
            p_i = probe_map[cid].get(pname)
            if p_i and p_i.get("ok"):
                non_crash += 1
                if p_i.get("non_mutating") and p_i.get("idempotent"):
                    clean_probes += 1
                for other in passing:
                    oid = other.candidate_idx
                    if oid == cid:
                        continue
                    p_j = probe_map[oid].get(pname)
                    if p_j and p_j.get("ok") and p_i.get("canonical_output") == p_j.get("canonical_output"):
                        agreements += 1
        consensus_scores[cid] = {
            "consensus_agreements": agreements,
            "clean_probes": clean_probes,
            "non_crash_probes": non_crash,
        }

    winner = max(
        passing,
        key=lambda c: (
            consensus_scores[c.candidate_idx]["consensus_agreements"],
            consensus_scores[c.candidate_idx]["clean_probes"],
            consensus_scores[c.candidate_idx]["non_crash_probes"],
            -c.candidate_idx,
        ),
    )
    return winner.candidate_idx, {
        "mode": "execution_consensus_mbr",
        "passing_count": len(passing),
        "selected_idx": winner.candidate_idx,
        "probe_count": len(probe_names),
    }


def select_candidate_by_id(
    candidates: list[CandidateRecord],
    selected_id: int,
    *,
    eligible_ids: set[int] | list[int] | tuple[int, ...] | None = None,
) -> CandidateRecord:
    """Resolve a selector's returned original `candidate_idx` safely without positional remapping.

    Prevents the sparse/filtered-list indexing bug (`filtered[selected_id]`) by enforcing
    explicit ID uniqueness, optional eligible-set membership, and exact `candidate_idx` lookup.
    """
    by_id: dict[int, CandidateRecord] = {}
    for cand in candidates:
        if cand.candidate_idx in by_id:
            raise ValueError(f"Duplicate candidate_idx {cand.candidate_idx} in candidate pool")
        by_id[cand.candidate_idx] = cand
    if eligible_ids is not None:
        allowed = set(eligible_ids)
        if selected_id not in allowed:
            raise ValueError(
                f"Selected candidate_idx {selected_id} is not in eligible_ids {sorted(allowed)}"
            )
    if selected_id not in by_id:
        raise ValueError(
            f"Selected candidate_idx {selected_id} not found in candidates {sorted(by_id)}"
        )
    return by_id[selected_id]


# ---------------------------------------------------------------------------
# Prompt Builders & Failure Reports
# ---------------------------------------------------------------------------


def build_base_prompt(task: BenchmarkTask) -> str:
    examples_str = "\n\n".join(task.public_examples)
    return (
        f"Implement the Python function `{task.function_name}` strictly following the specification below.\n\n"
        f"### Specification\n{task.public_spec}\n\n"
        f"### Public Examples (must pass)\n```python\n{examples_str}\n```\n\n"
        "### Output Requirements\n"
        "- Return ONLY a single complete, self-contained Python code block (` ```python ... ``` `) "
        "containing all necessary standard-library imports and the function implementation.\n"
        "- Do NOT include test code or example calls inside the code block."
    )


def build_localized_mask_view(code: str, function_name: str, error_line: int | None) -> str:
    lines = code.splitlines()
    if not lines:
        return "# [MASK: EMPTY CODE — IMPLEMENT FULL FUNCTION]"
    start_idx, end_idx = 0, len(lines) - 1
    if error_line is not None and 1 <= error_line <= len(lines):
        start_idx = max(0, error_line - 6)
        end_idx = min(len(lines) - 1, error_line + 6)
    else:
        try:
            tree = ast.parse(code)
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == function_name:
                    start_idx = max(0, node.lineno - 1)
                    end_idx = min(len(lines) - 1, (node.end_lineno or len(lines)) - 1)
                    break
        except SyntaxError:
            pass
    out: list[str] = []
    for idx, ln in enumerate(lines, start=1):
        if idx - 1 == start_idx:
            out.append("# >>> [MASK START: LOCALIZED REPAIR REGION] <<<")
        if error_line is not None and idx == error_line:
            out.append(f"{ln}  # <--- ERROR ON THIS LINE (line {idx})")
        else:
            out.append(ln)
        if idx - 1 == end_idx:
            out.append("# >>> [MASK END: LOCALIZED REPAIR REGION] <<<")
    return "\n".join(out)


def _build_sound_failure_report(sound_eval: SoundCheckResult, task: BenchmarkTask) -> tuple[str, str, int | None]:
    trace_lines: list[str] = []
    report_parts: list[str] = []
    first_err_line: int | None = None
    if sound_eval.global_error:
        trace_lines.append(f"GLOBAL: {sound_eval.global_error[:240]}")
        report_parts.append(f"GLOBAL EXECUTION ERROR:\n{sound_eval.global_error}")
    pub_fails = [r for r in sound_eval.public_results if not r.get("passed")]
    if pub_fails:
        report_parts.append("PUBLIC EXAMPLE FAILURES (100%-sound ground truth):")
        for r in pub_fails[:2]:
            idx = int(r["index"])
            err = str(r.get("error", ""))
            trace_lines.append(f"PUB_FAIL[{idx}]: {err[:240]}")
            if first_err_line is None and r.get("line"):
                first_err_line = int(r["line"])
            snippet = task.public_examples[idx] if idx < len(task.public_examples) else ""
            report_parts.append(f"  Example #{idx + 1}:\n{snippet}\n  Exact Failure: {err}")
    if not sound_eval.non_mutation_ok and sound_eval.calls_observed > 0:
        msg = "; ".join(sound_eval.non_mutation_errors) or "Mutated caller input arguments in-place"
        trace_lines.append(f"MUTATION_FAIL: {msg[:240]}")
        report_parts.append(f"INPUT IMMUTABILITY VIOLATION:\n  {msg}")
    if not sound_eval.idempotency_ok and sound_eval.calls_observed > 0:
        msg = "; ".join(sound_eval.idempotency_errors) or "Non-deterministic output across repeated calls"
        trace_lines.append(f"IDEMPOTENCY_FAIL: {msg[:240]}")
        report_parts.append(f"IDEMPOTENCY VIOLATION:\n  {msg}")
    return "\n".join(trace_lines), "\n\n".join(report_parts), first_err_line


def _build_task_agnostic_failure_report(ag_eval: TaskAgnosticCheckResult) -> tuple[str, str]:
    trace_lines: list[str] = []
    report_parts: list[str] = []
    if ag_eval.global_error:
        trace_lines.append(f"GLOBAL: {ag_eval.global_error[:240]}")
        report_parts.append(f"GLOBAL EXECUTION ERROR:\n{ag_eval.global_error}")
    if ag_eval.smoke_errors:
        msg = "; ".join(ag_eval.smoke_errors)
        trace_lines.append(f"SMOKE_FAIL: {msg[:240]}")
        report_parts.append(f"SMOKE EXECUTION ERRORS:\n  {msg}")
    if not ag_eval.non_mutation_ok and ag_eval.calls_observed > 0:
        msg = "; ".join(ag_eval.non_mutation_errors) or "Mutated caller input arguments in-place"
        trace_lines.append(f"MUTATION_FAIL: {msg[:240]}")
        report_parts.append(f"INPUT IMMUTABILITY VIOLATION:\n  {msg}")
    if not ag_eval.idempotency_ok and ag_eval.calls_observed > 0:
        msg = "; ".join(ag_eval.idempotency_errors) or "Non-deterministic output"
        trace_lines.append(f"IDEMPOTENCY_FAIL: {msg[:240]}")
        report_parts.append(f"IDEMPOTENCY VIOLATION:\n  {msg}")
    if not ag_eval.no_nonfinite_outputs and ag_eval.calls_observed > 0:
        msg = "; ".join(ag_eval.nonfinite_errors) or "Non-finite NaN/Inf output"
        trace_lines.append(f"NONFINITE_FAIL: {msg[:240]}")
        report_parts.append(f"NON-FINITE OUTPUT VIOLATION:\n  {msg}")
    return "\n".join(trace_lines), "\n\n".join(report_parts)


def finalize_arm_result(
    *,
    arm_name: str,
    model: str,
    task: BenchmarkTask,
    final_code: str,
    prompt_tokens: int,
    completion_tokens: int,
    wall_time_s: float,
    llm_calls: int,
    candidate_codes: list[str] | None = None,
    diagnostics: dict[str, Any] | None = None,
    eval_hidden: bool = True,
) -> ArmRunResult:
    """Evaluate final selected code against public_examples and (if eval_hidden) outer V* hidden_tests."""
    pub = evaluate_code_in_subprocess(
        final_code, task.public_examples, timeout_s=5.0, forbid_eval=task.forbid_eval
    )
    if eval_hidden:
        hid = evaluate_code_in_subprocess(
            final_code, task.hidden_tests, timeout_s=5.0, forbid_eval=task.forbid_eval
        )
        pool_oracle = hid.all_passed
        if not pool_oracle and candidate_codes:
            seen: set[str] = {final_code.strip()}
            for cand_code in candidate_codes:
                norm = cand_code.strip()
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                c_hid = evaluate_code_in_subprocess(
                    cand_code, task.hidden_tests, timeout_s=5.0, forbid_eval=task.forbid_eval
                )
                if c_hid.all_passed:
                    pool_oracle = True
                    break
        hidden_passed = hid.all_passed
        hidden_frac = round(hid.pass_fraction, 4)
        hidden_cnt = hid.passed_count
        hidden_tot = hid.total_count
        syntax_ok = hid.syntax_ok
        timed_out = hid.timed_out
    else:
        pool_oracle = False
        hidden_passed = False
        hidden_frac = 0.0
        hidden_cnt = 0
        hidden_tot = len(task.hidden_tests)
        syntax_ok = pub.syntax_ok
        timed_out = pub.timed_out

    return ArmRunResult(
        arm_name=arm_name,
        model=model,
        task_id=task.task_id,
        category=task.category,
        final_code=final_code,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        wall_time_s=round(wall_time_s, 3),
        llm_calls=llm_calls,
        public_passed=pub.all_passed,
        public_pass_fraction=round(pub.pass_fraction, 4),
        hidden_passed=hidden_passed,
        hidden_pass_fraction=hidden_frac,
        hidden_passed_count=hidden_cnt,
        hidden_total_count=hidden_tot,
        syntax_ok=syntax_ok,
        timed_out=timed_out,
        pool_oracle_passed=pool_oracle,
        diagnostics=diagnostics or {},
    )


# ---------------------------------------------------------------------------
# Five Compute-Matched Harness Arms
# ---------------------------------------------------------------------------


def run_plain_arm(
    client: PodLLMClient,
    task: BenchmarkTask,
    *,
    model: str,
    arm_name: str = "plain",
    temperature: float = 0.0,
    seed: int = 42,
    max_tokens: int = 1536,
    eval_hidden: bool = True,
) -> ArmRunResult:
    """Arm 1: 1-shot baseline at T=0.0."""
    t0 = time.perf_counter()
    system = "You are an expert Python engineer. Write clean, bug-free, self-contained Python."
    gen = client.generate(
        model=model,
        prompt=build_base_prompt(task),
        system=system,
        temperature=temperature,
        seed=seed,
        max_tokens=max_tokens,
    )
    elapsed = time.perf_counter() - t0
    return finalize_arm_result(
        arm_name=arm_name,
        model=model,
        task=task,
        final_code=gen.extracted_code,
        prompt_tokens=gen.prompt_tokens,
        completion_tokens=gen.completion_tokens,
        wall_time_s=elapsed,
        llm_calls=1,
        candidate_codes=[gen.extracted_code],
        diagnostics={"finish_reason": gen.finish_reason},
        eval_hidden=eval_hidden,
    )


def run_prose_guardrails_arm(
    client: PodLLMClient,
    task: BenchmarkTask,
    *,
    model: str,
    arm_name: str = "prose_guardrails",
    temperature: float = 0.0,
    seed: int = 42,
    max_tokens: int = 1536,
    guardrails_text: str = PROSE_GUARDRAILS_MD,
    eval_hidden: bool = True,
) -> ArmRunResult:
    """Arm 2: 1-shot prose guardrails baseline at T=0.0 (no execution feedback)."""
    t0 = time.perf_counter()
    system = (
        "You are an expert Python engineer. Strictly follow the engineering guardrails below.\n\n"
        f"{guardrails_text}"
    )
    gen = client.generate(
        model=model,
        prompt=build_base_prompt(task),
        system=system,
        temperature=temperature,
        seed=seed,
        max_tokens=max_tokens,
    )
    elapsed = time.perf_counter() - t0
    return finalize_arm_result(
        arm_name=arm_name,
        model=model,
        task=task,
        final_code=gen.extracted_code,
        prompt_tokens=gen.prompt_tokens,
        completion_tokens=gen.completion_tokens,
        wall_time_s=elapsed,
        llm_calls=1,
        candidate_codes=[gen.extracted_code],
        diagnostics={"finish_reason": gen.finish_reason},
        eval_hidden=eval_hidden,
    )


def run_best_of_k_arm(
    client: PodLLMClient,
    task: BenchmarkTask,
    *,
    model: str,
    k: int = 4,
    arm_name: str = "best_of_k",
    temperature: float = 0.5,
    max_tokens: int = 1536,
    eval_hidden: bool = True,
) -> ArmRunResult:
    """Arm 3: Compute-matched k=4 independent samples at T=0.5, public_examples-only selection."""
    t0 = time.perf_counter()
    system = "You are an expert Python engineer. Write clean, bug-free, self-contained Python."
    prompt = build_base_prompt(task)
    seeds = BEST_OF_K_SEEDS[:k] if k <= len(BEST_OF_K_SEEDS) else tuple(42 + i for i in range(k))

    prompt_toks = 0
    comp_toks = 0
    scored: list[tuple[tuple[int, int, int, int], int, str]] = []
    all_codes: list[str] = []

    for idx, sd in enumerate(seeds):
        gen = client.generate(
            model=model,
            prompt=prompt,
            system=system,
            temperature=temperature,
            seed=sd,
            max_tokens=max_tokens,
        )
        prompt_toks += gen.prompt_tokens
        comp_toks += gen.completion_tokens
        code = gen.extracted_code
        all_codes.append(code)
        pub = evaluate_code_in_subprocess(
            code, task.public_examples, timeout_s=5.0, forbid_eval=task.forbid_eval
        )
        func_ok = 1 if (pub.syntax_ok and f"def {task.function_name}" in code) else 0
        key = (
            1 if pub.all_passed else 0,
            pub.passed_count,
            1 if pub.syntax_ok else 0,
            func_ok,
        )
        scored.append((key, idx, code))

    best = max(scored, key=lambda item: (item[0], -item[1]))
    elapsed = time.perf_counter() - t0
    return finalize_arm_result(
        arm_name=arm_name,
        model=model,
        task=task,
        final_code=best[2],
        prompt_tokens=prompt_toks,
        completion_tokens=comp_toks,
        wall_time_s=elapsed,
        llm_calls=len(seeds),
        candidate_codes=all_codes,
        diagnostics={"k": len(seeds), "selected_idx": best[1]},
        eval_hidden=eval_hidden,
    )


def run_sound_exec_task_agnostic_arm(
    client: PodLLMClient,
    task: BenchmarkTask,
    *,
    model: str,
    initial_samples: int = 2,
    max_repair_calls: int = 2,
    initial_temperature: float = 0.55,
    arm_name: str = "sound_exec_task_agnostic",
    max_tokens: int = 1536,
    eval_hidden: bool = True,
) -> ArmRunResult:
    """Arm 4: Same <=4-call Anti-Anchoring + MBR budget, with ALL public_examples grading stripped."""
    t0 = time.perf_counter()
    encoder = CosineNgramEncoder(dim=64)
    system = "You are an expert Python engineer. Write clean, bug-free, self-contained Python."
    base_prompt = build_base_prompt(task)

    candidates: list[CandidateRecord] = []
    seen_fail_embs: list[list[float]] = []
    total_prompt = 0
    total_comp = 0
    llm_calls = 0
    pivots = 0

    for i in range(initial_samples):
        ct0 = time.perf_counter()
        gen = client.generate(
            model=model,
            prompt=base_prompt,
            system=system,
            temperature=initial_temperature,
            seed=501 + i,
            max_tokens=max_tokens,
        )
        total_prompt += gen.prompt_tokens
        total_comp += gen.completion_tokens
        llm_calls += 1
        ag = run_task_agnostic_checks(gen.extracted_code, task, timeout_s=5.0)
        trace = ""
        if not ag.all_task_agnostic_passed:
            trace, _ = _build_task_agnostic_failure_report(ag)
            if trace:
                seen_fail_embs.append(encoder.encode_text(trace))
        candidates.append(
            CandidateRecord(
                candidate_idx=len(candidates),
                origin=f"initial_{i}",
                code=gen.extracted_code,
                sound_eval=ag.to_consensus_adapter(),
                prompt_tokens=gen.prompt_tokens,
                completion_tokens=gen.completion_tokens,
                wall_time_s=round(time.perf_counter() - ct0, 3),
                failure_trace=trace,
            )
        )

    for rep_idx in range(1, max_repair_calls + 1):
        passing_now = [c for c in candidates if c.sound_eval.all_sound_passed]
        if len(passing_now) >= 2:
            break
        failing_now = [c for c in candidates if not c.sound_eval.all_sound_passed]
        if not failing_now:
            break
        target = max(failing_now, key=lambda c: (c.sound_eval.ranking_key(), c.candidate_idx))
        assert isinstance(target.sound_eval, TaskAgnosticSoundAdapter)
        assert target.sound_eval.task_agnostic is not None
        trace, report = _build_task_agnostic_failure_report(target.sound_eval.task_agnostic)
        curr_emb = encoder.encode_text(trace) if trace else None
        max_cos: float | None = None
        if curr_emb is not None and len(seen_fail_embs) >= 2:
            sims = sorted((cosine_similarity(curr_emb, e) for e in seen_fail_embs), reverse=True)
            max_cos = round(sims[1], 4)
        use_clean_slate = (
            (max_cos is not None and max_cos > ANTI_ANCHORING_COSINE_THRESHOLD)
            or len(passing_now) == 1
            or not target.sound_eval.syntax_ok
        )
        if use_clean_slate:
            pivots += 1
            repair_prompt = (
                "### CLEAN-SLATE ANTI-ANCHORING SYNTHESIS (TASK-AGNOSTIC CHECKS)\n"
                f"Implement the Python function `{task.function_name}` from scratch fixing the runtime/immutability/determinism failure below.\n\n"
                f"### Failure Post-Mortem\n{report}\n\n"
                f"### Specification\n{task.public_spec}\n\n"
                "Output ONLY a single complete Python code block (` ```python ... ``` `)."
            )
            temp = 0.6
        else:
            masked = build_localized_mask_view(target.code, task.function_name, None)
            repair_prompt = (
                "### TARGETED DIAGNOSTIC REPAIR (TASK-AGNOSTIC CHECKS)\n"
                f"### Specification\n{task.public_spec}\n\n"
                f"### Current Candidate\n```python\n{masked}\n```\n\n"
                f"### Task-Agnostic Failure Post-Mortem\n{report}\n\n"
                "Output ONLY a single complete Python code block (` ```python ... ``` `)."
            )
            temp = 0.35

        ct0 = time.perf_counter()
        rep_gen = client.generate(
            model=model,
            prompt=repair_prompt,
            system=system,
            temperature=temp,
            seed=601 + rep_idx * 17,
            max_tokens=max_tokens,
        )
        total_prompt += rep_gen.prompt_tokens
        total_comp += rep_gen.completion_tokens
        llm_calls += 1
        new_ag = run_task_agnostic_checks(rep_gen.extracted_code, task, timeout_s=5.0)
        new_trace = ""
        if not new_ag.all_task_agnostic_passed:
            new_trace, _ = _build_task_agnostic_failure_report(new_ag)
            if new_trace:
                seen_fail_embs.append(encoder.encode_text(new_trace))
        candidates.append(
            CandidateRecord(
                candidate_idx=len(candidates),
                origin=f"repair_{rep_idx}_{'clean_slate' if use_clean_slate else 'targeted'}",
                code=rep_gen.extracted_code,
                sound_eval=new_ag.to_consensus_adapter(),
                prompt_tokens=rep_gen.prompt_tokens,
                completion_tokens=rep_gen.completion_tokens,
                wall_time_s=round(time.perf_counter() - ct0, 3),
                failure_trace=new_trace,
                repair_cos_sim=max_cos,
                clean_slate_pivot=use_clean_slate,
            )
        )

    sel_idx, cons = select_by_execution_consensus(candidates, task, timeout_s=5.0)
    elapsed = time.perf_counter() - t0
    return finalize_arm_result(
        arm_name=arm_name,
        model=model,
        task=task,
        final_code=candidates[sel_idx].code,
        prompt_tokens=total_prompt,
        completion_tokens=total_comp,
        wall_time_s=elapsed,
        llm_calls=llm_calls,
        candidate_codes=[c.code for c in candidates],
        diagnostics={
            "candidates_generated": len(candidates),
            "agnostic_passing": sum(1 for c in candidates if c.sound_eval.all_sound_passed),
            "anti_anchoring_pivots": pivots,
            "selection_mode": cons["mode"],
            "selected_idx": sel_idx,
        },
        eval_hidden=eval_hidden,
    )


def run_sound_exec_mbr_arm(
    client: PodLLMClient,
    task: BenchmarkTask,
    *,
    model: str,
    initial_samples: int = 2,
    max_repair_calls: int = 2,
    initial_temperature: float = 0.55,
    arm_name: str = "sound_exec_mbr",
    max_tokens: int = 1536,
    extra_check_fn: Callable[[str, BenchmarkTask, SoundCheckResult], list[str]] | None = None,
    eval_hidden: bool = True,
) -> tuple[ArmRunResult, list[CandidateRecord]]:
    """Arm 5: 100%-Sound Checks + Clean-Slate Anti-Anchoring + MBR Execution Consensus (<= 4 calls/task)."""
    t0 = time.perf_counter()
    encoder = CosineNgramEncoder(dim=64)
    system = "You are an expert Python engineer. Write clean, bug-free, self-contained Python."
    base_prompt = build_base_prompt(task)
    examples_str = "\n\n".join(task.public_examples)

    candidates: list[CandidateRecord] = []
    seen_fail_embs: list[list[float]] = []
    total_prompt = 0
    total_comp = 0
    llm_calls = 0
    pivots = 0
    repairs_used = 0

    def _eval_candidate(code: str) -> tuple[SoundCheckResult, list[str]]:
        se = run_sound_checks(code, task, timeout_s=5.0)
        extra_errs = extra_check_fn(code, task, se) if extra_check_fn is not None else []
        if extra_errs and se.all_sound_passed:
            # Extra verifier (e.g. Level-2 sound/unsound checker) flagged a defect
            se = SoundCheckResult(
                syntax_ok=se.syntax_ok,
                forbid_eval_ok=se.forbid_eval_ok,
                func_defined=se.func_defined,
                public_passed_count=se.public_passed_count,
                public_total_count=se.public_total_count,
                public_all_passed=False,
                non_mutation_ok=se.non_mutation_ok,
                idempotency_ok=se.idempotency_ok,
                calls_observed=se.calls_observed,
                timed_out=se.timed_out,
                global_error="; ".join(extra_errs[:3]),
                public_results=se.public_results,
                non_mutation_errors=se.non_mutation_errors,
                idempotency_errors=se.idempotency_errors,
            )
        return se, extra_errs

    for i in range(initial_samples):
        ct0 = time.perf_counter()
        # Anchor pool with 1 greedy T=0.0 candidate (prevents two-noisy-sample MBR regressions)
        sample_temp = 0.0 if i == 0 else initial_temperature
        gen = client.generate(
            model=model,
            prompt=base_prompt,
            system=system,
            temperature=sample_temp,
            seed=301 + i,
            max_tokens=max_tokens,
        )
        total_prompt += gen.prompt_tokens
        total_comp += gen.completion_tokens
        llm_calls += 1
        se, _ = _eval_candidate(gen.extracted_code)
        trace = ""
        if not se.all_sound_passed:
            trace, _, _ = _build_sound_failure_report(se, task)
            if trace:
                seen_fail_embs.append(encoder.encode_text(trace))
        candidates.append(
            CandidateRecord(
                candidate_idx=len(candidates),
                origin=f"initial_{i}",
                code=gen.extracted_code,
                sound_eval=se,
                prompt_tokens=gen.prompt_tokens,
                completion_tokens=gen.completion_tokens,
                wall_time_s=round(time.perf_counter() - ct0, 3),
                failure_trace=trace,
            )
        )

    for rep_idx in range(1, max_repair_calls + 1):
        passing_now = [c for c in candidates if c.sound_eval.all_sound_passed]
        if len(passing_now) >= 2:
            break
        failing_now = [c for c in candidates if not c.sound_eval.all_sound_passed]
        if not failing_now:
            break
        target = max(failing_now, key=lambda c: (c.sound_eval.ranking_key(), c.candidate_idx))
        trace, failure_report, first_err_line = _build_sound_failure_report(target.sound_eval, task)
        curr_emb = encoder.encode_text(trace) if trace else None
        max_cos: float | None = None
        if curr_emb is not None and len(seen_fail_embs) >= 2:
            sims = sorted((cosine_similarity(curr_emb, e) for e in seen_fail_embs), reverse=True)
            max_cos = round(sims[1], 4)
        elif curr_emb is not None and len(seen_fail_embs) == 1 and rep_idx > 1:
            max_cos = round(cosine_similarity(curr_emb, seen_fail_embs[0]), 4)

        use_clean_slate = (
            (max_cos is not None and max_cos > ANTI_ANCHORING_COSINE_THRESHOLD)
            or len(passing_now) == 1
            or not target.sound_eval.syntax_ok
        )
        if use_clean_slate:
            pivots += 1
            repair_prompt = (
                "### CLEAN-SLATE ANTI-ANCHORING SYNTHESIS\n"
                f"Implement the Python function `{task.function_name}` cleanly from scratch. DO NOT repeat the failure "
                "documented in the post-mortem below.\n"
                "1. Follow EVERY numbered rule in the Specification (validation order, contradiction flagging, "
                "inclusive/exclusive boundaries, tie-breaking, rounding).\n"
                "2. Never mutate caller input lists or dicts in-place.\n"
                "3. Explicitly prevent the exact ACTUAL vs EXPECTED failure below.\n\n"
                f"### Concise Failure Post-Mortem to Avoid\n{failure_report}\n\n"
                f"### Specification\n{task.public_spec}\n\n"
                f"### Public Examples (must pass)\n```python\n{examples_str}\n```\n\n"
                "Output ONLY a single complete, self-contained Python code block (` ```python ... ``` `)."
            )
            temp = 0.6
            origin_tag = f"repair_{rep_idx}_clean_slate"
        else:
            masked = build_localized_mask_view(target.code, task.function_name, first_err_line)
            repair_prompt = (
                "### TARGETED DIAGNOSTIC REPAIR (100%-Sound Checks)\n"
                f"### Specification\n{task.public_spec}\n\n"
                f"### Current Candidate\n```python\n{masked}\n```\n\n"
                f"### Exact Sound-Check Failure Post-Mortem\n{failure_report}\n\n"
                "Compare ACTUAL vs EXPECTED carefully against the Specification, fix the root cause, "
                "preserve input immutability and determinism, and output ONLY a single complete "
                "Python code block (` ```python ... ``` `)."
            )
            temp = 0.35
            origin_tag = f"repair_{rep_idx}_targeted"

        ct0 = time.perf_counter()
        rep_gen = client.generate(
            model=model,
            prompt=repair_prompt,
            system=system,
            temperature=temp,
            seed=401 + rep_idx * 17,
            max_tokens=max_tokens,
        )
        total_prompt += rep_gen.prompt_tokens
        total_comp += rep_gen.completion_tokens
        llm_calls += 1
        repairs_used += 1

        new_se, _ = _eval_candidate(rep_gen.extracted_code)
        new_trace = ""
        if not new_se.all_sound_passed:
            new_trace, _, _ = _build_sound_failure_report(new_se, task)
            if new_trace:
                seen_fail_embs.append(encoder.encode_text(new_trace))
        candidates.append(
            CandidateRecord(
                candidate_idx=len(candidates),
                origin=origin_tag,
                code=rep_gen.extracted_code,
                sound_eval=new_se,
                prompt_tokens=rep_gen.prompt_tokens,
                completion_tokens=rep_gen.completion_tokens,
                wall_time_s=round(time.perf_counter() - ct0, 3),
                failure_trace=new_trace,
                repair_cos_sim=max_cos,
                clean_slate_pivot=use_clean_slate,
            )
        )

    sel_idx, cons = select_by_execution_consensus(candidates, task, timeout_s=5.0)
    elapsed = time.perf_counter() - t0
    res = finalize_arm_result(
        arm_name=arm_name,
        model=model,
        task=task,
        final_code=candidates[sel_idx].code,
        prompt_tokens=total_prompt,
        completion_tokens=total_comp,
        wall_time_s=elapsed,
        llm_calls=llm_calls,
        candidate_codes=[c.code for c in candidates],
        diagnostics={
            "candidates_generated": len(candidates),
            "sound_passing_candidates": sum(1 for c in candidates if c.sound_eval.all_sound_passed),
            "initial_sound_passing": sum(
                1 for c in candidates[:initial_samples] if c.sound_eval.all_sound_passed
            ),
            "repair_calls_used": repairs_used,
            "anti_anchoring_pivots": pivots,
            "selected_idx": sel_idx,
            "selection_mode": cons["mode"],
            "probe_count": cons.get("probe_count", 0),
        },
        eval_hidden=eval_hidden,
    )
    return res, candidates


# ---------------------------------------------------------------------------
# Pure-Stdlib Statistical Analysis (McNemar + 10k Paired Bootstrap 95% CI)
# ---------------------------------------------------------------------------


def exact_mcnemar_p_value(a_passed: list[bool], b_passed: list[bool]) -> dict[str, Any]:
    """Exact two-sided McNemar test on paired binary Pass@1 outcomes."""
    if len(a_passed) != len(b_passed):
        raise ValueError("Paired lists must have identical length")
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
    n_resamples: int = 10000,
    seed: int = 20261218,
) -> dict[str, float]:
    """10,000-resample paired bootstrap mean difference (A - B) and 95% percentile CI."""
    n = len(a_vals)
    if n == 0 or n != len(b_vals):
        return {"mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0}
    diffs = [a - b for a, b in zip(a_vals, b_vals)]
    mean_diff = sum(diffs) / n
    rng = random.Random(seed)
    boot_means: list[float] = []
    for _ in range(n_resamples):
        s = 0.0
        for _ in range(n):
            s += diffs[rng.randrange(n)]
        boot_means.append(s / n)
    boot_means.sort()
    lo = boot_means[int(0.025 * n_resamples)]
    hi = boot_means[int(0.975 * n_resamples)]
    return {
        "mean_diff": round(mean_diff, 4),
        "ci_low": round(lo, 4),
        "ci_high": round(hi, 4),
    }


def summarize_arm_results(results: list[ArmRunResult]) -> dict[str, Any]:
    """Sanitized numeric summary (ZERO code, ZERO task text) for one arm."""
    n = len(results)
    if n == 0:
        return {}
    pass_cnt = sum(1 for r in results if r.hidden_passed)
    pub_cnt = sum(1 for r in results if r.public_passed)
    oracle_cnt = sum(1 for r in results if r.pool_oracle_passed)
    assert_passed = sum(r.hidden_passed_count for r in results)
    assert_total = sum(r.hidden_total_count for r in results)
    mean_assert = sum(r.hidden_pass_fraction for r in results) / n
    tot_prompt = sum(r.prompt_tokens for r in results)
    tot_comp = sum(r.completion_tokens for r in results)
    tot_wall = sum(r.wall_time_s for r in results)
    tot_calls = sum(r.llm_calls for r in results)

    by_category: dict[str, dict[str, Any]] = {}
    for cat in CATEGORIES:
        rows = [r for r in results if r.category == cat]
        if not rows:
            continue
        cn = len(rows)
        cp = sum(1 for r in rows if r.hidden_passed)
        by_category[cat] = {
            "n": cn,
            "pass_count": cp,
            "pass_at_1": round(cp / cn, 4),
            "mean_assertion_score": round(sum(r.hidden_pass_fraction for r in rows) / cn, 4),
        }

    return {
        "arm_name": results[0].arm_name,
        "model": results[0].model,
        "n_tasks": n,
        "pass_count": pass_cnt,
        "pass_at_1": round(pass_cnt / n, 4),
        "pool_oracle_count": oracle_cnt,
        "pool_oracle_rate": round(oracle_cnt / n, 4),
        "pool_headroom": round(max(0.0, (oracle_cnt - pass_cnt) / n), 4),
        "public_pass_count": pub_cnt,
        "public_pass_rate": round(pub_cnt / n, 4),
        "mean_assertion_score": round(mean_assert, 4),
        "assertions_passed": assert_passed,
        "assertions_total": assert_total,
        "syntax_ok_count": sum(1 for r in results if r.syntax_ok),
        "timeouts": sum(1 for r in results if r.timed_out),
        "mean_llm_calls": round(tot_calls / n, 2),
        "mean_prompt_tokens": round(tot_prompt / n, 1),
        "mean_completion_tokens": round(tot_comp / n, 1),
        "mean_wall_time_s": round(tot_wall / n, 2),
        "total_wall_time_s": round(tot_wall, 2),
        "by_category": by_category,
    }


def compute_pairwise_vs_focal(
    results_by_arm: dict[str, list[ArmRunResult]],
    focal_arm: str = "sound_exec_mbr",
    *,
    n_resamples: int = 10000,
) -> dict[str, dict[str, Any]]:
    """Compute exact McNemar + 10k paired bootstrap 95% CI comparing focal_arm vs every other arm."""
    if focal_arm not in results_by_arm:
        return {}
    focal_map = {r.task_id: r for r in results_by_arm[focal_arm]}
    out: dict[str, dict[str, Any]] = {}
    for other_arm, rows in results_by_arm.items():
        if other_arm == focal_arm:
            continue
        other_map = {r.task_id: r for r in rows}
        common = [tid for tid in focal_map if tid in other_map]
        if not common:
            continue
        a_bin = [focal_map[t].hidden_passed for t in common]
        b_bin = [other_map[t].hidden_passed for t in common]
        a_num = [1.0 if x else 0.0 for x in a_bin]
        b_num = [1.0 if x else 0.0 for x in b_bin]
        a_asrt = [focal_map[t].hidden_pass_fraction for t in common]
        b_asrt = [other_map[t].hidden_pass_fraction for t in common]
        out[f"{focal_arm}_vs_{other_arm}"] = {
            "n_common": len(common),
            "pass_at_1_bootstrap_ci": paired_bootstrap_ci(a_num, b_num, n_resamples=n_resamples),
            "assertion_score_bootstrap_ci": paired_bootstrap_ci(a_asrt, b_asrt, n_resamples=n_resamples),
            "mcnemar": exact_mcnemar_p_value(a_bin, b_bin),
        }
    return out


def arm_result_to_checkpoint_row(res: ArmRunResult) -> dict[str, Any]:
    """Serialize an ArmRunResult for local per-task JSONL checkpointing (never pasted out)."""
    d = asdict(res)
    d.pop("final_code", None)  # Keep checkpoint compact and code-free
    return d


def arm_result_from_checkpoint_row(row: dict[str, Any]) -> ArmRunResult:
    d = dict(row)
    d.setdefault("final_code", "")
    d.setdefault("pool_oracle_passed", bool(d.get("hidden_passed", False)))
    d.setdefault("diagnostics", {})
    return ArmRunResult(**d)
