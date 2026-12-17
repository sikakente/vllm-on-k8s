"""Measure cold start: scale the server to zero, back to one, and time until it answers.

Records two numbers:
  * time_to_ready_s: scale-up request until the pod passes its readiness probe
    (includes scheduling, any GPU node provisioning, image pull, weight download
    and model load);
  * time_to_first_token_s: scale-up request until the first streamed token of a
    real completion (adds port-forward setup and the first request).

If KEDA manages the deployment, it is paused with the
autoscaling.keda.sh/paused-replicas annotation for the measurement and resumed
afterwards. With --wait-for-node-scale-down the script also waits until no GPU
node is left, so the measurement includes provisioning a fresh spot node.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bench.kube import all_pods, kubectl, kubectl_json, ready_pods  # noqa: E402
from bench.loadtest import one_request  # noqa: E402

PAUSE = "autoscaling.keda.sh/paused-replicas"


def has_scaledobject(namespace: str, name: str) -> bool:
    return bool(kubectl("-n", namespace, "get", "scaledobject", name, "--ignore-not-found", check=False).strip())


def set_replicas(namespace: str, deployment: str, replicas: int, keda: bool) -> None:
    if keda:
        kubectl("-n", namespace, "annotate", "scaledobject", deployment, f"{PAUSE}={replicas}", "--overwrite")
    else:
        kubectl("-n", namespace, "scale", f"deploy/{deployment}", f"--replicas={replicas}")


def gpu_nodes() -> int:
    nodes = kubectl_json("get", "nodes", "-l", "cloud.google.com/gke-accelerator")
    return len(nodes.get("items", []))


def wait(predicate, timeout_s: float, what: str, interval: float = 2.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise TimeoutError(f"timed out after {timeout_s}s waiting for {what}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--namespace", default="llm")
    parser.add_argument("--deployment", default="vllm")
    parser.add_argument(
        "--selector", default="", help="pod label selector; defaults to app.kubernetes.io/instance=<deployment>"
    )
    parser.add_argument("--model", required=True)
    parser.add_argument("--base-url", default="http://localhost:8000", help="where the port-forward listens")
    parser.add_argument("--local-port", type=int, default=8000)
    parser.add_argument("--wait-for-node-scale-down", action="store_true")
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--out", default="results/coldstart.json")
    args = parser.parse_args()

    selector = args.selector or f"app.kubernetes.io/instance={args.deployment}"
    keda = has_scaledobject(args.namespace, args.deployment)
    pf = None
    try:
        print("scaling to zero")
        set_replicas(args.namespace, args.deployment, 0, keda)
        wait(lambda: not all_pods(args.namespace, selector), args.timeout, "pods to terminate")
        if args.wait_for_node_scale_down:
            print("waiting for the GPU node pool to scale down (can take 10+ minutes)")
            wait(lambda: gpu_nodes() == 0, args.timeout, "GPU nodes to scale down", interval=15)
        nodes_at_start = gpu_nodes()

        print("scaling to one")
        t0 = time.monotonic()
        set_replicas(args.namespace, args.deployment, 1, keda)
        wait(lambda: bool(ready_pods(args.namespace, selector)), args.timeout, "pod to become ready")
        t_ready = time.monotonic() - t0
        print(f"ready after {t_ready:.1f}s")

        pf = subprocess.Popen(
            ["kubectl", "-n", args.namespace, "port-forward", f"svc/{args.deployment}", f"{args.local_port}:8000"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        async def first_token() -> float:
            url = args.base_url.rstrip("/") + "/v1/chat/completions"
            async with httpx.AsyncClient(timeout=120) as client:
                while True:
                    result = await one_request(client, url, args.model, "Say hello.", 16, False)
                    if result.ok:
                        return time.monotonic() - t0
                    await asyncio.sleep(0.5)

        t_token = asyncio.run(asyncio.wait_for(first_token(), timeout=300))
        print(f"first token after {t_token:.1f}s")
    finally:
        if pf:
            pf.terminate()
        if keda:
            kubectl("-n", args.namespace, "annotate", "scaledobject", args.deployment, f"{PAUSE}-", check=False)

    out = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": args.model,
        "gpu_nodes_at_scale_up": nodes_at_start,
        "includes_node_provisioning": nodes_at_start == 0,
        "time_to_ready_s": round(t_ready, 1),
        "time_to_first_token_s": round(t_token, 1),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
