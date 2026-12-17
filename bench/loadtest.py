"""Concurrency sweep against an OpenAI-compatible chat completions endpoint.

For each concurrency level, sends a fixed number of streaming requests with at
most N in flight, and records time to first token, end-to-end latency and
output tokens per request. Writes one JSON file with a summary per level.

Example:
    python bench/loadtest.py --base-url http://localhost:8000 \
        --model Qwen/Qwen2.5-1.5B-Instruct --concurrency 1,4,16 --requests 64
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bench.stats import RequestResult, summarise  # noqa: E402

# Varied but deterministic prompts so runs are comparable.
PROMPTS = [
    "Explain how a hash map handles collisions, with an example.",
    "Write a short project update email about a delayed database migration.",
    "Summarise the trade-offs between monoliths and microservices.",
    "Describe how TCP congestion control works to a new engineer.",
    "List the steps to debug a Kubernetes pod stuck in CrashLoopBackOff.",
    "What is the difference between a process and a thread?",
    "Explain gradient descent using an analogy.",
    "Draft a checklist for reviewing a pull request.",
]


async def one_request(
    client: httpx.AsyncClient, url: str, model: str, prompt: str, max_tokens: int, fixed_output: bool
) -> RequestResult:
    body: dict = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if fixed_output:
        # vLLM extension: keep generating to max_tokens so every request does the same work.
        body["ignore_eos"] = True

    start = time.perf_counter()
    ttft: float | None = None
    chunks = 0
    usage_tokens: int | None = None
    try:
        async with client.stream("POST", url, json=body) as resp:
            if resp.status_code != 200:
                text = (await resp.aread()).decode(errors="replace")[:200]
                return RequestResult(ok=False, error=f"HTTP {resp.status_code}: {text}")
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[len("data: ") :]
                if data.strip() == "[DONE]":
                    break
                event = json.loads(data)
                if event.get("usage"):
                    usage_tokens = event["usage"].get("completion_tokens")
                for choice in event.get("choices", []):
                    if choice.get("delta", {}).get("content"):
                        if ttft is None:
                            ttft = time.perf_counter() - start
                        chunks += 1
    except (httpx.HTTPError, json.JSONDecodeError) as exc:
        return RequestResult(ok=False, error=f"{type(exc).__name__}: {exc}")

    latency = time.perf_counter() - start
    if ttft is None:
        return RequestResult(ok=False, latency=latency, error="no tokens received")
    return RequestResult(
        ok=True, ttft=ttft, latency=latency, output_tokens=usage_tokens if usage_tokens is not None else chunks
    )


async def run_level(
    base_url: str, model: str, concurrency: int, requests: int, max_tokens: int, fixed_output: bool, timeout: float
) -> dict:
    url = base_url.rstrip("/") + "/v1/chat/completions"
    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(timeout=timeout, limits=limits) as client:

        async def bounded(i: int) -> RequestResult:
            async with sem:
                return await one_request(client, url, model, PROMPTS[i % len(PROMPTS)], max_tokens, fixed_output)

        start = time.perf_counter()
        results = await asyncio.gather(*(bounded(i) for i in range(requests)))
        wall = time.perf_counter() - start
    return asdict(summarise(concurrency, list(results), wall))


async def warm_up(base_url: str, model: str, timeout: float) -> None:
    """One short request so the first measured level does not include compilation or cache warm-up."""
    url = base_url.rstrip("/") + "/v1/chat/completions"
    async with httpx.AsyncClient(timeout=timeout) as client:
        await one_request(client, url, model, "Say hello.", 16, False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--concurrency", default="1,2,4,8,16,32", help="comma-separated levels")
    parser.add_argument("--requests", type=int, default=64, help="requests per level")
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--no-fixed-output", action="store_true", help="let the model stop early at EOS")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--out", default="results/sweep.json")
    args = parser.parse_args()

    levels = [int(x) for x in args.concurrency.split(",") if x.strip()]
    if not levels or any(level < 1 for level in levels):
        parser.error("--concurrency needs positive integers")

    asyncio.run(warm_up(args.base_url, args.model, args.timeout))
    summaries = []
    for level in levels:
        summary = asyncio.run(
            run_level(
                args.base_url, args.model, level, args.requests, args.max_tokens, not args.no_fixed_output, args.timeout
            )
        )
        print(
            f"c={level:>3}  {summary['throughput_tok_s']:>8.1f} tok/s  "
            f"TTFT p50={summary['ttft_p50_s']}s p99={summary['ttft_p99_s']}s  "
            f"lat p50={summary['latency_p50_s']}s p99={summary['latency_p99_s']}s  errors={summary['errors']}"
        )
        summaries.append(summary)

    out = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "base_url": args.base_url,
        "model": args.model,
        "requests_per_level": args.requests,
        "max_tokens": args.max_tokens,
        "fixed_output": not args.no_fixed_output,
        "client": platform.platform(),
        "levels": summaries,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
