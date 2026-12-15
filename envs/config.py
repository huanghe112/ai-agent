"""Per-environment deployment policy (dev / staging / prod).

Fill company-specific values in `.env` — see `.env.example`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class EnvConfig:
    name: str
    deploy_strategy: str          # docker_local | kubernetes
    push_enabled: bool            # Harbor / registry push
    k8s_namespace: str = "default"
    service_type: str = "LoadBalancer"  # hint for manifest patches
    rollback_on_verify_fail: bool = True


def _harbor_registry() -> str:
    """e.g. harbor.company.com (no scheme, no trailing slash)."""
    return (os.getenv("HARBOR_REGISTRY") or "").strip().rstrip("/")


def _harbor_project() -> str:
    return (os.getenv("HARBOR_PROJECT") or "library").strip().strip("/")


def get_env_config(env: str) -> EnvConfig:
    env = (env or "dev").lower()
    registry = _harbor_registry()

    if env == "dev":
        return EnvConfig(
            name="dev",
            deploy_strategy="docker_local",
            push_enabled=False,
            k8s_namespace=os.getenv("K8S_NAMESPACE_DEV", "default"),
            rollback_on_verify_fail=False,
        )

    if env == "staging":
        return EnvConfig(
            name="staging",
            deploy_strategy="kubernetes",
            push_enabled=bool(registry) or os.getenv("PUSH_ENABLED", "").lower() in {"1", "true", "yes"},
            k8s_namespace=os.getenv("K8S_NAMESPACE_STAGING", "agent-demo"),
            rollback_on_verify_fail=True,
        )

    if env == "prod":
        return EnvConfig(
            name="prod",
            deploy_strategy="kubernetes",
            push_enabled=True,  # prod should always push when registry configured
            k8s_namespace=os.getenv("K8S_NAMESPACE_PROD", "agent-demo"),
            rollback_on_verify_fail=True,
        )

    # unknown env → conservative dev-like
    return EnvConfig(
        name=env,
        deploy_strategy="docker_local",
        push_enabled=False,
    )


def registry_image_ref(service_name: str, local_image_ref: str) -> str:
    """Map local `ci-hello:tag` → `harbor.example.com/project/ci-hello:tag`."""
    registry = _harbor_registry()
    project = _harbor_project()
    if not registry:
        return local_image_ref
    # Preserve tag from local ref
    if ":" in local_image_ref:
        _, tag = local_image_ref.rsplit(":", 1)
    else:
        tag = "latest"
    return f"{registry}/{project}/{service_name}:{tag}"


def harbor_credentials() -> tuple[str, str]:
    return (
        (os.getenv("HARBOR_USERNAME") or "").strip(),
        (os.getenv("HARBOR_PASSWORD") or "").strip(),
    )
