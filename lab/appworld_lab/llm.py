"""One model-call function for every AppWorld arm: the lab proxy, or a dry run with no network.

LAB_DRY_RUN=1 (or dry=True) returns canned replies and zero cost, so every arm's plumbing can be
exercised without a paid call. Otherwise calls go to the OpenAI-compatible lab proxy
(LAB_PROXY_URL, default the OpenRouter proxy on 127.0.0.1:8766), which holds the key, pins
fp8/bf16 hosts and refuses calls past the budget. A client-side guard also stops before
LAB_BUDGET_USD - LAB_BUDGET_RESERVE_USD using the proxy's live spend.
"""
from __future__ import annotations

import json
import re
import os
import time
import urllib.error
import urllib.request

PROXY = os.environ.get("LAB_PROXY_URL", "http://127.0.0.1:8766")
MODEL = os.environ.get("LAB_AGENT_MODEL", "z-ai/glm-5.3")


class BudgetStop(RuntimeError):
    pass


def dry() -> bool:
    return os.environ.get("LAB_DRY_RUN", "") not in ("", "0")


def spend() -> float | None:
    if dry():
        return 0.0
    try:
        with urllib.request.urlopen(f"{PROXY}/lab/spend", timeout=10) as r:
            return float(json.loads(r.read())["spent_usd"])
    except (OSError, ValueError, KeyError):
        return None


def local() -> bool:
    """LAB_LOCAL=1: a free local model (e.g. Ollama's OpenAI-compatible server) at LAB_PROXY_URL."""
    return bool(os.environ.get("LAB_LOCAL"))


LOCAL_MODEL = os.environ.get("LAB_LOCAL_MODEL", "qwen3-14b-aw")


def guard() -> None:
    if dry():
        return
    cap = float(os.environ.get("LAB_BUDGET_USD", "30"))
    if cap <= 0:  # explicit opt-out for gateways with no spend endpoint; job size bounds spend
        return
    reserve = float(os.environ.get("LAB_BUDGET_RESERVE_USD", "0.25"))
    s = spend()
    if s is None:
        raise BudgetStop("cannot read spend from the proxy; refusing to call")
    if s + reserve >= cap:
        raise BudgetStop(f"budget guard: ${s:.2f} spent, cap ${cap:.2f} (reserve ${reserve:.2f})")


DRY_REPLY = ("I will look at the available apps first.\n```python\n"
             "print(apis.api_docs.show_app_descriptions())\n```")


def chat(messages: list[dict], *, model: str = MODEL, max_tokens: int = 8000,
         temperature: float | None = None, dry_reply: str | None = None,
         stop: list[str] | None = None) -> dict:
    """-> {"text", "prompt_tokens", "completion_tokens", "cost", "secs"}"""
    t0 = time.time()
    if dry():
        return {"text": dry_reply or DRY_REPLY, "prompt_tokens": 0, "completion_tokens": 0,
                "cost": 0.0, "secs": 0.0, "dry": True}
    if local():
        if not PROXY.startswith(("http://127.0.0.1", "http://localhost")):
            raise BudgetStop("LAB_LOCAL needs a local LAB_PROXY_URL (no spend guard in local mode)")
        model = LOCAL_MODEL
        messages = [dict(m, content=m["content"] + "\n/no_think") if m["role"] == "system" else m
                    for m in messages] if any(m["role"] == "system" for m in messages) else \
            [{"role": "system", "content": "/no_think"}] + messages
    else:
        guard()
    body = {"model": model, "messages": messages, "max_tokens": max_tokens,
            "usage": {"include": True}}
    if temperature is not None:
        body["temperature"] = temperature
    if stop:
        body["stop"] = stop
    req = urllib.request.Request(f"{PROXY}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer local-proxy-no-key"})
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                d = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:300]
            if "budget" in msg:
                raise BudgetStop(msg)
            last = f"HTTP {e.code}: {msg}"
        except OSError as e:
            last = str(e)
        time.sleep(3 * (attempt + 1))
    else:
        raise RuntimeError(f"model call failed: {last}")
    u = d.get("usage") or {}
    msg = (d.get("choices") or [{}])[0].get("message") or {}
    text = re.sub(r"<think>.*?</think>\s*", "", msg.get("content") or "", flags=re.S)
    return {"text": text, "prompt_tokens": u.get("prompt_tokens", 0),
            "completion_tokens": u.get("completion_tokens", 0), "cost": float(u.get("cost") or 0.0),
            "secs": round(time.time() - t0, 1)}
