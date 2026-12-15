"""Deterministic healing rules — run BEFORE LLM to save cost and stabilize demos.

Policy (see HEALING_USE_RULES / HEALING_USE_LLM in .env):
  1. Rules first for known patterns (port conflict, mock DB_HOST, …)
  2. LLM only for: build failures, unknown deploy errors, unclassified crashes
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from tools.docker import docker_stop


def rules_enabled() -> bool:
    return os.getenv("HEALING_USE_RULES", "true").lower() in {"1", "true", "yes"}


def llm_enabled() -> bool:
    return os.getenv("HEALING_USE_LLM", "true").lower() in {"1", "true", "yes"}


@dataclass
class RuleOutcome:
    fixed: bool
    rule_id: str
    message: str


# ------------------------------------------------------------------ deploy docker
_PORT_BUSY_MARKERS = (
    "port is already allocated",
    "ports are not available",
    "bind: only one usage",
    "address already in use",
)


def _is_port_busy(output: str) -> bool:
    low = (output or "").lower()
    return any(m in low for m in _PORT_BUSY_MARKERS)


def try_deploy_docker_port_conflict(
    output: str,
    *,
    container_name: str,
) -> RuleOutcome | None:
    low = (output or "").lower()
    if not any(m in low for m in _PORT_BUSY_MARKERS):
        return None
    stop_out = docker_stop(name=container_name)
    ok = "[exit_code] 0" in stop_out
    return RuleOutcome(
        fixed=ok,
        rule_id="docker_port_busy",
        message=f"rule: stop container {container_name} to free host port ({stop_out[-80:]})",
    )


# ------------------------------------------------------------------ deploy k8s (mock / pattern)
def try_k8s_missing_db_host(
    manifests: list[str],
    describe: str,
    pods: str,
    logs: str,
) -> RuleOutcome | None:
    blob = f"{describe}\n{pods}\n{logs}"
    if "crashloopbackoff" not in blob.lower():
        return None
    if "db_host" not in blob.lower():
        return None

    deployment_paths = [
        Path(m) for m in manifests if "deployment" in m.lower() and Path(m).is_file()
    ]
    if not deployment_paths:
        return None

    p = deployment_paths[0]
    text = p.read_text(encoding="utf-8", errors="replace")
    if re.search(r"name:\s*DB_HOST", text):
        return RuleOutcome(
            fixed=True,
            rule_id="k8s_db_host_already_set",
            message="rule: DB_HOST already present in deployment manifest",
        )

    new_text, n = re.subn(
        r"(        - name: \S+\n)(          image:)",
        r"\1          env:\n"
        r"            - name: DB_HOST\n"
        r"              value: localhost\n"
        r"\2",
        text,
        count=1,
    )
    if n == 0:
        return None

    p.write_text(new_text, encoding="utf-8")
    return RuleOutcome(
        fixed=True,
        rule_id="k8s_inject_db_host",
        message=f"rule: injected DB_HOST env into {p.name}",
    )


def should_invoke_llm_deploy_docker(output: str, logs: str) -> bool:
    if not llm_enabled():
        return False
    if rules_enabled() and _is_port_busy(output):
        return False
    return True


def should_invoke_llm_deploy_k8s(
    describe: str,
    pods: str,
    logs: str,
    manifests: list[str],
) -> bool:
    if not llm_enabled():
        return False
    if rules_enabled():
        if try_k8s_missing_db_host(manifests, describe, pods, logs):
            return False
    return True


def should_invoke_llm_build(output: str) -> bool:
    if not llm_enabled():
        return False
    low = output.lower()
  # Infra / CLI errors — never LLM
    if any(
        x in low
        for x in (
            "registry-1.docker.io",
            'invalid argument "never" for "--pull"',
            "failed to resolve source metadata",
        )
    ):
        return False
    return True
