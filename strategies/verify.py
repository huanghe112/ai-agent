"""VerifyStage — make sure the service is actually up.

Uses HTTP probe with a small built-in wait + retry. If the service was
just started, the first probe will often fail before the app is ready.

For real Kubernetes: probes inside the pod (not localhost on the dev machine).
"""

from __future__ import annotations

import os
import time

from envs.config import get_env_config
from pipeline.context import PipelineContext
from pipeline.events import EventEmitter
from pipeline.stage import RetryPolicy, Stage, StageFailed, StageResult, TransientError
from tools.http import health_check
from tools.k8s_ops import probe_pod_health
from tools.kubectl import KUBECTL_MOCK


class VerifyStage(Stage):
    name = "verify"
    description = "HTTP 健康检查（默认 GET /healthz，最多 5 次指数退避）"
    retry_policy = RetryPolicy(
        max_attempts=5,
        backoff_seconds=2.0,
        backoff_multiplier=1.5,
        retry_on=(TransientError,),
    )

    def run(self, ctx: PipelineContext, emit: EventEmitter) -> StageResult:
        if ctx.repo_meta.deploy_strategy == "kubernetes" and KUBECTL_MOCK:
            emit(
                "stage_log",
                stage=self.name,
                message="KUBECTL_MOCK=true — symbolic verify (set false for real HTTP probe)",
            )
            return StageResult(
                outputs={"verified": True, "via": "mock"},
                summary="mock verify ok",
            )

        health_path = ctx.repo_meta.suggested_health_path or "/healthz"

        if ctx.repo_meta.deploy_strategy == "kubernetes" and not KUBECTL_MOCK:
            return self._verify_k8s_in_cluster(ctx, emit, health_path)

        if not ctx.service_url:
            raise StageFailed("verify: ctx.service_url is empty")

        url = ctx.service_url.rstrip("/") + ("" if health_path.startswith("/") else "/") + health_path

        emit("stage_log", stage=self.name, message=f"probe {url}")
        result = health_check(url=url, expect_status=200, timeout=5)
        emit("stage_log", stage=self.name, message=result)

        if "[Health] OK" in result:
            return StageResult(
                outputs={"verified": True, "url": url, "raw": result},
                summary=f"healthy via {url}",
            )

        time.sleep(1)
        raise TransientError(result.splitlines()[0] if result else "health check failed")

    def _verify_k8s_in_cluster(
        self,
        ctx: PipelineContext,
        emit: EventEmitter,
        health_path: str,
    ) -> StageResult:
        namespace = str(ctx.artifacts.get("k8s_namespace", "agent-demo"))
        deployment = ctx.service_name
        container = os.getenv("K8S_CONTAINER_NAME", deployment)
        port = int(ctx.artifacts.get("k8s_container_port") or ctx.repo_meta.suggested_port or 8080)
        if os.getenv("K8S_APP_PORT"):
            port = int(os.getenv("K8S_APP_PORT", str(port)))

        emit(
            "stage_log",
            stage=self.name,
            message=f"in-cluster probe deployment/{deployment} :{port}{health_path} (ns={namespace})",
        )
        ok, body = probe_pod_health(
            deployment,
            namespace,
            port=port,
            health_path=health_path,
            container=container,
        )
        emit("stage_log", stage=self.name, message=body[:400] if body else "(empty)")

        if ok and self._looks_healthy(body, ctx.service_name):
            outputs: dict = {
                "verified": True,
                "via": "in_cluster",
                "namespace": namespace,
                "body": body[:200],
            }
            access = ctx.artifacts.get("access_urls") or {}
            external = access.get("external_url")
            if external:
                ext_url = external.rstrip("/") + health_path
                emit("stage_log", stage=self.name, message=f"probe external {ext_url}")
                ext_result = health_check(url=ext_url, expect_status=200, timeout=8)
                emit("stage_log", stage=self.name, message=ext_result[:300])
                if "[Health] OK" in ext_result:
                    outputs["external_url"] = ext_url
                    ctx.service_url = external
                else:
                    emit(
                        "stage_log",
                        stage=self.name,
                        level="warn",
                        message="external URL probe failed — in-cluster verify still passed",
                    )
            elif ctx.service_url and not str(ctx.service_url).startswith("k8s://"):
                outputs["service_url"] = ctx.service_url

            return StageResult(
                outputs=outputs,
                summary=f"healthy in-cluster {deployment} @ :{port}{health_path}",
            )

        cfg = get_env_config(ctx.env)
        if cfg.rollback_on_verify_fail:
            raise TransientError(
                f"in-cluster health check failed — will rollback deploy after retries: "
                f"{body[:120]}"
            )
        raise TransientError(body.splitlines()[0] if body else "in-cluster health check failed")

    @staticmethod
    def _looks_healthy(body: str, service_name: str) -> bool:
        low = body.lower()
        # Reject responses from unrelated local services accidentally probed before this fix
        if any(x in low for x in ("goroutines", "ws_connections")):
            return False
        if service_name in low:
            return True
        if not body.strip():
            return True
        return any(x in low for x in ("ok", "healthy", "hello", "status"))
