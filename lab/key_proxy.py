"""Local key-holding proxy for any OpenAI-compatible upstream (company gateway, OpenAI,
an open-weight vLLM/TGI/SageMaker endpoint, or bedrock_shim.py).

Why: the agent runs shell commands, so any key in its environment could end up in a trajectory
or a deliverable. The agent instead talks to 127.0.0.1 with a dummy key; this process holds the
real key (read from the env var named by --key-env, never printed) and adds it upstream.

    export MY_GATEWAY_KEY=...            # however your company issues it
    python lab/key_proxy.py --upstream https://gateway.example.com/v1 --key-env MY_GATEWAY_KEY \
        --models my-agent-model --port 8770 --log $LAB_RESULTS/agent_calls.jsonl

Optional --usd-in/--usd-out (per million tokens) turn logged token counts into a cost estimate;
GET /v1/lab/spend reports it. Only POST .../chat/completions and GET .../models are served.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

LOCK = threading.Lock()
STATE = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "usd_est": 0.0}
A = argparse.Namespace()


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
            return self._json(200, {**STATE, "usd_est": round(STATE["usd_est"], 4)})
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._json(404, {"error": {"message": "not found"}})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        model = body.get("model", "")
        if A.models and model not in A.models:
            return self._json(400, {"error": {"message": f"model {model!r} not allowed; allowed: {A.models}"}})
        if A.drop_reasoning_effort:
            body.pop("reasoning_effort", None)
        stream = bool(body.get("stream"))
        if stream:
            body["stream_options"] = {**(body.get("stream_options") or {}), "include_usage": True}
        t0 = time.time()
        Conn = http.client.HTTPSConnection if A.up.scheme == "https" else http.client.HTTPConnection
        conn = Conn(A.up.netloc, timeout=A.timeout)
        headers = {"Content-Type": "application/json", **A.extra_headers}
        if A.key:
            headers[A.auth_header] = (A.auth_prefix + A.key) if A.auth_prefix else A.key
        conn.request("POST", A.up.path.rstrip("/") + "/chat/completions", body=json.dumps(body), headers=headers)
        resp = conn.getresponse()
        usage = {}
        try:
            if not stream or resp.status != 200:
                data = resp.read()
                try:
                    usage = json.loads(data).get("usage") or {}
                except (json.JSONDecodeError, AttributeError):
                    pass
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.getheader("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                while True:
                    line = resp.readline()
                    if not line:
                        break
                    s = line.strip()
                    if s.startswith(b"data:") and b'"usage"' in s:
                        try:
                            d = json.loads(s[5:].strip())
                            usage = d.get("usage") or usage
                        except json.JSONDecodeError:
                            pass
                    self.wfile.write(f"{len(line):X}\r\n".encode() + line + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
        finally:
            conn.close()
            pt, ct = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
            est = (pt * A.usd_in + ct * A.usd_out) / 1e6
            with LOCK:
                STATE["calls"] += 1
                STATE["prompt_tokens"] += pt
                STATE["completion_tokens"] += ct
                STATE["usd_est"] += est
                if A.log:
                    with open(A.log, "a") as fh:
                        fh.write(json.dumps({"t": round(time.time(), 1), "secs": round(time.time() - t0, 1),
                                             "model": model, "status": resp.status, "prompt_tokens": pt,
                                             "completion_tokens": ct, "usd_est": round(est, 6)}) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True, help="OpenAI-compatible base URL, e.g. https://host/v1")
    ap.add_argument("--key-env", default="", help="env var holding the upstream key (empty: no auth)")
    ap.add_argument("--auth-header", default="Authorization")
    ap.add_argument("--auth-prefix", default="Bearer ")
    ap.add_argument("--extra-header", action="append", default=[], help="Name: value (repeatable)")
    ap.add_argument("--models", default="", help="comma list of allowed model ids (empty: any)")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--usd-in", type=float, default=0.0, help="$ per million prompt tokens (estimate)")
    ap.add_argument("--usd-out", type=float, default=0.0, help="$ per million completion tokens (estimate)")
    ap.add_argument("--drop-reasoning-effort", action="store_true")
    ap.add_argument("--log", default="")
    a = ap.parse_args()
    A.__dict__.update(vars(a))
    A.up = urlsplit(a.upstream)
    A.key = os.environ.get(a.key_env, "").strip() if a.key_env else ""
    if a.key_env and not A.key:
        raise SystemExit(f"env var {a.key_env} is empty")
    A.models = [m.strip() for m in a.models.split(",") if m.strip()]
    A.extra_headers = dict(h.split(":", 1) for h in a.extra_header)
    A.extra_headers = {k.strip(): v.strip() for k, v in A.extra_headers.items()}
    print(f"key_proxy :{a.port} -> {A.up.scheme}://{A.up.netloc}{A.up.path} models={A.models or 'any'} "
          f"key={'set' if A.key else 'none'}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
