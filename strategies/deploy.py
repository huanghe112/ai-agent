"""DeployStage — deploy with Agent self-healing on runtime failures.

K8s path:
  apply → describe pod → if CrashLoopBackOff → Agent patches yaml → re-apply

Docker path:
  run container → if logs show crash → Agent fixes env/Dockerfile → re-run
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from envs.config import get_env_config, harbor_credentials
from pipeline.context import PipelineContext
from pipeline.events import EventEmitter
from pipeline.healing import StageHealer
from pipeline.healing_rules import (
    RuleOutcome,
    rules_enabled,
    should_invoke_llm_deploy_docker,
    should_invoke_llm_deploy_k8s,
    try_deploy_docker_port_conflict,
    try_k8s_missing_db_host,
)
from pipeline.stage import RetryPolicy, Stage, StageFailed, StageResult
from tools._subprocess import run as run_cmd
from tools.docker import docker_logs, docker_run, docker_stop
from tools.k8s_ops import (
    apply_manifests,
    capture_deployment_state,
    ensure_registry_secret,
    get_access_urls,
    get_deployment_container_port,
    rollout_undo,
)
from tools.kubectl import (
    KUBECTL_MOCK,
    kubectl_apply,
    kubectl_describe_pod,
    kubectl_get_pods,
    kubectl_logs,
    kubectl_rollout_status,
)


_DEPLOY_HEALING_MAX = int(os.getenv("DEPLOY_HEALING_MAX", "3"))


class DeployStage(Stage):
    name = "deploy"
    description = "部署服务（运行时失败时 Agent 诊断并修复后重试）"
    retry_policy = RetryPolicy(max_attempts=1)

    def run(self, ctx: PipelineContext, emit: EventEmitter) -> StageResult:
        if not ctx.image_ref:
            raise StageFailed("deploy: ctx.image_ref is empty")

        strategy = ctx.repo_meta.deploy_strategy
        if strategy == "docker_local":
            return self._deploy_docker_local(ctx, emit)
        if strategy == "kubernetes":
            return self._deploy_kubernetes(ctx, emit)
        raise StageFailed(f"unsupported deploy_strategy: {strategy}")

    def rollback(self, ctx: PipelineContext, emit: EventEmitter) -> None:
        strategy = ctx.repo_meta.deploy_strategy
        if strategy == "docker_local" and ctx.deploy_ref:
            emit("stage_log", stage=self.name, message=f"docker rm -f {ctx.deploy_ref}")
            subprocess.run(
                ["docker", "rm", "-f", ctx.deploy_ref],
                capture_output=True,
                timeout=20,
            )
        elif strategy == "kubernetes":
            self._k8s_rollout_undo(ctx, emit, reason="pipeline rollback")

    def _k8s_rollout_undo(
        self,
        ctx: PipelineContext,
        emit: EventEmitter,
        *,
        reason: str = "rollback",
    ) -> None:
        if KUBECTL_MOCK:
            emit("stage_log", stage=self.name, message=f"[MOCK] rollout undo ({reason})")
            return
        if not (
            ctx.artifacts.get("k8s_deploy_applied")
            or ctx.artifacts.get("k8s_image_updated")
        ):
            emit(
                "stage_log",
                stage=self.name,
                level="warn",
                message=f"skip rollout undo ({reason}): no cluster change recorded",
            )
            return
        namespace = str(ctx.artifacts.get("k8s_namespace", "agent-demo"))
        deployment = ctx.deploy_ref or ctx.service_name
        pre = ctx.artifacts.get("k8s_pre_deploy") or {}
        emit(
            "stage_log",
            stage=self.name,
            message=(
                f"rollback ({reason}): kubectl rollout undo deployment/{deployment} "
                f"-n {namespace} (was rev={pre.get('revision')})"
            ),
        )
        undo_out = rollout_undo(deployment, namespace)
        emit("stage_log", stage=self.name, message=undo_out)
        if "[exit_code] 0" in undo_out:
            status = kubectl_rollout_status(
                deployment=deployment,
                timeout=int(os.getenv("K8S_ROLLOUT_TIMEOUT", "300")),
                namespace=namespace,
            )
            emit("stage_log", stage=self.name, message=status)

    # --------------------------------------------------- docker_local
    def _deploy_docker_local(self, ctx: PipelineContext, emit: EventEmitter) -> StageResult:
        port = ctx.repo_meta.suggested_port or 8000
        container_name = f"{ctx.service_name}-app"
        port_map = f"{port}:{port}"
        last_err = ""

        for heal_round in range(_DEPLOY_HEALING_MAX + 1):
            emit(
                "stage_log",
                stage=self.name,
                message=f"docker run {ctx.image_ref} (attempt {heal_round + 1})",
            )
            output = docker_run(
                image=ctx.image_ref,
                name=container_name,
                port=port_map,
            )

            if "[exit_code] 0" not in output:
                last_err = output[-400:]
                if heal_round >= _DEPLOY_HEALING_MAX:
                    raise StageFailed(f"docker run failed: {last_err}")
            else:
                time.sleep(2)
                logs = docker_logs(name=container_name, lines=80)
                if "error" not in logs.lower() and "traceback" not in logs.lower():
                    ctx.deploy_ref = container_name
                    ctx.service_url = f"http://localhost:{port}"
                    return StageResult(
                        outputs={
                            "deploy_ref": container_name,
                            "service_url": ctx.service_url,
                            "healing_rounds": heal_round,
                        },
                        summary=f"container {container_name} at {ctx.service_url}",
                    )
                last_err = logs[-600:]

            if heal_round >= _DEPLOY_HEALING_MAX:
                break

            if rules_enabled():
                rule = try_deploy_docker_port_conflict(
                    output, container_name=container_name
                )
                if rule:
                    self._emit_rule(emit, heal_round, rule)
                    if rule.fixed:
                        continue

            if not should_invoke_llm_deploy_docker(output, last_err):
                raise StageFailed(
                    f"deploy failed (LLM healing disabled or rule-eligible error):\n{last_err}"
                )

            healed = self._run_docker_healing(
                ctx,
                emit,
                heal_round,
                f"""Container '{container_name}' failed or crashed.

## docker run output
{output[-500:]}

## container logs
{last_err}

Fix Dockerfile or suggest env vars. For missing env, you may document needed -e flags.
Use write_text_file if Dockerfile needs changes. End with HEALING_DONE.""",
            )
            if not healed:
                emit(
                    "stage_log",
                    stage=self.name,
                    level="warn",
                    message="docker healing incomplete — retrying run",
                )
            docker_stop(name=container_name)

        raise StageFailed(f"deploy failed after healing: {last_err}")

    # --------------------------------------------------- kubernetes
    def _deploy_kubernetes(self, ctx: PipelineContext, emit: EventEmitter) -> StageResult:
        repo = Path(ctx.repo_path or ".")
        k8s_dir = repo / "k8s"
        manifests = sorted(
            str(p) for p in k8s_dir.iterdir()
            if p.suffix in {".yaml", ".yml"}
        ) if k8s_dir.is_dir() else []

        if not manifests:
            raise StageFailed("deploy: no k8s manifests under repo/k8s/")

        self._patch_image_in_manifests(manifests, ctx.image_ref, emit)
        deployment_name = ctx.service_name
        port = ctx.repo_meta.suggested_port or 8000
        namespace = str(ctx.artifacts.get("k8s_namespace", "agent-demo"))
        deploy_mode = os.getenv("K8S_DEPLOY_MODE", "set_image").strip().lower()
        container_name = os.getenv("K8S_CONTAINER_NAME", deployment_name)
        remote_image = ctx.image_ref
        if ctx.artifacts.get("registry_image_ref"):
            remote_image = str(ctx.artifacts["registry_image_ref"])

        emit(
            "stage_log",
            stage=self.name,
            message=f"k8s namespace={namespace} deploy_mode={deploy_mode}",
        )

        # Private Harbor → cluster needs pull secret
        if (
            not KUBECTL_MOCK
            and ctx.image_ref
            and "/" in ctx.image_ref
        ):
            user, pw = harbor_credentials()
            registry_host = ctx.image_ref.split("/")[0]
            secret_name = os.getenv("HARBOR_SECRET_NAME", "harbor-pull-secret")
            if user and pw:
                sec_out = ensure_registry_secret(
                    namespace, registry_host, user, pw, secret_name
                )
                emit("stage_log", stage=self.name, message=sec_out)
                if deploy_mode != "set_image":
                    self._patch_image_pull_secrets(manifests, secret_name, emit)
                elif sec_out.startswith("[Error]"):
                    emit(
                        "stage_log",
                        stage=self.name,
                        level="warn",
                        message=(
                            "imagePullSecret create failed — continuing set_image "
                            "(cluster may already have pull secret like Jenkins)"
                        ),
                    )
            else:
                emit(
                    "stage_log",
                    stage=self.name,
                    level="warn",
                    message="no Harbor credentials — skip imagePullSecret (may ImagePullBackOff)",
                )

        for heal_round in range(_DEPLOY_HEALING_MAX + 1):
            if deploy_mode == "set_image":
                pre_state = capture_deployment_state(
                    deployment_name, namespace, container_name
                )
                ctx.remember("k8s_pre_deploy", pre_state)
                ctx.remember("k8s_namespace", namespace)
                emit(
                    "stage_log",
                    stage=self.name,
                    message=(
                        f"kubectl set image deployment/{deployment_name} "
                        f"{container_name}={remote_image} -n {namespace} "
                        f"(prev revision={pre_state.get('revision')})"
                    ),
                )
                set_out = self._kubectl_set_image(
                    deployment_name, container_name, remote_image, namespace
                )
                emit("stage_log", stage=self.name, message=set_out)
                if self._kubectl_failed(set_out):
                    self._k8s_rollout_undo(ctx, emit, reason="set image failed")
                    raise StageFailed(
                        f"kubectl set image failed in namespace {namespace}:\n"
                        f"{set_out[-600:]}"
                    )
                ctx.remember("k8s_image_updated", True)
            else:
                for m in manifests:
                    emit(
                        "stage_log",
                        stage=self.name,
                        message=f"kubectl apply -f {m} -n {namespace}",
                    )
                    if KUBECTL_MOCK:
                        out = kubectl_apply(manifest=m)
                    else:
                        out = run_cmd(
                            ["kubectl", "apply", "-f", m, "-n", namespace],
                            timeout=60,
                        )
                    emit("stage_log", stage=self.name, message=out)
                    if self._kubectl_failed(out):
                        raise StageFailed(
                            f"kubectl apply failed in namespace {namespace}:\n"
                            f"{out[-600:]}"
                        )

            emit("stage_log", stage=self.name, message="kubectl rollout status")
            rollout_timeout = int(os.getenv("K8S_ROLLOUT_TIMEOUT", "300"))
            rollout = kubectl_rollout_status(
                deployment=deployment_name,
                timeout=rollout_timeout,
                namespace=namespace,
            )
            emit("stage_log", stage=self.name, message=rollout)
            if self._kubectl_failed(rollout):
                self._k8s_rollout_undo(ctx, emit, reason="rollout failed")
                raise StageFailed(
                    f"rollout failed in namespace {namespace}:\n{rollout[-600:]}"
                )

            pods = kubectl_get_pods(
                selector=f"app={deployment_name}",
                namespace=namespace,
            )
            describe = kubectl_describe_pod(
                deployment=deployment_name,
                namespace=namespace,
            )
            logs = kubectl_logs(
                deployment=deployment_name,
                lines=60,
                namespace=namespace,
            )

            unhealthy = (
                "CrashLoopBackOff" in describe
                or "CrashLoopBackOff" in pods
                or "Error" in describe
                and "DB_HOST" in describe
            )

            if not unhealthy:
                ctx.deploy_ref = deployment_name
                ctx.remember("k8s_deploy_applied", True)
                live_port = get_deployment_container_port(
                    deployment_name, namespace, container_name
                )
                if live_port:
                    port = live_port
                    ctx.remember("k8s_container_port", port)
                access = get_access_urls(
                    deployment_name,
                    namespace,
                    port=port,
                    wait_seconds=int(os.getenv("K8S_SVC_WAIT_SECONDS", "30")),
                )
                ctx.remember("access_urls", access)
                external = access.get("external_url")
                ctx.service_url = external or access.get("in_cluster_url") or (
                    f"k8s://{namespace}/{deployment_name}:{port}"
                )
                emit(
                    "stage_log",
                    stage=self.name,
                    message=(
                        f"deploy ok — external={external or 'n/a'} "
                        f"in-cluster={access.get('in_cluster_url')} "
                        f"(type={access.get('service_type')})"
                    ),
                )
                return StageResult(
                    outputs={
                        "deploy_ref": deployment_name,
                        "service_url": ctx.service_url,
                        "namespace": namespace,
                        "healing_rounds": heal_round,
                    },
                    summary=f"k8s deployment '{deployment_name}' healthy @ {ctx.service_url}",
                )

            if heal_round >= _DEPLOY_HEALING_MAX:
                self._k8s_rollout_undo(ctx, emit, reason="deploy healing exhausted")
                raise StageFailed(
                    f"deployment unhealthy after {_DEPLOY_HEALING_MAX} healing rounds.\n"
                    f"{describe[-400:]}"
                )

            if rules_enabled():
                rule = try_k8s_missing_db_host(manifests, describe, pods, logs)
                if rule:
                    self._emit_rule(emit, heal_round, rule)
                    if rule.fixed:
                        apply_out = apply_manifests(manifests, namespace)
                        emit("stage_log", stage=self.name, message=apply_out)
                        if KUBECTL_MOCK:
                            kubectl_apply(manifest=manifests[0] if manifests else "")
                        continue

            if not should_invoke_llm_deploy_k8s(describe, pods, logs, manifests):
                raise StageFailed(
                    "deployment unhealthy (LLM healing disabled or rule-handled pattern).\n"
                    f"{describe[-400:]}"
                )

            healed = self._run_deploy_healing(
                ctx,
                emit,
                heal_round,
                namespace,
                manifests,
                f"""Deployment '{deployment_name}' is UNHEALTHY (CrashLoopBackOff or missing env).

## kubectl describe pod
{describe}

## kubectl logs
{logs}

## kubectl get pods
{pods}

Repo path: {ctx.repo_path}
Manifests: {', '.join(manifests)}

Diagnose root cause. Patch k8s YAML under repo/k8s/ (add missing env like DB_HOST).
Use read_text_file / write_text_file. End with HEALING_DONE.""",
            )
            if healed and deploy_mode == "set_image":
                emit(
                    "stage_log",
                    stage=self.name,
                    message=f"healing done — kubectl apply patched manifests -n {namespace}",
                )
                apply_out = apply_manifests(manifests, namespace)
                emit("stage_log", stage=self.name, message=apply_out)
            elif not healed:
                emit(
                    "stage_log",
                    stage=self.name,
                    level="warn",
                    message="Agent healing did not finish with HEALING_DONE — skip apply",
                )

        raise StageFailed("deploy: unreachable")

    @staticmethod
    def _emit_rule(emit: EventEmitter, heal_round: int, rule: RuleOutcome) -> None:
        emit(
            "rule_healing",
            stage="deploy",
            round=heal_round + 1,
            rule_id=rule.rule_id,
            fixed=rule.fixed,
            message=rule.message,
        )

    def _run_deploy_healing(
        self,
        ctx: PipelineContext,
        emit: EventEmitter,
        heal_round: int,
        namespace: str,
        manifests: list[str],
        task: str,
    ) -> bool:
        emit(
            "agent_healing_start",
            stage=self.name,
            round=heal_round + 1,
            message="runtime failure — Agent diagnosing",
        )
        old_ns = os.environ.get("K8S_APPLY_NAMESPACE")
        os.environ["K8S_APPLY_NAMESPACE"] = namespace
        try:
            final = StageHealer(max_iterations=10).run(
                task,
                repo_path=ctx.repo_path or ".",
                tool_names=[
                    "kubectl_describe_pod",
                    "kubectl_logs",
                    "kubectl_get_pods",
                    "read_text_file",
                    "write_text_file",
                    "kubectl_apply",
                ],
                on_event=lambda ev: self._forward_healing(emit, ev),
            )
        finally:
            if old_ns is not None:
                os.environ["K8S_APPLY_NAMESPACE"] = old_ns
            else:
                os.environ.pop("K8S_APPLY_NAMESPACE", None)
        ok = StageHealer.succeeded(final)
        emit(
            "agent_healing_done",
            stage=self.name,
            round=heal_round + 1,
            succeeded=ok,
            message=final[:500],
        )
        return ok

    def _run_docker_healing(
        self,
        ctx: PipelineContext,
        emit: EventEmitter,
        heal_round: int,
        task: str,
    ) -> bool:
        emit(
            "agent_healing_start",
            stage=self.name,
            round=heal_round + 1,
            message="runtime failure — Agent diagnosing",
        )
        final = StageHealer(max_iterations=10).run(
            task,
            repo_path=ctx.repo_path or ".",
            tool_names=[
                "read_text_file",
                "write_text_file",
                "docker_logs",
                "docker_stop",
            ],
            on_event=lambda ev: self._forward_healing(emit, ev),
        )
        ok = StageHealer.succeeded(final)
        emit(
            "agent_healing_done",
            stage=self.name,
            round=heal_round + 1,
            succeeded=ok,
            message=final[:500],
        )
        return ok

    @staticmethod
    def _forward_healing(emit: EventEmitter, ev: dict) -> None:
        t = ev.get("type", "stage_log")
        payload = {k: v for k, v in ev.items() if k != "type"}
        payload["stage"] = "deploy"
        emit(t, **payload)

    @staticmethod
    def _kubectl_failed(output: str) -> bool:
        return "[exit_code] 0" not in output

    @staticmethod
    def _kubectl_set_image(
        deployment: str,
        container: str,
        image: str,
        namespace: str,
    ) -> str:
        return run_cmd(
            [
                "kubectl",
                "set",
                "image",
                f"deployment/{deployment}",
                f"{container}={image}",
                "-n",
                namespace,
            ],
            timeout=60,
        )

    @staticmethod
    def _patch_image_in_manifests(
        manifests: list[str],
        image_ref: str | None,
        emit: EventEmitter,
    ) -> None:
        """Replace image: <name>:<tag> in deployment yaml with the built image_ref."""
        if not image_ref:
            return
        for m in manifests:
            p = Path(m)
            if not p.exists():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            new_text, n = re.subn(
                r"(^\s*image:\s*)(\S+)",
                rf"\1{image_ref}",
                text,
                count=1,
                flags=re.MULTILINE,
            )
            if n:
                p.write_text(new_text, encoding="utf-8")
                emit(
                    "stage_log",
                    stage="deploy",
                    message=f"patched image → {image_ref} in {m}",
                )
            # Remote registry images must be pulled on cluster nodes
            if "/" in (image_ref or ""):
                text2 = p.read_text(encoding="utf-8", errors="replace")
                if "imagePullPolicy" not in text2:
                    text2 = text2.replace(
                        f"image: {image_ref}",
                        f"image: {image_ref}\n          imagePullPolicy: Always",
                    )
                    p.write_text(text2, encoding="utf-8")

    @staticmethod
    def _patch_image_pull_secrets(
        manifests: list[str],
        secret_name: str,
        emit: EventEmitter,
    ) -> None:
        """Inject imagePullSecrets into Deployment pod template if missing."""
        for m in manifests:
            p = Path(m)
            if not p.exists() or "deployment" not in p.name.lower():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            if "imagePullSecrets:" in text:
                continue
            needle = "    spec:\n      containers:"
            replacement = (
                f"    spec:\n"
                f"      imagePullSecrets:\n"
                f"        - name: {secret_name}\n"
                f"      containers:"
            )
            if needle in text:
                p.write_text(text.replace(needle, replacement, 1), encoding="utf-8")
                emit(
                    "stage_log",
                    stage="deploy",
                    message=f"added imagePullSecrets → {secret_name} in {m}",
                )
