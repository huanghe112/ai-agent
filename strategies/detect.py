"""DetectStage — read the repo and figure out what kind of code it is.

Pure rules today (see detectors/repo.py). The architecture is ready to
inject an LLM check as a second pass when rules return 'unknown'.
"""

from __future__ import annotations

from detectors import detect_repo
from envs.config import get_env_config
from pipeline.context import PipelineContext
from pipeline.events import EventEmitter
from pipeline.stage import Stage, StageFailed, StageResult


class DetectStage(Stage):
    name = "detect"
    description = "识别语言、框架、build 策略、deploy 策略"

    def run(self, ctx: PipelineContext, emit: EventEmitter) -> StageResult:
        if not ctx.repo_path:
            raise StageFailed("detect: ctx.repo_path is empty — clone stage must run first")

        meta = detect_repo(ctx.repo_path)
        cfg = get_env_config(ctx.env)
        meta.deploy_strategy = cfg.deploy_strategy
        ctx.remember("k8s_namespace", cfg.k8s_namespace)
        ctx.remember("env_config", cfg.name)

        ctx.repo_meta = meta

        emit(
            "stage_log",
            stage=self.name,
            message=(
                f"detected: {meta.rationale} → deploy_strategy={meta.deploy_strategy} "
                f"(env={ctx.env}, namespace={cfg.k8s_namespace})"
            ),
        )

        if meta.build_strategy == "unknown":
            raise StageFailed(
                "Could not determine how to build this repo. "
                "No Dockerfile and no recognized language marker."
            )

        return StageResult(
            outputs={
                "language": meta.language,
                "framework": meta.framework,
                "build_strategy": meta.build_strategy,
                "deploy_strategy": meta.deploy_strategy,
                "has_dockerfile": meta.has_dockerfile,
                "has_k8s_manifests": meta.has_k8s_manifests,
                "suggested_port": meta.suggested_port,
                "suggested_health_path": meta.suggested_health_path,
            },
            summary=meta.rationale,
        )
