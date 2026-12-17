# vllm-on-k8s

Self-hosted LLM inference on Kubernetes, measured. [vLLM](https://github.com/vllm-project/vllm) serves an open-weights model behind an OpenAI-compatible API on GKE with spot L4 GPUs, a Helm chart, queue-depth autoscaling with KEDA, and Prometheus/Grafana metrics. A load-test harness produces the numbers below.

> **Status:** work in progress. Infrastructure, chart, autoscaling, observability and the benchmark harness are in the repo; the results table is filled in only from real runs. See [PLAN.md](PLAN.md).

## Results

<!-- RESULTS:START -->
_No benchmark run published yet. Results are written here by `make report` from the JSON files in `results/`; nothing in this table is typed by hand._
<!-- RESULTS:END -->

What each number means:

| Metric | How it is measured |
|---|---|
| Throughput (output tokens/s) | Total generated tokens divided by wall-clock time across all concurrent requests |
| TTFT p50 / p99 | Time from sending a request to receiving the first streamed token |
| End-to-end latency p50 / p99 | Time from sending a request to receiving the final token |
| Cold start | Time from scaling a deployment from 0 to 1 replica until it answers its first completion |
| GPU memory per replica | `nvidia-smi` memory used inside the serving pod at steady state |
| Cost per 1M output tokens | GPU node hourly price ÷ (throughput × 3600) × 1,000,000, at the best-throughput concurrency |

## Architecture

```mermaid
flowchart LR
    LT["Load tester<br/>bench/loadtest.py"] -->|"OpenAI API, streaming"| SVC["Service<br/>vllm:8000"]
    SVC --> P1["vLLM pod<br/>L4 GPU"]
    SVC --> P2["vLLM pod<br/>L4 GPU"]
    P1 -->|/metrics| PROM["Prometheus"]
    P2 -->|/metrics| PROM
    PROM --> GRAF["Grafana dashboard"]
    PROM -->|"vllm:num_requests_waiting"| KEDA["KEDA ScaledObject"]
    KEDA -->|"scale replicas"| P2
    KEDA -.->|"pending pod triggers"| CA["GKE cluster autoscaler<br/>spot L4 pool, 0..N"]
```

## Repository layout

```
infra/terraform/   GKE cluster: CPU system pool + spot L4 GPU pool that scales to zero
charts/vllm/       Helm chart: vLLM deployment, service, PDB, ServiceMonitor, KEDA ScaledObject
observability/     kube-prometheus-stack values and the Grafana dashboard
bench/             Load tester, cold-start timer, resource capture and report generator
results/           Raw JSON from benchmark runs (committed so the table is reproducible)
```

## Quickstart

Prerequisites: a GCP project with L4 quota in your region, `gcloud`, `terraform`, `kubectl`, `helm`, Python 3.11+.

```bash
# 1. Cluster
make cluster-up PROJECT_ID=my-project REGION=europe-west4 ZONE=europe-west4-a

# 2. Platform add-ons: Prometheus/Grafana and KEDA
make addons

# 3. Model server
make deploy                       # default: Qwen/Qwen2.5-1.5B-Instruct on one L4

# 4. Benchmarks
make bench                        # concurrency sweep + cold start + resource capture
make report GPU_HOURLY_USD=0.00   # pass your actual node price; writes the table above

# 5. Tear down (spot GPUs still cost money while nodes exist)
make cluster-down
```

## Design decisions

- **Spot L4 GPUs that scale to zero.** L4 has 24 GB, enough for 7B-class models in 16-bit, at a much lower hourly price than A100/H100. The GPU pool has a minimum of zero nodes, so an idle cluster costs only the small CPU pool.
- **Autoscale on queue depth, not CPU.** GPU servers saturate long before CPU does. KEDA scales on `vllm:num_requests_waiting`, the number of requests vLLM has queued but not yet scheduled, which tracks user-visible latency directly.
- **Probes sized for model loading.** A startup probe gives the pod time to download weights and warm up before readiness and liveness checks begin, so slow loads are not killed and restarted.
- **Numbers come from code, not prose.** `bench/report.py` renders the results table from raw JSON in `results/`, and the README markers are the only place it writes. Anyone can rerun the sweep and diff the output.

## Licence

MIT
