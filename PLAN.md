# Build plan

This file is the source of truth for what is done and what comes next. Work happens in small milestones; each milestone ends with a commit and a push, then its box is ticked here **in the same commit**. Anyone (or any automated session) resuming work should:

1. Pull `main`.
2. Find the first unticked milestone below.
3. Build only that milestone, following its acceptance checks.
4. Tick the box, add a one-line note under "Log", commit with a message starting `Mn:` and push.
5. Repeat until all milestones are ticked or the session runs out.

Rules: never commit secrets or tokens; never invent benchmark numbers (results come only from real runs written by `bench/report.py`); keep each commit small enough to review.

## Milestones

- [x] **M1: Skeleton.** README with architecture and empty results table, PLAN.md, Makefile, licence, gitignore.
- [x] **M2: Infrastructure.** Terraform for a GKE cluster with a CPU system pool and an autoscaling spot L4 GPU pool (scale to zero). `terraform fmt` clean.
- [x] **M3: Serving chart.** Helm chart running `vllm/vllm-openai` behind a Service exposing the OpenAI-compatible API: GPU requests, startup/readiness/liveness probes, shared memory, optional Hugging Face token secret, model cache volume, PodDisruptionBudget.
- [x] **M4: Autoscaling.** KEDA `ScaledObject` scaling on vLLM queue depth (`vllm:num_requests_waiting`) via Prometheus, with min/max replicas in values.
- [x] **M5: Observability.** kube-prometheus-stack values, `ServiceMonitor` for vLLM, Grafana dashboard (tokens/s, TTFT p50/p99, end-to-end latency, running/waiting requests, KV cache usage).
- [x] **M6: Benchmark harness.** Async streaming load tester with a concurrency sweep (TTFT, end-to-end latency, tokens/s), cold-start timer, resource capture (GPU memory per replica), and `report.py` that writes the results table into the README from JSON results plus a GPU hourly price you pass in. Unit tests for the statistics.
- [x] **M7: CI.** GitHub Actions: ruff and pytest for `bench/`, `helm lint` plus `helm template | kubeconform` for the chart, `terraform fmt -check` and `terraform validate`.
- [x] **M8: Fix CI.** First CI run on GitHub: fix anything `helm lint`, `kubeconform` or `terraform validate` reports (these tools could not run in the build environment). Done when the workflow is green.
- [ ] **M9: First real run (needs Kenneth).** Create the cluster, deploy, run `make bench`, `make report GPU_HOURLY_USD=<price>`, commit `results/` and the updated README table. This needs a GCP project and spending money, so an automated session must stop here and leave a note rather than attempt it.

## Log

- 2026-12-17 M1: skeleton.
- 2026-12-17 M2: Terraform written; fmt/validate not run locally (no terraform binary), CI covers it.
- 2026-12-17 M3: Helm chart (deployment, service, PVC, PDB, notes, values guard); model cache off by default because RWO cannot serve two replicas.
- 2026-12-17 M4: KEDA ScaledObject on sum(vllm:num_requests_waiting) per service, conservative scale-down.
- 2026-12-17 M5: ServiceMonitor, kube-prometheus-stack values, Grafana dashboard (KV cache query covers both old and new vLLM metric names).
- 2026-12-17 M6: load tester, cold-start timer, resource capture, report generator, 10 unit tests; verified end to end against a fake streaming server.
- 2026-12-17 M7: CI workflow (python, helm + kubeconform incl. CRD schemas, values guard check, terraform, dashboard JSON).
- 2026-12-17 M8: first CI run failed only on `pip install -e .` (flat layout); install deps directly instead. Helm lint, kubeconform and terraform validate passed first time. CI green.
- 2026-12-17 Docs: README explainer diagrams (request lifecycle, autoscaling, cold start, benchmark pipeline, GPU memory).
- 2026-12-28 Before M9: unique prompts (the prefix cache was flattering TTFT), sweep up to 256 with 4+ requests per slot, `make bench` opens its own port-forward and fails early if the server is unreachable, quota check in the README.
