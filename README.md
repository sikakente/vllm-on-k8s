# vllm-on-k8s

Self-hosted LLM inference on Kubernetes, measured. [vLLM](https://github.com/vllm-project/vllm) serves an open-weights model behind an OpenAI-compatible API on GKE with spot L4 GPUs, a Helm chart, queue-depth autoscaling with KEDA, and Prometheus/Grafana metrics. A load-test harness writes the results table; the first real run is still to come.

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

Every request starts with a unique id, so vLLM's prefix cache cannot make repeated prompts look faster than they are. The load tester runs on your machine through `kubectl port-forward`, so TTFT and latency include the network between you and the cluster.

## Architecture

The moving parts at a glance. The sections under **How it works** explain each one.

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

## How it works

### 1. A request, end to end

The client talks to vLLM exactly as it would to the OpenAI API. vLLM queues the request, processes the whole prompt in one pass (prefill), then generates tokens one at a time (decode) and streams each one back. Time to first token is mostly queueing plus prefill; the rest of the latency is decode.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (load tester)
    participant S as Kubernetes Service
    participant V as vLLM pod
    participant G as L4 GPU
    C->>S: POST /v1/chat/completions (stream=true)
    S->>V: forward to a ready pod
    Note over V: request waits in the queue<br/>(vllm:num_requests_waiting)
    V->>G: prefill: whole prompt in one pass
    G-->>V: first token
    V-->>C: first streamed token (TTFT measured here)
    loop decode, one token per step, batched with other requests
        V->>G: next token
        G-->>V: token
        V-->>C: streamed token
    end
    V-->>C: [DONE] + token usage (end-to-end latency measured here)
```

### 2. How autoscaling works

GPU utilisation sits near 100% on a busy server whether users are waiting or not, so it is a poor scaling signal. Queue depth is not: if requests are waiting, users are feeling it. Two autoscalers work together, one for pods and one for nodes.

```mermaid
flowchart TB
    Q["vLLM queue depth<br/>vllm:num_requests_waiting"] --> P["Prometheus<br/>scrapes /metrics"]
    P --> K["KEDA<br/>average per replica > target?"]
    K -->|yes| H["HPA adds a replica"]
    H --> PEND["New pod is Pending:<br/>no free GPU"]
    PEND --> CA["GKE cluster autoscaler<br/>adds a spot L4 node"]
    CA --> RUN["Pod scheduled, loads model,<br/>passes readiness, takes traffic"]
    RUN -.->|"queue drains"| Q
    K -->|"no, for the cooldown period"| DOWN["Scale in one pod at a time;<br/>empty GPU nodes are removed"]
```

### 3. What a cold start includes

Starting from zero is the price of not paying for idle GPUs. The chart keeps one replica running, so the benchmark scales to zero itself and measures the way back up, end to end, and records whether a GPU node had to be created first.

```mermaid
flowchart TB
    A["Scale 0 → 1"] --> B["Schedule pod"]
    B --> C{"GPU node<br/>available?"}
    C -->|no| D["Provision spot L4 node<br/>+ install driver"]
    C -->|yes| E["Pull vLLM image"]
    D --> E
    E --> F["Download model weights<br/>(skipped with model cache)"]
    F --> G["Load weights to GPU,<br/>allocate KV cache"]
    G --> H["Readiness probe passes<br/>time_to_ready_s"]
    H --> I["First streamed token<br/>time_to_first_token_s"]
```

### 4. How the benchmark produces the results table

Every number in the results table comes from this pipeline. Nothing is typed in by hand, so anyone can rerun it and compare.

```mermaid
flowchart TB
    subgraph run["make bench"]
        L["loadtest.py<br/>concurrency 1, 4, 16 … 256<br/>4 or more requests per slot"] --> J1["results/sweep.json<br/>TTFT, latency, tokens/s per level"]
        CS["coldstart.py<br/>scale 0 → 1, time to first token"] --> J2["results/coldstart.json"]
        RS["resources.py<br/>nvidia-smi in each pod"] --> J3["results/resources.json"]
    end
    J1 --> R["report.py<br/>+ GPU hourly price you pass in"]
    J2 --> R
    J3 --> R
    R --> T["README results table<br/>peak throughput, p50/p99, cold start,<br/>GPU memory, cost per 1M tokens"]
```

Cost per million output tokens is a straight conversion from the measured peak throughput:

```
cost per 1M tokens = GPU node price per hour ÷ (tokens per second × 3,600) × 1,000,000
```

### 5. Where the GPU memory goes

vLLM claims a fixed share of the card at start-up (`gpuMemoryUtilization`, 90% by default) and splits it between the model weights and the KV cache. A bigger KV cache holds more in-flight requests, which is what lets throughput rise with concurrency until the cache fills and requests start queueing.

```mermaid
flowchart LR
    subgraph GPU["L4 GPU memory"]
        direction LR
        W["Model weights<br/>fixed by model size"]
        KV["KV cache<br/>attention state of in-flight requests"]
        R["Reserve<br/>(1 − gpuMemoryUtilization)"]
    end
    KV --> M["More free KV cache<br/>= more concurrent requests<br/>= higher throughput"]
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

Prerequisites: a paid GCP project, `gcloud`, `terraform`, `kubectl`, `helm`, Python 3.11+.

**Check GPU quota first.** New projects often have none, and an increase can take time or be refused. You need `GPUS_ALL_REGIONS` and `PREEMPTIBLE_NVIDIA_L4_GPUS` (for spot) in your region, at 1 for the benchmark or 2 to see autoscaling add a second GPU:

```bash
gcloud compute project-info describe --project my-project --flatten=quotas \
  --format="table(quotas.metric,quotas.limit)" --filter="quotas.metric=GPUS_ALL_REGIONS"
gcloud compute regions describe europe-west4 --project my-project --flatten=quotas \
  --format="table(quotas.metric,quotas.limit,quotas.usage)" --filter="quotas.metric~L4"
```

```bash
# 0. The one Python dependency
make deps

# 1. Cluster
make cluster-up PROJECT_ID=my-project REGION=europe-west4 ZONE=europe-west4-a

# 2. Platform add-ons: Prometheus/Grafana and KEDA
make addons

# 3. Model server
make deploy                       # default: Qwen/Qwen2.5-1.5B-Instruct on one L4

# 4. Benchmarks
make bench                        # opens its own port-forward: sweep, cold start, GPU memory
make report GPU_HOURLY_USD=0.00   # pass your actual node price; writes the table above

# 5. Tear down (spot GPUs still cost money while nodes exist)
make cluster-down
```

## Design decisions

- **Spot L4 GPUs in a pool that can shrink to zero nodes.** L4 has 24 GB, enough for 7B-class models in 16-bit, at a much lower hourly price than A100/H100. The node pool has a minimum of zero, so GPU nodes go away when no pod needs one. The chart keeps one replica by default (`autoscaling.minReplicas: 1`), because a queue-depth metric cannot wake a server that is not running. To stop paying for the GPU between runs, uninstall the release or run `make cluster-down`.
- **Autoscale on queue depth, not CPU.** GPU servers saturate long before CPU does. KEDA scales on `vllm:num_requests_waiting`, the number of requests vLLM has queued but not yet scheduled, which tracks user-visible latency directly.
- **Probes sized for model loading.** A startup probe gives the pod time to download weights and warm up before readiness and liveness checks begin, so slow loads are not killed and restarted.
- **Numbers come from code, not prose.** `bench/report.py` renders the results table from raw JSON in `results/`, and the README markers are the only place it writes. Anyone can rerun the sweep and diff the output.

## Licence

MIT
