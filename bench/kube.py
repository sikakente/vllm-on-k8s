"""Thin kubectl helpers. Shelling out keeps the harness free of cluster client libraries."""

from __future__ import annotations

import json
import subprocess


def kubectl(*args: str, check: bool = True) -> str:
    proc = subprocess.run(["kubectl", *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def kubectl_json(*args: str) -> dict:
    return json.loads(kubectl(*args, "-o", "json"))


def ready_pods(namespace: str, selector: str) -> list[str]:
    data = kubectl_json("-n", namespace, "get", "pods", "-l", selector)
    names = []
    for pod in data.get("items", []):
        if pod["metadata"].get("deletionTimestamp"):
            continue
        conditions = pod.get("status", {}).get("conditions", [])
        if any(c["type"] == "Ready" and c["status"] == "True" for c in conditions):
            names.append(pod["metadata"]["name"])
    return names


def all_pods(namespace: str, selector: str) -> list[str]:
    data = kubectl_json("-n", namespace, "get", "pods", "-l", selector)
    return [p["metadata"]["name"] for p in data.get("items", [])]
