"""Pipeline runner — execute Stages in order, roll back on failure.

The runner is intentionally simple (linear DAG, not branching). Branching
can be added later by composing sub-pipelines; for repo→prod a strict
sequence is sufficient.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from envs.config import get_env_config

from .context import PipelineContext
from .events import wrap_callback
from .stage import Stage, StageFailed


@dataclass
class PipelineResult:
    status: str                         # "success" | "failed" | "rolled_back"
    completed_stages: list[str]
    failed_stage: str | None
    error: str | None
    duration_s: float
    ctx: PipelineContext


class Pipeline:
    def __init__(self, name: str, stages: list[Stage], description: str = ""):
        self.name = name
        self.description = description
        self.stages = stages

    # -------------------------------------------------------------- execute
    def execute(
        self,
        ctx: PipelineContext,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> PipelineResult:
        emit = wrap_callback(on_event)

        emit(
            "pipeline_start",
            pipeline=self.name,
            stages=[
                {"name": s.name, "description": s.description}
                for s in self.stages
            ],
            ctx={
                "repo_url": ctx.repo_url,
                "env": ctx.env,
                "service_name": ctx.service_name,
            },
        )
        start = time.time()
        executed: list[Stage] = []

        try:
            for stage in self.stages:
                stage.execute(ctx, emit)
                executed.append(stage)
        except StageFailed as e:
            duration = round(time.time() - start, 2)
            executed_names = {s.name for s in executed}
            failed_name = next(
                (s.name for s in self.stages if s.name not in executed_names),
                executed[-1].name if executed else "unknown",
            )
            cfg = get_env_config(ctx.env)
            skip_rollback = (
                failed_name == "verify" and not cfg.rollback_on_verify_fail
            )
            if skip_rollback:
                emit(
                    "pipeline_done",
                    pipeline=self.name,
                    status="failed",
                    failed_stage=failed_name,
                    error=str(e),
                    duration_s=duration,
                    rollback_skipped=True,
                )
                return PipelineResult(
                    status="failed",
                    completed_stages=list(ctx.completed_stages),
                    failed_stage=failed_name,
                    error=str(e),
                    duration_s=duration,
                    ctx=ctx,
                )

            if failed_name == "verify" and cfg.rollback_on_verify_fail:
                emit(
                    "stage_log",
                    stage="verify",
                    level="warn",
                    message="verify failed — rolling back deploy (kubectl rollout undo)",
                )

            self._rollback(executed, ctx, emit)
            emit(
                "pipeline_done",
                pipeline=self.name,
                status="rolled_back",
                failed_stage=failed_name,
                error=str(e),
                duration_s=duration,
                rollback_skipped=False,
            )
            return PipelineResult(
                status="rolled_back",
                completed_stages=list(ctx.completed_stages),
                failed_stage=failed_name,
                error=str(e),
                duration_s=duration,
                ctx=ctx,
            )

        duration = round(time.time() - start, 2)
        emit(
            "pipeline_done",
            pipeline=self.name,
            status="success",
            failed_stage=None,
            error=None,
            duration_s=duration,
            service_url=ctx.service_url,
            image_ref=ctx.image_ref,
            access_urls=ctx.artifacts.get("access_urls"),
            k8s_namespace=ctx.artifacts.get("k8s_namespace"),
        )
        return PipelineResult(
            status="success",
            completed_stages=list(ctx.completed_stages),
            failed_stage=None,
            error=None,
            duration_s=duration,
            ctx=ctx,
        )

    # ------------------------------------------------------------ rollback
    def _rollback(
        self,
        executed: list[Stage],
        ctx: PipelineContext,
        emit,
    ) -> None:
        """Reverse-order rollback. Errors during rollback are logged, never raised."""
        for stage in reversed(executed):
            try:
                stage.rollback(ctx, emit)
                emit("stage_rolled_back", stage=stage.name)
            except Exception as e:  # noqa: BLE001
                emit(
                    "stage_log",
                    stage=stage.name,
                    level="error",
                    message=f"rollback failed: {type(e).__name__}: {e}",
                )
