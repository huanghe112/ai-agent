"""PushStage — tag and push image to Harbor (or any Docker registry).

Skipped when:
  - env=dev (docker_local, image stays on local daemon)
  - HARBOR_REGISTRY not set (logs warning; K8s on single-node may still use local image)

Requires in .env for staging/prod:
  HARBOR_REGISTRY, HARBOR_PROJECT, HARBOR_USERNAME, HARBOR_PASSWORD
"""

from __future__ import annotations

import os
import subprocess
import time

from envs.config import (
    get_env_config,
    harbor_credentials,
    registry_image_ref,
)
from pipeline.context import PipelineContext
from pipeline.events import EventEmitter
from pipeline.stage import RetryPolicy, Stage, StageFailed, StageResult, TransientError
from tools._subprocess import SHELL_ENCODING, run


class PushStage(Stage):
    name = "push"
    description = "推送镜像到 Harbor / Docker Registry"
    retry_policy = RetryPolicy(max_attempts=3, backoff_seconds=5.0, retry_on=(TransientError,))

    def can_skip(self, ctx: PipelineContext) -> tuple[bool, str]:
        cfg = get_env_config(ctx.env)
        if not cfg.push_enabled:
            return True, f"env={ctx.env} — push not required (deploy={cfg.deploy_strategy})"
        if not (os.getenv("HARBOR_REGISTRY") or "").strip():
            return (
                True,
                "HARBOR_REGISTRY not set — skip push (set in .env for staging/prod)",
            )
        return False, ""

    def run(self, ctx: PipelineContext, emit: EventEmitter) -> StageResult:
        if not ctx.image_ref:
            raise StageFailed("push: ctx.image_ref is empty")

        local_ref = ctx.image_ref
        remote_ref = registry_image_ref(ctx.service_name, local_ref)

        emit(
            "stage_log",
            stage=self.name,
            message=f"tag {local_ref} → {remote_ref}",
        )

        tag_out = run(["docker", "tag", local_ref, remote_ref], timeout=60)
        if "[exit_code] 0" not in tag_out:
            raise StageFailed(f"docker tag failed:\n{tag_out[-400:]}")

        user, password = harbor_credentials()
        registry = os.getenv("HARBOR_REGISTRY", "").strip()
        if user and password:
            self._docker_login(registry, user, password, emit)
        else:
            emit(
                "stage_log",
                stage=self.name,
                level="warn",
                message="HARBOR_USERNAME/PASSWORD not set — assuming already logged in",
            )

        emit("stage_log", stage=self.name, message=f"docker push {remote_ref}")
        push_out = run(["docker", "push", remote_ref], timeout=600)
        if "[exit_code] 0" not in push_out:
            if PushStage._is_transient_error(push_out):
                raise TransientError(push_out[-600:])
            raise StageFailed(f"docker push failed:\n{push_out[-600:]}")

        ctx.image_ref = remote_ref
        ctx.remember("local_image_ref", local_ref)
        ctx.remember("registry_image_ref", remote_ref)

        return StageResult(
            outputs={"pushed": remote_ref, "from": local_ref},
            summary=f"pushed {remote_ref}",
        )

    def rollback(self, ctx: PipelineContext, emit: EventEmitter) -> None:
        """Remove local remote tag; Harbor registry tag is kept (no delete API wired)."""
        remote = ctx.image_ref
        local = ctx.artifacts.get("local_image_ref")
        if remote and remote != local:
            emit("stage_log", stage=self.name, message=f"docker rmi {remote} (local tag only)")
            subprocess.run(
                ["docker", "rmi", "-f", remote],
                capture_output=True,
                timeout=30,
            )
        emit(
            "stage_log",
            stage=self.name,
            level="warn",
            message="Harbor remote tag not deleted on rollback (use registry UI/API if needed)",
        )

    def _docker_login(
        self,
        registry: str,
        user: str,
        password: str,
        emit: EventEmitter,
        *,
        max_attempts: int = 3,
    ) -> None:
        last_err = ""
        for attempt in range(1, max_attempts + 1):
            emit(
                "stage_log",
                stage=self.name,
                message=f"docker login {registry} (attempt {attempt}/{max_attempts})",
            )
            try:
                login = subprocess.run(
                    ["docker", "login", registry, "-u", user, "--password-stdin"],
                    input=password,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    encoding=SHELL_ENCODING,
                    errors="replace",
                )
            except subprocess.TimeoutExpired as e:
                last_err = f"login subprocess timeout after 120s: {e}"
                if attempt < max_attempts:
                    time.sleep(5 * attempt)
                    continue
                raise TransientError(last_err) from e

            err = (login.stderr or login.stdout or "").strip()
            if login.returncode == 0:
                return

            last_err = err
            if PushStage._is_transient_error(err) and attempt < max_attempts:
                emit(
                    "stage_log",
                    stage=self.name,
                    level="warn",
                    message=f"login transient error, retry in {5 * attempt}s: {err[:200]}",
                )
                time.sleep(5 * attempt)
                continue
            break

        hint = (
            "Harbor unreachable. Check: registry network reachable? "
            "Run .\\scripts\\test-harbor.ps1 to verify. "
            "Set HARBOR_REGISTRY to your own registry."
        )
        raise StageFailed(f"docker login failed: {last_err}\n{hint}")

    @staticmethod
    def _is_transient_error(output: str) -> bool:
        low = output.lower()
        return any(
            x in low
            for x in (
                "timeout",
                "deadline exceeded",
                "connection reset",
                "tls handshake",
                "temporary failure",
                "i/o timeout",
                "no such host",
                "connection refused",
                "eof",
            )
        )

    @staticmethod
    def _is_transient_push_error(output: str) -> bool:
        return PushStage._is_transient_error(output)
