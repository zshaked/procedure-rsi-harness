"""OpenAI-compatible /v1/chat/completions -> Amazon Bedrock Converse, for JUDGE calls.

Use it only if your Bedrock models are not already reachable through an OpenAI-compatible
endpoint. It covers what the JobBench judge sends: text messages (system/user/assistant),
temperature, a token cap; no tools, no streaming. AWS credentials come from the normal boto3
chain (profile, SSO, env, instance role) and never pass through this file.

    pip install boto3
    AWS_REGION=us-east-1 python lab/bedrock_shim.py --port 8780 --models <bedrock model or inference-profile id>
    export LAB_JUDGE_BASE_URL=http://127.0.0.1:8780/v1 LAB_JUDGE_MODEL=<same id>

--max-tokens caps the completion (the judge asks for 65536, more than many Bedrock models allow).
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

A = argparse.Namespace()
LOCK = threading.Lock()
STATE = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "errors": 0}


def to_converse(body: dict, max_tokens_cap: int) -> dict:
    """OpenAI chat body -> Converse kwargs (text only)."""
    system, msgs = [], []
    for m in body.get("messages") or []:
        c = m.get("content")
        text = c if isinstance(c, str) else "".join(
            p.get("text", "") for p in (c or []) if isinstance(p, dict) and p.get("type") == "text")
        if m.get("role") == "system":
            system.append({"text": text})
        elif m.get("role") in ("user", "assistant"):
            if msgs and msgs[-1]["role"] == m["role"]:  # Converse requires alternating roles
                msgs[-1]["content"].append({"text": text})
            else:
                msgs.append({"role": m["role"], "content": [{"text": text}]})
    want = body.get("max_completion_tokens") or body.get("max_tokens") or max_tokens_cap
    inf = {"maxTokens": int(min(int(want), max_tokens_cap))}
    if body.get("temperature") is not None:
        inf["temperature"] = float(body["temperature"])
    kw = {"modelId": body.get("model"), "messages": msgs, "inferenceConfig": inf}
    if system:
        kw["system"] = system
    return kw


def from_converse(model: str, out: dict) -> dict:
    """Converse response -> OpenAI chat.completion."""
    parts = ((out.get("output") or {}).get("message") or {}).get("content") or []
    text = "".join(p.get("text", "") for p in parts if "text" in p)
    u = out.get("usage") or {}
    stop = out.get("stopReason", "end_turn")
    return {"id": f"chatcmpl-{uuid.uuid4().hex[:12]}", "object": "chat.completion",
            "created": int(time.time()), "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                         "finish_reason": "length" if stop == "max_tokens" else "stop"}],
            "usage": {"prompt_tokens": u.get("inputTokens", 0), "completion_tokens": u.get("outputTokens", 0),
                      "total_tokens": u.get("totalTokens", 0)}}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, code: int, obj: dict) -> None:
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        p = self.path.rstrip("/")
        if p.endswith("/models"):
            return self._json(200, {"object": "list", "data": [{"id": m, "object": "model"} for m in A.models]})
        if p.endswith("/lab/spend"):
            return self._json(200, STATE)
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._json(404, {"error": {"message": "not found"}})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if body.get("stream") or body.get("tools"):
            return self._json(400, {"error": {"message": "bedrock_shim: streaming and tools are not supported"}})
        model = body.get("model", "")
        if A.models and model not in A.models:
            return self._json(400, {"error": {"message": f"model {model!r} not allowed; allowed: {A.models}"}})
        try:
            out = A.client.converse(**to_converse(body, A.max_tokens))
        except Exception as e:  # surfaced to the judge, which retries
            with LOCK:
                STATE["errors"] += 1
            return self._json(502, {"error": {"message": f"bedrock: {type(e).__name__}: {str(e)[:300]}"}})
        res = from_converse(model, out)
        with LOCK:
            STATE["calls"] += 1
            STATE["input_tokens"] += res["usage"]["prompt_tokens"]
            STATE["output_tokens"] += res["usage"]["completion_tokens"]
        self._json(200, res)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--models", default="", help="comma list of allowed Bedrock model ids (empty: any)")
    ap.add_argument("--max-tokens", type=int, default=16000)
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", ""))
    a = ap.parse_args()
    import boto3  # imported here so the translation functions are testable without it
    from botocore.config import Config
    A.models = [m.strip() for m in a.models.split(",") if m.strip()]
    A.max_tokens = a.max_tokens
    A.client = boto3.client("bedrock-runtime", region_name=a.region or None,
                            config=Config(read_timeout=600, retries={"max_attempts": 4, "mode": "adaptive"}))
    print(f"bedrock_shim :{a.port} region={a.region or '(default)'} models={A.models or 'any'}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
