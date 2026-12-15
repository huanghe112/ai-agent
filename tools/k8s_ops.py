"""Kubernetes helpers used by Pipeline stages (not Agent tools)."""

from __future__ import annotations

import json
import time
from typing import Any

from tools._subprocess import run
from tools.kubectl import KUBECTL_MOCK


def _kubectl_json(resource: str, name: str, namespace: str) -> dict[str, Any] | None:
    out = run(
        ["kubectl", "get", resource, name, "-n", namespace, "-o", "json"],
        timeout=30,
    )
    if "[exit_code] 0" not in out:
        return None
    try:
        raw = out.split("[stdout]", 1)[-1].split("[stderr]", 1)[0].strip()
        return json.loads(raw)
    except (json.JSONDecodeError, IndexError):
        return None


def capture_deployment_state(
    deployment: str,
    namespace: str,
    container: str | None = None,
) -> dict[str, Any]:
    """Snapshot revision + image before mutating deployment (for rollout undo)."""
    if KUBECTL_MOCK:
        return {"revision": "0", "image": "", "mock": True}

    data = _kubectl_json("deployment", deployment, namespace)
    if not data:
        return {}

    revision = (
        data.get("metadata", {})
        .get("annotations", {})
        .get("deployment.kubernetes.io/revision", "")
    )
    image = ""
    for c in (
        data.get("spec", {})
        .get("template", {})
        .get("spec", {})
        .get("containers", [])
    ):
        if container and c.get("name") != container:
            continue
        image = c.get("image", "")
        break

    return {"revision": revision, "image": image, "namespace": namespace}


def rollout_undo(
    deployment: str,
    namespace: str,
    *,
    to_revision: str | None = None,
) -> str:
    """Revert deployment to previous (or specific) revision."""
    if KUBECTL_MOCK:
        return f"[MOCK] rollout undo deployment/{deployment} in {namespace}"

    cmd = [
        "kubectl", "rollout", "undo",
        f"deployment/{deployment}",
        "-n", namespace,
    ]
    if to_revision:
        cmd.append(f"--to-revision={to_revision}")
    return run(cmd, timeout=120)


def resolve_service_url(
    service_name: str,
    namespace: str = "default",
    *,
    port: int = 8000,
    wait_seconds: int = 90,
) -> str | None:
    """Wait for LoadBalancer / NodePort and return http://host:port."""
    info = get_access_urls(service_name, namespace, port=port, wait_seconds=wait_seconds)
    return info.get("external_url")


def get_access_urls(
    service_name: str,
    namespace: str,
    *,
    port: int = 8000,
    wait_seconds: int = 90,
) -> dict[str, Any]:
    """Resolve external + in-cluster access hints for a Service."""
    preferred_ports = [port, 8080, 8000, 80]
    in_cluster = f"http://{service_name}.{namespace}.svc.cluster.local:{port}"

    if KUBECTL_MOCK:
        return {
            "external_url": f"http://localhost:{port}",
            "in_cluster_url": in_cluster,
            "service_type": "LoadBalancer",
            "service_port": port,
        }

    deadline = time.time() + wait_seconds
    last_type = "ClusterIP"
    last_svc_port = port

    while time.time() < deadline:
        data = _kubectl_json("svc", service_name, namespace)
        if not data:
            time.sleep(3)
            continue

        spec = data.get("spec", {})
        status = data.get("status", {})
        last_type = spec.get("type", "ClusterIP")
        ports = spec.get("ports") or []

        svc_port = port
        for p in ports:
            if p.get("port") in preferred_ports or p.get("targetPort") in preferred_ports:
                svc_port = int(p.get("port", port))
                break
        else:
            if ports:
                svc_port = int(ports[0].get("port", port))
        last_svc_port = svc_port
        in_cluster = f"http://{service_name}.{namespace}.svc.cluster.local:{svc_port}"

        if last_type == "LoadBalancer":
            ingress = status.get("loadBalancer", {}).get("ingress") or []
            if ingress:
                host = ingress[0].get("ip") or ingress[0].get("hostname")
                if host and host not in ("<pending>",):
                    ext_host = "127.0.0.1" if host == "localhost" else host
                    return {
                        "external_url": f"http://{ext_host}:{svc_port}",
                        "in_cluster_url": in_cluster,
                        "service_type": last_type,
                        "service_port": svc_port,
                    }

        if last_type == "NodePort":
            for p in ports:
                np = p.get("nodePort")
                if np:
                    return {
                        "external_url": f"http://127.0.0.1:{np}",
                        "in_cluster_url": in_cluster,
                        "service_type": last_type,
                        "service_port": svc_port,
                        "node_port": np,
                    }

        time.sleep(3)

    return {
        "external_url": None,
        "in_cluster_url": in_cluster,
        "service_type": last_type,
        "service_port": last_svc_port,
        "note": "no external LB/NodePort — use in-cluster URL or kubectl port-forward",
    }


def get_deployment_container_port(
    deployment: str,
    namespace: str,
    container: str | None = None,
) -> int | None:
    """Read containerPort from live Deployment (matches Jenkins / cluster truth)."""
    if KUBECTL_MOCK:
        return None
    data = _kubectl_json("deployment", deployment, namespace)
    if not data:
        return None
    try:
        containers = (
            data.get("spec", {})
            .get("template", {})
            .get("spec", {})
            .get("containers", [])
        )
        for c in containers:
            if container and c.get("name") != container:
                continue
            ports = c.get("ports") or []
            if ports:
                return int(ports[0].get("containerPort", 0)) or None
        return None
    except (json.JSONDecodeError, IndexError, TypeError, ValueError):
        return None


def probe_pod_health(
    deployment: str,
    namespace: str,
    *,
    port: int,
    health_path: str = "/healthz",
    container: str | None = None,
) -> tuple[bool, str]:
    """HTTP health check inside the pod (avoids bogus localhost:8000 on dev machine)."""
    if KUBECTL_MOCK:
        return True, "[MOCK] in-cluster health ok"

    url = f"http://127.0.0.1:{port}{health_path}"

    probes = [
        (
            "python",
            f"python -c \"import urllib.request; r=urllib.request.urlopen('{url}'); "
            f"print(r.read().decode())\"",
        ),
        ("wget", f"wget -qO- {url}"),
        ("curl", f"curl -sf {url}"),
    ]
    last = ""
    for name, cmd in probes:
        out = run(
            [
                "kubectl", "exec", f"deployment/{deployment}",
                "-n", namespace,
                *(["-c", container] if container else []),
                "--", "sh", "-c", cmd,
            ],
            timeout=45,
        )
        last = out
        if "[exit_code] 0" not in out:
            continue
        body = ""
        for line in out.splitlines():
            if line.strip() and not line.startswith("["):
                body += line
        if body:
            return True, body[:500]
        return True, f"[OK] {name} probe {url}"

    return False, last[-800:]


def ensure_registry_secret(
    namespace: str,
    registry: str,
    username: str,
    password: str,
    secret_name: str = "harbor-pull-secret",
) -> str:
    """Create/update docker-registry secret so K8s can pull from private Harbor."""
    if KUBECTL_MOCK:
        return f"[MOCK] ensured imagePullSecret {secret_name} in {namespace}"

    import subprocess

    from tools._subprocess import SHELL_ENCODING

    import base64
    import json
    auth = base64.b64encode(f"{username}:{password}".encode()).decode()
    docker_cfg = json.dumps({"auths": {registry: {"auth": auth}}})
    secret = {
        "apiVersion": "v1", "kind": "Secret",
        "metadata": {"name": secret_name, "namespace": namespace},
        "type": "kubernetes.io/dockerconfigjson",
        "data": {".dockerconfigjson": base64.b64encode(docker_cfg.encode()).decode()},
    }
    apply = subprocess.run(
        ["kubectl", "apply", "-f", "-", "-n", namespace],
        input=json.dumps(secret),
        capture_output=True, text=True, timeout=30,
        encoding=SHELL_ENCODING, errors="replace",
    )
    if apply.returncode != 0:
        return "[Error] Applying registry secret failed; check namespace and RBAC."
    return f"[OK] imagePullSecret {secret_name} in namespace {namespace}"


def apply_manifests(
    manifest_paths: list[str],
    namespace: str,
) -> str:
    """kubectl apply -f each manifest in namespace."""
    if KUBECTL_MOCK:
        return f"[MOCK] applied {len(manifest_paths)} manifest(s) in {namespace}"

    lines: list[str] = []
    for m in manifest_paths:
        out = run(
            ["kubectl", "apply", "-f", m, "-n", namespace],
            timeout=60,
        )
        lines.append(out)
    return "\n".join(lines)
