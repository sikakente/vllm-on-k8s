import pytest

from bench.report import END, START, best_level, render, replace_section
from bench.resources import parse_nvidia_smi, parse_top

SWEEP = {
    "run_at": "2026-01-01T00:00:00+00:00",
    "model": "test/model",
    "min_requests_per_level": 8,
    "max_tokens": 256,
    "fixed_output": True,
    "levels": [
        {
            "concurrency": 1,
            "errors": 0,
            "throughput_tok_s": 50.0,
            "ttft_p50_s": 0.05,
            "ttft_p99_s": 0.08,
            "latency_p50_s": 5.0,
            "latency_p99_s": 5.5,
            "per_request_tok_s_p50": 51.0,
        },
        {
            "concurrency": 8,
            "errors": 0,
            "throughput_tok_s": 300.0,
            "ttft_p50_s": 0.2,
            "ttft_p99_s": 0.9,
            "latency_p50_s": 7.0,
            "latency_p99_s": 9.0,
            "per_request_tok_s_p50": 38.0,
        },
        {
            "concurrency": 16,
            "errors": 2,
            "throughput_tok_s": 400.0,
            "ttft_p50_s": 1.0,
            "ttft_p99_s": 3.0,
            "latency_p50_s": 9.0,
            "latency_p99_s": 14.0,
            "per_request_tok_s_p50": None,
        },
    ],
}


def test_best_level_skips_levels_with_errors():
    assert best_level(SWEEP["levels"])["concurrency"] == 8


def test_render_contains_headline_numbers():
    body = render(SWEEP, None, None, gpu_hourly_usd=1.08)
    assert "300 output tokens/s at concurrency 8" in body
    assert "200 ms / 900 ms" in body
    # 1.08 / (300 * 3600) * 1e6 = 1.0
    assert "$1.000 at $1.08/h" in body
    assert "| 16 | 400 |" in body and "n/a | 2 |" in body


def test_replace_section_only_touches_marked_block():
    readme = f"intro\n{START}\nold\n{END}\noutro\n"
    out = replace_section(readme, "new")
    assert out == f"intro\n{START}\nnew\n{END}\noutro\n"
    with pytest.raises(ValueError):
        replace_section("no markers", "x")


def test_parse_nvidia_smi_and_top():
    gpus = parse_nvidia_smi("NVIDIA L4, 20512, 23034\n")
    assert gpus == [{"name": "NVIDIA L4", "memory_used_mib": 20512, "memory_total_mib": 23034}]
    assert parse_top("vllm-abc 3120m 9800Mi\n") == {"vllm-abc": {"cpu": "3120m", "memory": "9800Mi"}}
