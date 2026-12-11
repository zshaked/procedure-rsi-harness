"""OpenAI-compatible /v1/chat/completions endpoint backed by headless Claude Code.

Lets JobBench's judge (and any OpenAI-client code in the lab) run on the logged-in Claude
subscription at no API cost. Each request becomes one `claude -p` call with no tools (Read only
when the request carries images, which are written to a temp dir first). No API key is used:
ANTHROPIC_API_KEY is removed from the child environment.

    python lab/cc_judge_shim.py --port 8765 --model sonnet --concurrency 4
    # then: HARNESS2_JUDGE_BASE_URL=http://127.0.0.1:8765/v1 HARNESS2_JUDGE_API_KEY=local
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ARGS = None
SEM: threading.Semaphore
LOG_LOCK = threading.Lock()


def _flatten(messages: list[dict], img_dir: Path) -> tuple[str, str, list[Path]]:
    system, parts, images = [], [], []
    for m in messages:
        role, content = m.get("role"), m.get("content")
        chunks = []
        if isinstance(content, str):
            chunks.append(content)
        elif isinstance(content, list):
            for c in content:
                if c.get("type") == "text":
                    chunks.append(c.get("text", ""))
                elif c.get("type") == "image_url":
                    url = (c.get("image_url") or {}).get("url", "")
                    if url.startswith("data:") and "," in url:
                        head, b64 = url.split(",", 1)
                        ext = head.split("/")[1].split(";")[0] if "/" in head else "png"
                        p = img_dir / f"img{len(images)}.{ext}"
                        p.write_bytes(base64.b64decode(b64))
                        images.append(p)
                        chunks.append(f"[image {len(images)}: {p}]")
        text = "\n".join(chunks)
        if role == "system":
            system.append(text)
        else:
            parts.append(text if role == "user" else f"[{role}]\n{text}")
    return "\n\n".join(system), "\n\n".join(parts), images


def complete(body: dict) -> tuple[str, dict]:
    img_dir = Path(tempfile.mkdtemp(prefix="ccshim_"))
    try:
        system, prompt, images = _flatten(body.get("messages") or [], img_dir)
        if images:
            prompt += (
                "\n\nThe images referenced above are files; open each with the Read tool "
                "before judging."
            )
        cmd = [
            shutil.which("claude") or "claude", "-p", "--model", ARGS.model,
            "--output-format", "json", "--setting-sources", "project", "--strict-mcp-config",
            "--tools", "Read" if images else "",
        ]
        if images:
            cmd += ["--add-dir", str(img_dir), "--dangerously-skip-permissions"]
        if system:
            cmd += ["--system-prompt", system]
        env = {k: v for k, v in os.environ.items()
               if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")}
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
        last = ""
        for attempt in range(3):
            with SEM:
                p = subprocess.run(cmd, input=prompt, text=True, capture_output=True,
                                   cwd=img_dir, env=env, timeout=ARGS.timeout)
            try:
                d = json.loads(p.stdout)
            except json.JSONDecodeError:
                last = f"rc={p.returncode} {p.stderr[-300:]}"
                time.sleep(5 * (attempt + 1))
                continue
            if d.get("is_error"):
                last = f"{d.get('subtype')} {str(d.get('result'))[:300]}"
                time.sleep(5 * (attempt + 1))
                continue
            usage = d.get("usage") or {}
            return str(d.get("result") or ""), {
                "prompt_tokens": int(usage.get("input_tokens") or 0)
                + int(usage.get("cache_read_input_tokens") or 0)
                + int(usage.get("cache_creation_input_tokens") or 0),
                "completion_tokens": int(usage.get("output_tokens") or 0),
                "notional_cost_usd": d.get("total_cost_usd"),
            }
        raise RuntimeError(last or "claude -p failed")
    finally:
        shutil.rmtree(img_dir, ignore_errors=True)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, obj: dict) -> None:
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._send(200, {"object": "list", "data": [{"id": ARGS.model, "object": "model"}]})
        self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._send(404, {"error": {"message": "not found"}})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        t0 = time.time()
        try:
            text, usage = complete(body)
        except Exception as e:  # surfaced to the client as a 500 so its retry logic runs
            return self._send(500, {"error": {"message": str(e)[:500]}})
        with LOG_LOCK, open(ARGS.log, "a") as fh:
            fh.write(json.dumps({"t": time.time(), "secs": round(time.time() - t0, 1),
                                 "model": ARGS.model, **usage}) + "\n")
        self._send(200, {
            "id": f"chatcmpl-{uuid.uuid4().hex[:12]}", "object": "chat.completion",
            "created": int(time.time()), "model": ARGS.model,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": usage["prompt_tokens"],
                      "completion_tokens": usage["completion_tokens"],
                      "total_tokens": usage["prompt_tokens"] + usage["completion_tokens"]},
        })


def main() -> None:
    global ARGS, SEM
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--log", default=str(Path(__file__).with_name("results") / "shim_calls.jsonl"))
    ARGS = ap.parse_args()
    Path(ARGS.log).parent.mkdir(parents=True, exist_ok=True)
    SEM = threading.Semaphore(ARGS.concurrency)
    print(f"cc shim on 127.0.0.1:{ARGS.port} model={ARGS.model}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", ARGS.port), H).serve_forever()


if __name__ == "__main__":
    main()
