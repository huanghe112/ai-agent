"""BuildStage — build a Docker image with Agent self-healing on failure.

Flow:
  1. docker build
  2. on failure → Agent reads stderr + Dockerfile → patches file → retry
  3. up to BUILD_HEALING_MAX rounds (default 3)

This is the "npm install failed, node version wrong, regenerate Dockerfile" loop.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from agent.llm import LLMClient
from pipeline.context import PipelineContext
from pipeline.events import EventEmitter
from pipeline.healing import StageHealer
from pipeline.healing_rules import should_invoke_llm_build
from pipeline.stage import RetryPolicy, Stage, StageFailed, StageResult, TransientError


def _short_hash(text: str) -> str:
    import hashlib
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:7]


_BUILD_HEALING_MAX = int(os.getenv("BUILD_HEALING_MAX", "3"))


class BuildStage(Stage):
    name = "build"
    description = "构建 Docker 镜像（失败时 Agent 读日志修 Dockerfile 再重试）"
    retry_policy = RetryPolicy(max_attempts=1)  # outer retry disabled; healing loop inside

    def run(self, ctx: PipelineContext, emit: EventEmitter) -> StageResult:
        if not ctx.repo_path:
            raise StageFailed("build: ctx.repo_path is empty")
        meta = ctx.repo_meta
        repo = Path(ctx.repo_path)

        if meta.build_strategy == "existing_dockerfile":
            emit(
                "stage_log",
                stage=self.name,
                strategy="existing_dockerfile",
                message=f"using {ctx.repo_path}/Dockerfile",
            )
        elif meta.build_strategy == "llm_generated_dockerfile":
            emit(
                "stage_log",
                stage=self.name,
                strategy="llm_generated_dockerfile",
                message="no Dockerfile — LLM generates initial version",
            )
            self._generate_dockerfile(ctx, emit)
        else:
            raise StageFailed(f"unsupported build_strategy: {meta.build_strategy}")

        tag = f"{int(time.time())}-{_short_hash(ctx.repo_path)}"
        image_ref = f"{ctx.service_name}:{tag}"

        # Reuse existing local image (you already have ci-hello:* from earlier runs)
        if os.getenv("BUILD_REUSE_LOCAL", "true").lower() in {"1", "true", "yes"}:
            existing = self._find_local_image(ctx.service_name)
            if existing:
                emit(
                    "stage_log",
                    stage=self.name,
                    message=f"reuse local image {existing} → {image_ref} (skip docker build)",
                )
                tag_out = self._docker_tag(existing, image_ref)
                if "[exit_code] 0" not in tag_out:
                    raise StageFailed(f"docker tag failed: {tag_out[-300:]}")
                ctx.image_ref = image_ref
                ctx.remember("build_reused_from", existing)
                return StageResult(
                    outputs={"image_ref": image_ref, "reused_from": existing},
                    summary=f"reused {existing} as {image_ref}",
                )
            emit(
                "stage_log",
                stage=self.name,
                level="warn",
                message=f"no local {ctx.service_name} image — will docker build (need python base or DOCKER_BASE_IMAGE)",
            )

        last_error = ""
        pull_policy = os.getenv("DOCKER_BUILD_PULL", "never").strip().lower()
        base_image = os.getenv("DOCKER_BASE_IMAGE", "").strip()

        for heal_round in range(_BUILD_HEALING_MAX + 1):
            emit(
                "stage_log",
                stage=self.name,
                message=(
                    f"docker build → {image_ref} (attempt {heal_round + 1}, "
                    f"pull={pull_policy}"
                    + (f", base={base_image}" if base_image else "")
                    + ")"
                ),
            )
            output = self._docker_build(
                ctx.repo_path,
                ctx.service_name,
                tag,
                pull=pull_policy,
                base_image=base_image or None,
            )

            if "[exit_code] 0" in output:
                ctx.image_ref = image_ref
                ctx.remember("build_healing_rounds", heal_round)
                return StageResult(
                    outputs={
                        "image_ref": image_ref,
                        "strategy": meta.build_strategy,
                        "healing_rounds": heal_round,
                    },
                    summary=f"built {image_ref} (healing_rounds={heal_round})",
                )

            last_error = self._summarize(output)

            if self._is_dockerhub_infra_error(output) or self._is_non_fixable_build_error(output):
                raise StageFailed(
                    "Docker build 失败（网络/本地无基础镜像），改 Dockerfile 无法解决。\n"
                    "修复方式（任选其一）：\n"
                    "  1. 已有本地 ci-hello 镜像 → 已自动 BUILD_REUSE_LOCAL（默认开启）\n"
                    "  2. Docker Desktop → registry-mirrors 后: docker pull python:3.11-slim\n"
                    "  3. .env 加 DOCKER_BASE_IMAGE=harbor.../python:3.11-slim\n"
                    f"原始错误:\n{last_error}"
                )

            if self._is_transient_build_error(output) and heal_round == 0:
                emit(
                    "stage_log",
                    stage=self.name,
                    level="warn",
                    message="transient network error — one immediate retry",
                )
                time.sleep(2)
                continue

            if heal_round >= _BUILD_HEALING_MAX:
                break

            if not should_invoke_llm_build(output):
                raise StageFailed(
                    f"build failed (LLM healing skipped for this error class):\n{last_error}"
                )

            emit(
                "agent_healing_start",
                stage=self.name,
                round=heal_round + 1,
                message="build failed — starting Agent diagnosis",
            )
            df_path = repo / "Dockerfile"
            df_text = ""
            if df_path.exists():
                df_text = df_path.read_text(encoding="utf-8", errors="replace")[:6000]

            task = f"""Docker build FAILED. Diagnose from the log, fix the Dockerfile, then say HEALING_DONE.

## Build log (tail)
{last_error}

## Current Dockerfile
{df_text or '(missing)'}

## Repo hints
language={meta.language} framework={meta.framework or 'unknown'}

Common fixes: wrong base image / node version, missing system packages, wrong WORKDIR, pip/npm install flags.
Use write_text_file to overwrite Dockerfile with the fixed full content."""

            final = StageHealer(max_iterations=8).run(
                task,
                repo_path=ctx.repo_path,
                tool_names=["read_text_file", "write_text_file"],
                on_event=lambda ev: self._forward_healing(emit, ev),
            )
            emit(
                "agent_healing_done",
                stage=self.name,
                round=heal_round + 1,
                message=final[:500],
                succeeded=StageHealer.succeeded(final),
            )
            if not StageHealer.succeeded(final):
                emit(
                    "stage_log",
                    stage=self.name,
                    level="warn",
                    message="build healing did not finish with HEALING_DONE — retrying build",
                )
                if heal_round >= _BUILD_HEALING_MAX:
                    break
                continue

        raise StageFailed(
            f"build failed after {_BUILD_HEALING_MAX} healing rounds.\n{last_error}"
        )

    @staticmethod
    def _docker_build(
        context: str,
        image: str,
        tag: str,
        *,
        pull: str = "never",
        base_image: str | None = None,
    ) -> str:
        cmd = ["docker", "build", "-t", f"{image}:{tag}"]
        # Classic Docker Desktop: only `--pull` (bool). Do NOT use `--pull=never`.
        if pull == "always":
            cmd.append("--pull")
        if base_image:
            cmd += ["--build-arg", f"BASE_IMAGE={base_image}"]
        cmd.append(context)
        from tools._subprocess import run as run_cmd
        return run_cmd(cmd, timeout=600)

    @staticmethod
    def _docker_tag(source: str, target: str) -> str:
        from tools._subprocess import run as run_cmd
        return run_cmd(["docker", "tag", source, target], timeout=30)

    @staticmethod
    def _find_local_image(service: str) -> str | None:
        from tools._subprocess import run as run_cmd
        out = run_cmd(
            ["docker", "images", service, "--format", "{{.Repository}}:{{.Tag}}"],
            timeout=30,
        )
        for line in out.splitlines():
            line = line.strip()
            if not line or line.startswith("[") or "<none>" in line:
                continue
            if line.startswith(f"{service}:"):
                return line
        return None

    @staticmethod
    def _is_non_fixable_build_error(output: str) -> bool:
        low = output.lower()
        return any(
            x in low
            for x in (
                'invalid argument "never" for "--pull"',
                'for "--pull" flag',
                'parsing "never"',
                "invalid --pull",
                "unknown flag",
                "pull access denied",
                "manifest unknown",
                "image not found",
                "failed to resolve source metadata",
            )
        )

    def rollback(self, ctx: PipelineContext, emit: EventEmitter) -> None:
        if not ctx.image_ref:
            return
        emit("stage_log", stage=self.name, message=f"docker rmi {ctx.image_ref}")
        subprocess.run(
            ["docker", "rmi", "-f", ctx.image_ref],
            capture_output=True,
            timeout=30,
        )

    @staticmethod
    def _forward_healing(emit: EventEmitter, ev: dict) -> None:
        t = ev.get("type", "stage_log")
        payload = {k: v for k, v in ev.items() if k != "type"}
        payload["stage"] = "build"
        emit(t, **payload)

    # --------------------------------------------------- initial Dockerfile (no file)
    def _generate_dockerfile(self, ctx: PipelineContext, emit: EventEmitter) -> None:
        repo = Path(ctx.repo_path)
        meta = ctx.repo_meta
        candidate_files = [
            "requirements.txt", "pyproject.toml", "package.json", "go.mod",
            "app.py", "main.py", "README.md",
        ]
        snippets: list[str] = []
        for fname in candidate_files:
            p = repo / fname
            if p.is_file():
                snippets.append(f"=== {fname} ===\n{p.read_text(encoding='utf-8', errors='replace')[:2000]}\n")
        repo_dump = "\n".join(snippets) or "(no files)"

        prompt = f"""Generate a production-ready Dockerfile.

language={meta.language} framework={meta.framework or 'unknown'} port={meta.suggested_port or 8000}

Files:
{repo_dump}

Output ONLY Dockerfile content. CMD must listen on 0.0.0.0:{meta.suggested_port or 8000}."""

        llm = LLMClient()
        resp = llm.chat(
            [
                {"role": "system", "content": "Output ONLY Dockerfile contents."},
                {"role": "user", "content": prompt},
            ],
            tools=None,
            temperature=0.0,
        )
        content = resp.choices[0].message.content or ""
        content = re.sub(r"^```\w*\s*\n", "", content.strip())
        content = re.sub(r"\n```\s*$", "", "")
        if "FROM " not in content:
            raise StageFailed("LLM did not return a valid Dockerfile")
        (repo / "Dockerfile").write_text(content, encoding="utf-8")
        emit("stage_log", stage=self.name, message=f"wrote initial Dockerfile ({len(content)} bytes)")

    @staticmethod
    def _is_dockerhub_infra_error(output: str) -> bool:
        low = output.lower()
        return (
            "registry-1.docker.io" in low
            or "docker.io/v2" in low
            or ("python:3.11-slim" in low and "failed to resolve source metadata" in low)
        ) and any(x in low for x in ("eof", "deadline exceeded", "timeout", "failed to do request"))

    @staticmethod
    def _is_transient_build_error(output: str) -> bool:
        low = output.lower()
        return any(
            kw in low
            for kw in (
                "timeout", "temporary failure", "could not resolve",
                "tls handshake", "connection reset", "i/o timeout",
                "registry-1.docker.io",
            )
        )

    @staticmethod
    def _summarize(output: str, n: int = 1200) -> str:
        return output[-n:].strip()
