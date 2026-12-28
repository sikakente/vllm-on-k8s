"""Concurrency sweep against an OpenAI-compatible chat completions endpoint.

For each concurrency level, sends streaming requests with at most N in flight,
and records time to first token, end-to-end latency and output tokens per
request. Writes one JSON file with a summary per level.

Two rules keep the numbers honest. Every request starts with a unique id, so
vLLM's prefix cache (on by default) cannot answer prefill from an earlier
request. And each level sends several requests per slot, so high concurrency is
sustained rather than one short burst.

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
import uuid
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


# Requests per concurrent slot, so that a level reaches a steady state.
MIN_REQUESTS_PER_SLOT = 4


def requests_for(concurrency: int, minimum: int) -> int:
    return max(minimum, concurrency * MIN_REQUESTS_PER_SLOT)


def unique_prompt(run_id: str, concurrency: int, i: int) -> str:
    """Put the unique part first: the prefix cache matches from the start of the prompt."""
    return f"[{run_id}-{concurrency}-{i}] {PROMPTS[i % len(PROMPTS)]}"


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
    base_url: str,
    model: str,
    concurrency: int,
    requests: int,
    max_tokens: int,
    fixed_output: bool,
    timeout: float,
    run_id: str,
) -> dict:
    url = base_url.rstrip("/") + "/v1/chat/completions"
    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(timeout=timeout, limits=limits) as client:

        async def bounded(i: int) -> RequestResult:
            async with sem:
                prompt = unique_prompt(run_id, concurrency, i)
                return await one_request(client, url, model, prompt, max_tokens, fixed_output)

        start = time.perf_counter()
        results = await asyncio.gather(*(bounded(i) for i in range(requests)))
        wall = time.perf_counter() - start
    return asdict(summarise(concurrency, list(results), wall))


async def warm_up(base_url: str, model: str, timeout: float) -> RequestResult:
    """One short request, so the first level is not measured cold and a dead endpoint fails early."""
    url = base_url.rstrip("/") + "/v1/chat/completions"
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await one_request(client, url, model, "Say hello.", 16, False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--concurrency", default="1,4,16,32,64,128,256", help="comma-separated levels")
    parser.add_argument("--requests", type=int, default=64, help="minimum requests per level; raised to 4 per slot")
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--no-fixed-output", action="store_true", help="let the model stop early at EOS")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--out", default="results/sweep.json")
    args = parser.parse_args()

    levels = [int(x) for x in args.concurrency.split(",") if x.strip()]
    if not levels or any(level < 1 for level in levels):
        parser.error("--concurrency needs positive integers")

    first = asyncio.run(warm_up(args.base_url, args.model, args.timeout))
    if not first.ok:
        sys.exit(f"cannot reach the model at {args.base_url}: {first.error}")

    run_id = uuid.uuid4().hex[:8]
    summaries = []
    for level in levels:
        summary = asyncio.run(
            run_level(
                args.base_url,
                args.model,
                level,
                requests_for(level, args.requests),
                args.max_tokens,
                not args.no_fixed_output,
                args.timeout,
                run_id,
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
        "min_requests_per_level": args.requests,
        "unique_prompts": True,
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
