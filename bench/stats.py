"""Statistics shared by the load tester and the report generator."""

from __future__ import annotations

from dataclasses import dataclass, field


def percentile(values: list[float], pct: float) -> float:
    """Percentile with linear interpolation between closest ranks (numpy's default)."""
    if not values:
        raise ValueError("percentile of empty list")
    if not 0 <= pct <= 100:
        raise ValueError("pct must be between 0 and 100")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100) * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return ordered[low] + (ordered[high] - ordered[low]) * frac


@dataclass
class RequestResult:
    """Timing for one completed or failed request, in seconds from its own start."""

    ok: bool
    ttft: float | None = None
    latency: float | None = None
    output_tokens: int = 0
    error: str | None = None


@dataclass
class LevelSummary:
    concurrency: int
    requests: int
    errors: int
    wall_time_s: float
    output_tokens: int
    throughput_tok_s: float
    requests_per_s: float
    ttft_p50_s: float | None
    ttft_p99_s: float | None
    latency_p50_s: float | None
    latency_p99_s: float | None
    per_request_tok_s_p50: float | None
    error_samples: list[str] = field(default_factory=list)


def summarise(concurrency: int, results: list[RequestResult], wall_time_s: float) -> LevelSummary:
    """Aggregate one concurrency level. Throughput counts successful requests only."""
    if wall_time_s <= 0:
        raise ValueError("wall_time_s must be positive")
    ok = [r for r in results if r.ok]
    ttfts = [r.ttft for r in ok if r.ttft is not None]
    lats = [r.latency for r in ok if r.latency is not None]
    decode_rates = [
        r.output_tokens / (r.latency - r.ttft)
        for r in ok
        if r.latency is not None and r.ttft is not None and r.latency > r.ttft and r.output_tokens > 1
    ]
    tokens = sum(r.output_tokens for r in ok)

    def p(vals: list[float], q: float) -> float | None:
        return round(percentile(vals, q), 4) if vals else None

    return LevelSummary(
        concurrency=concurrency,
        requests=len(results),
        errors=len(results) - len(ok),
        wall_time_s=round(wall_time_s, 3),
        output_tokens=tokens,
        throughput_tok_s=round(tokens / wall_time_s, 2),
        requests_per_s=round(len(ok) / wall_time_s, 3),
        ttft_p50_s=p(ttfts, 50),
        ttft_p99_s=p(ttfts, 99),
        latency_p50_s=p(lats, 50),
        latency_p99_s=p(lats, 99),
        per_request_tok_s_p50=p(decode_rates, 50),
        error_samples=[r.error for r in results if not r.ok and r.error][:5],
    )


def cost_per_million_tokens(gpu_hourly_usd: float, throughput_tok_s: float) -> float:
    """Cost of generating one million output tokens at a sustained throughput on one node."""
    if gpu_hourly_usd < 0:
        raise ValueError("gpu_hourly_usd must not be negative")
    if throughput_tok_s <= 0:
        raise ValueError("throughput_tok_s must be positive")
    tokens_per_hour = throughput_tok_s * 3600
    return gpu_hourly_usd / tokens_per_hour * 1_000_000
