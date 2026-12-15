"""kubectl tools — mock by default, real when KUBECTL_MOCK=false.

Why mock?
  Day 3 strategy: user has Docker but no K8s cluster. We still want to
  exercise the agent's "deploy via manifest" reasoning, so we accept real
  YAML manifests, parse out kind/name, and simulate plausible kubectl output.

To switch to real kubectl:
  1. Install kubectl + a cluster (kind / minikube / cloud).
  2. Set KUBECTL_MOCK=false in .env.
  3. Make sure `kubectl version --short` succeeds in your shell.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from agent.tool import tool

from ._subprocess import run


KUBECTL_MOCK = os.getenv("KUBECTL_MOCK", "true").lower() in {"1", "true", "yes"}


# Mock-mode in-memory state. Survives across tool calls within ONE Agent run
# (since the Python process stays alive). Cleared when the process restarts.
_mock_state: dict[str, dict] = {}


def _extract_field(yaml_text: str, field: str) -> str:
    """Pull the FIRST occurrence of `field: value` from a manifest.

    Good enough for `kind:` and the top-level `metadata.name:` in k8s YAML
    without pulling in a yaml dependency.
    """
    m = re.search(rf"^\s*{field}\s*:\s*([^\s#]+)", yaml_text, re.MULTILINE)
    return m.group(1) if m else "unknown"


def _split_manifests(yaml_text: str) -> list[str]:
    """Split a multi-doc YAML on `---` separators."""
    return [doc for doc in re.split(r"^---\s*$", yaml_text, flags=re.MULTILINE) if doc.strip()]


# ----------------------------- kubectl apply -------------------------------

@tool(
    name="kubectl_apply",
    description=(
        "Apply a Kubernetes manifest file (kubectl apply -f <file>). "
        "Supports multi-document YAML. In MOCK mode (default), parses the file "
        "and simulates a successful apply without contacting a real cluster."
    ),
    parameters={
        "type": "object",
        "properties": {
            "manifest": {
                "type": "string",
                "description": "Path to the YAML manifest, e.g. 'ci-hello/k8s/deployment.yaml'.",
            },
        },
        "required": ["manifest"],
        "additionalProperties": False,
    },
)
def kubectl_apply(manifest: str) -> str:
    p = Path(manifest)
    if not p.exists():
        return f"[Error] Manifest not found: {manifest}"

    if not KUBECTL_MOCK:
        cmd = ["kubectl", "apply", "-f", str(p)]
        ns = os.getenv("K8S_APPLY_NAMESPACE", "").strip()
        if ns:
            cmd += ["-n", ns]
        return run(cmd, timeout=60)

    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = p.read_text(encoding="utf-8", errors="replace")

    lines = ["[MOCK kubectl apply]"]
    for doc in _split_manifests(text):
        kind = _extract_field(doc, "kind")
        name = _extract_field(doc, "name")
        key = f"{kind}/{name}"
        _mock_state[key] = {
            "kind": kind,
            "name": name,
            "manifest": str(p),
            "applied_at": time.time(),
        }
        lines.append(f"  {kind.lower()}.apps/{name} configured  (source: {manifest})")
    return "\n".join(lines)


# ------------------------- kubectl rollout status --------------------------

@tool(
    name="kubectl_rollout_status",
    description=(
        "Wait for a Deployment's rollout to complete. In MOCK mode, succeeds "
        "instantly if the deployment was previously applied in this run; "
        "otherwise reports 'not found'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "deployment": {
                "type": "string",
                "description": "Deployment name, e.g. 'ci-hello'.",
            },
            "timeout": {
                "type": "integer",
                "description": "Wait timeout in seconds. Default 60.",
            },
        },
        "required": ["deployment"],
        "additionalProperties": False,
    },
)
def kubectl_rollout_status(
    deployment: str,
    timeout: int = 60,
    namespace: str = "default",
) -> str:
    if not KUBECTL_MOCK:
        return run(
            [
                "kubectl",
                "rollout",
                "status",
                f"deployment/{deployment}",
                "-n",
                namespace,
                f"--timeout={timeout}s",
            ],
            timeout=timeout + 30,
        )

    if f"Deployment/{deployment}" not in _mock_state:
        return (
            f"[MOCK] Error from server (NotFound): "
            f"deployments.apps '{deployment}' not found"
        )
    return (
        f"[MOCK] Waiting for deployment '{deployment}' rollout...\n"
        f"[MOCK] deployment '{deployment}' successfully rolled out"
    )


# --------------------------- kubectl get pods -----------------------------

@tool(
    name="kubectl_get_pods",
    description=(
        "List pods, optionally filtered by label selector. In MOCK mode, "
        "returns fake pods derived from applied Deployments in this run."
    ),
    parameters={
        "type": "object",
        "properties": {
            "selector": {
                "type": "string",
                "description": "Label selector, e.g. 'app=ci-hello'. Optional.",
            },
        },
        "additionalProperties": False,
    },
)
def kubectl_get_pods(selector: str | None = None, namespace: str = "default") -> str:
    if not KUBECTL_MOCK:
        cmd = ["kubectl", "get", "pods", "-n", namespace, "-o", "wide"]
        if selector:
            cmd += ["-l", selector]
        return run(cmd, timeout=30)

    deployments = [v for v in _mock_state.values() if v["kind"] == "Deployment"]
    if not deployments:
        return "[MOCK] No resources found in default namespace."

    rows = [f"{'NAME':<32}{'READY':<8}{'STATUS':<12}{'AGE'}"]
    now = time.time()
    for d in deployments:
        base = d["name"]
        age_s = max(1, int(now - d["applied_at"]))
        healthy = _mock_pod_healthy(base)
        status = "Running" if healthy else "CrashLoopBackOff"
        ready = "1/1" if healthy else "0/1"
        for i in range(2):  # assume 2 replicas
            pod = f"{base}-{abs(hash(base + str(i))) % 100000:05d}-{('abcdef'[i % 6]) * 3}"
            rows.append(f"{pod:<32}{ready:<8}{status:<12}{age_s}s")
    return "[MOCK kubectl get pods]\n" + "\n".join(rows)


def _mock_deployment_manifest_path(deployment: str) -> Path | None:
    key = f"Deployment/{deployment}"
    if key not in _mock_state:
        return None
    mp = _mock_state[key].get("manifest")
    return Path(mp) if mp else None


def _mock_pod_healthy(deployment: str) -> bool:
    """Mock healing demo: pod is unhealthy until Deployment yaml mentions DB_HOST."""
    p = _mock_deployment_manifest_path(deployment)
    if p is None or not p.exists():
        return True
    try:
        return "DB_HOST" in p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True


# ------------------------- kubectl describe pod -----------------------------

@tool(
    name="kubectl_describe_pod",
    description=(
        "Describe the first pod for a deployment (kubectl describe pod). "
        "Use after apply when pods may be CrashLoopBackOff. Shows Events and "
        "container state — critical for diagnosing missing env vars, bad image, etc."
    ),
    parameters={
        "type": "object",
        "properties": {
            "deployment": {
                "type": "string",
                "description": "Deployment name (pods selected via label app=<deployment>).",
            },
            "namespace": {
                "type": "string",
                "description": "Kubernetes namespace. Default 'default'.",
            },
        },
        "required": ["deployment"],
        "additionalProperties": False,
    },
)
def kubectl_describe_pod(deployment: str, namespace: str = "default") -> str:
    if not KUBECTL_MOCK:
        pod = run(
            [
                "kubectl", "get", "pods",
                "-n", namespace,
                "-l", f"app={deployment}",
                "-o", "jsonpath={.items[0].metadata.name}",
            ],
            timeout=30,
        )
        if "[exit_code] 0" not in pod or not pod.split("[stdout]")[-1].strip().split("\n")[0]:
            return f"[Error] No pod found for deployment {deployment}: {pod}"
        pod_name = ""
        for line in pod.splitlines():
            if line.strip() and not line.startswith("["):
                pod_name = line.strip()
                break
        if not pod_name:
            return f"[Error] Could not parse pod name: {pod}"
        return run(["kubectl", "describe", "pod", pod_name, "-n", namespace], timeout=60)

    if f"Deployment/{deployment}" not in _mock_state:
        return f"[MOCK] No deployment '{deployment}' found."

    if _mock_pod_healthy(deployment):
        return (
            f"[MOCK kubectl describe pod]\n"
            f"Name:         {deployment}-mock-00001-abc\n"
            f"Status:       Running\n"
            f"Containers:\n"
            f"  {deployment}:\n"
            f"    State:      Running\n"
            f"Events:\n"
            f"  Normal  Started  pod started successfully"
        )

    return (
        f"[MOCK kubectl describe pod]\n"
        f"Name:         {deployment}-mock-00001-abc\n"
        f"Status:       Running\n"
        f"Containers:\n"
        f"  {deployment}:\n"
        f"    State:          Waiting\n"
        f"      Reason:       CrashLoopBackOff\n"
        f"    Last State:     Terminated\n"
        f"      Reason:       Error\n"
        f"      Exit Code:    1\n"
        f"Events:\n"
        f"  Warning  BackOff   Back-off restarting failed container\n"
        f"  Warning  Failed    Error: required environment variable DB_HOST is not set\n"
        f"  Normal   Pulled    Container image already present"
    )


# ----------------------------- kubectl logs ---------------------------------

@tool(
    name="kubectl_logs",
    description="Fetch logs from a pod for the given deployment (last 100 lines).",
    parameters={
        "type": "object",
        "properties": {
            "deployment": {
                "type": "string",
                "description": "Deployment name (label app=<deployment>).",
            },
            "lines": {
                "type": "integer",
                "description": "Tail lines. Default 100.",
            },
            "namespace": {
                "type": "string",
                "description": "Namespace. Default 'default'.",
            },
        },
        "required": ["deployment"],
        "additionalProperties": False,
    },
)
def kubectl_logs(
    deployment: str,
    lines: int = 100,
    namespace: str = "default",
) -> str:
    if not KUBECTL_MOCK:
        pod = run(
            [
                "kubectl", "get", "pods",
                "-n", namespace,
                "-l", f"app={deployment}",
                "-o", "jsonpath={.items[0].metadata.name}",
            ],
            timeout=30,
        )
        pod_name = ""
        for line in pod.splitlines():
            if line.strip() and not line.startswith("["):
                pod_name = line.strip()
                break
        if not pod_name:
            return f"[Error] No pod for deployment {deployment}"
        return run(
            ["kubectl", "logs", pod_name, "-n", namespace, f"--tail={lines}"],
            timeout=30,
        )

    if _mock_pod_healthy(deployment):
        return (
            f"[MOCK kubectl logs]\n"
            f"INFO:     Started server process\n"
            f"INFO:     Uvicorn running on http://0.0.0.0:8000\n"
        )
    return (
        f"[MOCK kubectl logs]\n"
        f"Traceback (most recent call last):\n"
        f"  File \"app.py\", line 12, in <module>\n"
        f"    db = os.environ['DB_HOST']\n"
        f"KeyError: 'DB_HOST'\n"
        f"ERROR: Application failed to start — set DB_HOST environment variable"
    )
