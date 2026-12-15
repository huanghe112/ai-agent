"""CloneStage — clone (or copy) a repo into the workspace."""

from __future__ import annotations

import shutil
import re
import uuid
from pathlib import Path

from pipeline.context import PipelineContext
from pipeline.events import EventEmitter
from pipeline.stage import RetryPolicy, Stage, StageFailed, StageResult, TransientError
from tools._subprocess import run


class CloneStage(Stage):
    name = "clone"
    description = "把仓库拉到本地 workspace（支持 http(s) git URL 或本地路径）"
    retry_policy = RetryPolicy(max_attempts=2, backoff_seconds=2.0, retry_on=(TransientError,))

    def __init__(self, workspace_root: str = "workspace"):
        self.workspace_root = Path(workspace_root)

    def run(self, ctx: PipelineContext, emit: EventEmitter) -> StageResult:
        url = ctx.repo_url
        self.workspace_root.mkdir(parents=True, exist_ok=True)

        repo_name = self._derive_name(url)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", repo_name) or ".." in repo_name:
            raise StageFailed("Invalid repository name")
        dest = self.workspace_root / f"{repo_name}-{uuid.uuid4().hex[:10]}"

        if self._is_local_path(url):
            emit("stage_log", stage=self.name, message=f"copying local path {url} -> {dest}")
            shutil.copytree(url, dest, symlinks=True, ignore=shutil.ignore_patterns(".git", ".env", ".env.*", "*.pem", "*.key"))
        else:
            emit("stage_log", stage=self.name, message=f"git clone {url}")
            output = run(["git", "clone", "--depth", "1", url, str(dest)], timeout=120)
            if not dest.exists() or "[exit_code] 0" not in output:
                raise TransientError(f"git clone failed: {output}")

        ctx.repo_path = str(dest)
        return StageResult(
            outputs={"repo_path": str(dest)},
            summary=f"cloned to {dest}",
        )

    def rollback(self, ctx: PipelineContext, emit: EventEmitter) -> None:
        # Keep the clone for forensics — explicit "clean" can wipe it later.
        emit("stage_log", stage=self.name, message="rollback: keeping clone for inspection")

    # ----------------------------------------------------- helpers
    @staticmethod
    def _derive_name(url: str) -> str:
        if CloneStage._is_local_path(url):
            return Path(url).name or "local"
        tail = url.rstrip("/").rsplit("/", 1)[-1]
        return tail[:-4] if tail.endswith(".git") else tail

    @staticmethod
    def _is_local_path(url: str) -> bool:
        if url.startswith(("http://", "https://", "git@", "ssh://")):
            return False
        p = Path(url)
        return p.exists()
