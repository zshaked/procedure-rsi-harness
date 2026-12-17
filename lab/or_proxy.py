"""Local OpenAI-compatible proxy to OpenRouter for the lab: one choke point for every model call.

- Holds the OpenRouter key. Clients (the agent, the judge, the improver) get a dummy key, so the
  key never reaches a trajectory, a log or the repo. The key is read from OPENROUTER_API_KEY, or
  extracted from the file named by OPENROUTER_KEY_FILE (.rtf/.txt), and never printed.
- Allows only the models in LAB_MODELS (same models for every arm).
- Pins providers by precision: provider.quantizations = LAB_QUANTS (default fp8,bf16), so 4-bit
  and unknown-precision hosts are never used; no silent fallback outside that set.
- Budget: refuses new calls once spend reaches LAB_BUDGET_USD minus a reserve for calls in
  flight. Spend is the larger of (a) the sum of OpenRouter's per-call `usage.cost` and (b) the
  key's own usage counter (GET /api/v1/key) minus its value when the pilot started.
- Logs one line per call (model, provider, tokens, cost, seconds) to $LAB_RESULTS/or_calls.jsonl.

    python lab/or_proxy.py --port 8766
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

OR_HOST = "openrouter.ai"
LOCK = threading.Lock()
STATE = {"ledger": 0.0, "key_delta": 0.0, "calls": 0, "refused": 0}
A = None
KEY = ""


def load_key() -> str:
    k = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if k:
        return k
    f = os.environ.get("OPENROUTER_KEY_FILE", "")
    if not f:
        raise SystemExit("set OPENROUTER_API_KEY or OPENROUTER_KEY_FILE")
    p = Path(f).expanduser()
    if p.suffix.lower() == ".rtf":
        text = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(p)],
                              capture_output=True, text=True, check=True).stdout
    else:
        text = p.read_text(errors="replace")
    m = re.search(r"sk-or-[A-Za-z0-9_-]+", text)
    if not m:
        raise SystemExit(f"no OpenRouter key found in {p}")
    return m.group(0)


def key_usage() -> float | None:
    req = urllib.request.Request(f"https://{OR_HOST}/api/v1/key",
                                 headers={"Authorization": f"Bearer {KEY}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return float(json.load(r)["data"]["usage"])
    except Exception:
        return None


def spent() -> float:
    return max(STATE["ledger"], STATE["key_delta"])


def refresh_key_delta() -> None:
    u = key_usage()
    if u is not None:
        with LOCK:
            STATE["key_delta"] = max(0.0, u - A.baseline)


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
        if self.path.rstrip("/").endswith("/models"):
            return self._json(200, {"object": "list",
                                    "data": [{"id": m, "object": "model"} for m in A.models]})
        if self.path.rstrip("/").endswith("/lab/spend"):
            return self._json(200, {"spent_usd": round(spent(), 4), **STATE,
                                    "budget_usd": A.budget})
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._json(404, {"error": {"message": "not found"}})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        model = body.get("model", "")
        if model not in A.models:
            return self._json(400, {"error": {"message": f"model {model!r} not allowed; "
                                                         f"allowed: {A.models}"}})
        with LOCK:
            if spent() + A.reserve >= A.budget:
                STATE["refused"] += 1
                return self._json(402, {"error": {"message":
                    f"lab budget reached: ${spent():.2f} of ${A.budget:.2f} spent; refusing new calls"}})
            STATE["calls"] += 1
            n = STATE["calls"]
        if n % 20 == 0:
            threading.Thread(target=refresh_key_delta, daemon=True).start()
        prov = dict(body.get("provider") or {})
        prov["quantizations"] = A.quants
        prov.setdefault("require_parameters", bool(body.get("tools")))
        prov.setdefault("sort", "price")  # cheapest fp8/bf16 host first; also keeps cache hits
        body["provider"] = prov
        body["usage"] = {"include": True}
        if model not in A.reasoning_ok:
            body.pop("reasoning_effort", None)  # judge sends it; OpenRouter uses `reasoning`
        stream = bool(body.get("stream"))
        if stream:
            so = dict(body.get("stream_options") or {})
            so["include_usage"] = True
            body["stream_options"] = so
        t0 = time.time()
        conn = http.client.HTTPSConnection(OR_HOST, timeout=A.timeout)
        conn.request("POST", "/api/v1/chat/completions", body=json.dumps(body), headers={
            "Authorization": f"Bearer {KEY}", "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/zshaked/procedure-rsi-harness",
            "X-Title": "rsi-harness-lab"})
        resp = conn.getresponse()
        usage, provider = {}, ""
        try:
            if not stream or resp.status != 200:
                data = resp.read()
                try:
                    d = json.loads(data)
                    usage, provider = d.get("usage") or {}, d.get("provider", "")
                except json.JSONDecodeError:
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
                            if d.get("usage"):
                                usage, provider = d["usage"], d.get("provider", provider)
                        except json.JSONDecodeError:
                            pass
                    self.wfile.write(f"{len(line):X}\r\n".encode() + line + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
        finally:
            conn.close()
            cost = float(usage.get("cost") or 0.0)
            with LOCK:
                STATE["ledger"] += cost
                with open(A.log, "a") as fh:
                    fh.write(json.dumps({
                        "t": round(time.time(), 1), "secs": round(time.time() - t0, 1),
                        "model": model, "provider": provider, "status": resp.status,
                        "prompt_tokens": usage.get("prompt_tokens"),
                        "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
                        "completion_tokens": usage.get("completion_tokens"),
                        "cost": cost, "spent": round(spent(), 4)}) + "\n")


def main() -> None:
    global A, KEY
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args()
    a.models = [m.strip() for m in os.environ.get(
        "LAB_MODELS", "z-ai/glm-5.3,deepseek/deepseek-v4.1-flash").split(",") if m.strip()]
    a.quants = [q.strip() for q in os.environ.get("LAB_QUANTS", "fp8,bf16").split(",")]
    a.reasoning_ok = set()
    a.budget = float(os.environ.get("LAB_BUDGET_USD", "20"))
    a.reserve = float(os.environ.get("LAB_BUDGET_RESERVE_USD", "0.75"))
    res = Path(os.environ.get("LAB_RESULTS", Path(__file__).with_name("results_openrouter")))
    res.mkdir(parents=True, exist_ok=True)
    a.log = res / "or_calls.jsonl"
    A = a
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import power
    pr = power.require(what="openrouter proxy")
    if pr is not None and pr["model"] not in a.models:
        raise SystemExit(f"[power] REFUSED openrouter proxy: prereg model {pr['model']} not in LAB_MODELS")
    KEY = load_key()
    base_file = res / "or_baseline.json"
    if base_file.exists():
        a.baseline = json.loads(base_file.read_text())["key_usage_at_start"]
    else:
        u = key_usage()
        if u is None:
            raise SystemExit("cannot read key usage from OpenRouter (bad key or network)")
        a.baseline = u
        base_file.write_text(json.dumps({"key_usage_at_start": u, "t": time.time()}))
    if a.log.exists():
        STATE["ledger"] = sum(json.loads(l).get("cost") or 0 for l in a.log.read_text().splitlines() if l)
    refresh_key_delta()
    print(f"or proxy on 127.0.0.1:{a.port}; models={a.models} quants={a.quants} "
          f"budget=${a.budget} spent=${spent():.4f}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
