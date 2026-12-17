"""Capture GPU memory and CPU/RAM use for each serving pod.

GPU memory comes from nvidia-smi inside the pod. Note that vLLM reserves
gpu_memory_utilization of the card for weights plus KV cache at start-up, so
this number reflects that setting rather than the model alone.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bench.kube import kubectl, ready_pods  # noqa: E402


def parse_nvidia_smi(output: str) -> list[dict]:
    """Parse `nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader,nounits`."""
    gpus = []
    for line in output.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 3:
            continue
        name, used, total = parts
        gpus.append({"name": name, "memory_used_mib": int(used), "memory_total_mib": int(total)})
    return gpus


def parse_top(output: str) -> dict[str, dict]:
    """Parse `kubectl top pod --no-headers` lines: NAME CPU(cores) MEMORY(bytes)."""
    usage = {}
    for line in output.strip().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            usage[parts[0]] = {"cpu": parts[1], "memory": parts[2]}
    return usage


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace", default="llm")
    parser.add_argument("--selector", default="app.kubernetes.io/instance=vllm")
    parser.add_argument("--out", default="results/resources.json")
    args = parser.parse_args()

    pods = ready_pods(args.namespace, args.selector)
    if not pods:
        sys.exit("no ready pods found; deploy the server first")
    top = parse_top(kubectl("-n", args.namespace, "top", "pod", "-l", args.selector, "--no-headers", check=False))

    replicas = []
    for pod in pods:
        smi = kubectl(
            "-n",
            args.namespace,
            "exec",
            pod,
            "--",
            "nvidia-smi",
            "--query-gpu=name,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        )
        replicas.append({"pod": pod, "gpus": parse_nvidia_smi(smi), "top": top.get(pod)})

    out = {"run_at": datetime.now(UTC).isoformat(timespec="seconds"), "replicas": replicas}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
