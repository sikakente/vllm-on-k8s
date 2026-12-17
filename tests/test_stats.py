import pytest

from bench.stats import RequestResult, cost_per_million_tokens, percentile, summarise


def test_percentile_matches_linear_interpolation():
    values = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert percentile(values, 50) == pytest.approx(5.5)
    assert percentile(values, 99) == pytest.approx(9.91)
    assert percentile(values, 0) == 1
    assert percentile(values, 100) == 10


def test_percentile_single_value_and_unsorted_input():
    assert percentile([42.0], 99) == 42.0
    assert percentile([3, 1, 2], 50) == 2


def test_percentile_rejects_bad_input():
    with pytest.raises(ValueError):
        percentile([], 50)
    with pytest.raises(ValueError):
        percentile([1], 101)


def test_summarise_counts_only_successful_requests():
    results = [
        RequestResult(ok=True, ttft=0.1, latency=1.1, output_tokens=100),
        RequestResult(ok=True, ttft=0.3, latency=2.3, output_tokens=100),
        RequestResult(ok=False, error="HTTP 503"),
    ]
    s = summarise(concurrency=2, results=results, wall_time_s=2.5)
    assert s.requests == 3
    assert s.errors == 1
    assert s.output_tokens == 200
    assert s.throughput_tok_s == pytest.approx(80.0)
    assert s.ttft_p50_s == pytest.approx(0.2)
    assert s.latency_p50_s == pytest.approx(1.7)
    # decode rates: 100/1.0 = 100 and 100/2.0 = 50 -> median 75
    assert s.per_request_tok_s_p50 == pytest.approx(75.0)
    assert s.error_samples == ["HTTP 503"]


def test_summarise_all_failed_has_no_latency():
    s = summarise(1, [RequestResult(ok=False, error="boom")], 1.0)
    assert s.throughput_tok_s == 0
    assert s.ttft_p50_s is None


def test_cost_per_million_tokens():
    # 1,000 tok/s for an hour is 3.6M tokens; $3.60/h -> $1.00 per million.
    assert cost_per_million_tokens(3.60, 1000) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        cost_per_million_tokens(1.0, 0)
