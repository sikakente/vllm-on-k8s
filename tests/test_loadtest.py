"""End-to-end check of the load tester against a small fake OpenAI-compatible server."""

import asyncio
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from bench.loadtest import requests_for, run_level, unique_prompt

TOKENS = 5


@pytest.fixture
def server():
    prompts: list[str] = []

    class Fake(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompts.append(body["messages"][0]["content"])
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            events = [{"choices": [{"delta": {"content": "x"}}]} for _ in range(TOKENS)]
            events.append({"choices": [], "usage": {"completion_tokens": TOKENS}})
            for event in events:
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", prompts
    httpd.shutdown()


def test_high_concurrency_gets_enough_requests():
    assert requests_for(1, 64) == 64
    assert requests_for(256, 64) == 1024


def test_unique_part_comes_first():
    # The prefix cache matches from the start, so a unique suffix would not help.
    a, b = unique_prompt("run", 4, 0), unique_prompt("run", 4, 8)
    assert a != b
    assert a.split("] ")[1] == b.split("] ")[1]


def test_level_sends_unique_prompts_and_counts_tokens(server):
    url, prompts = server
    summary = asyncio.run(run_level(url, "m", 4, 24, TOKENS, True, 10, "run"))
    assert summary["errors"] == 0
    assert summary["output_tokens"] == 24 * TOKENS
    assert len(set(prompts)) == 24


def test_unreachable_server_fails_before_measuring(tmp_path):
    out = tmp_path / "sweep.json"
    cmd = [sys.executable, "bench/loadtest.py", "--base-url", "http://127.0.0.1:9", "--model", "m", "--out", str(out)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    assert proc.returncode != 0
    assert "cannot reach the model" in proc.stderr
    assert not out.exists()
