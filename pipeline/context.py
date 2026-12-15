"""PipelineContext — the state object passed between stages.

Stages READ from and WRITE to the context. Treat it as a typed dict on
steroids: well-known attributes are first-class fields, ad-hoc data lives in
`artifacts`. Everything must be JSON-serializable so we can dump a full run
to disk for audit / replay.
"""

from __future__ import annotations

import dataclasses
import json
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RepoMeta:
    """Output of the `detect` stage. Tells later stages what kind of code this is."""

    language: str = "unknown"          # python | nodejs | go | java | unknown
    framework: str | None = None       # fastapi | express | spring | ...
    has_dockerfile: bool = False
    has_k8s_manifests: bool = False
    package_files: list[str] = field(default_factory=list)
    suggested_port: int | None = None
    suggested_health_path: str | None = None
    build_strategy: str = "unknown"    # existing_dockerfile | llm_generated_dockerfile | unknown
    deploy_strategy: str = "docker_local"  # docker_local | kubernetes
    rationale: str = ""                # human-readable explanation from the detector


@dataclass
class PipelineContext:
    # ---- inputs ----
    repo_url: str
    env: str = "dev"                       # dev | staging | prod
    service_name: str = "app"              # used for container/deploy naming
    workspace_root: str = "workspace"      # parent dir for clones

    # ---- outputs filled by stages ----
    repo_path: str | None = None           # set by clone stage
    repo_meta: RepoMeta = field(default_factory=RepoMeta)
    image_ref: str | None = None           # set by build stage (e.g. ci-hello:abc1234)
    deploy_ref: str | None = None          # container id / k8s deployment name
    service_url: str | None = None         # set by deploy stage, used by verify

    # ---- bookkeeping ----
    run_id: str = field(default_factory=lambda: time.strftime("%Y%m%d-%H%M%S"))
    started_at: float = field(default_factory=time.time)
    artifacts: dict[str, Any] = field(default_factory=dict)
    completed_stages: list[str] = field(default_factory=list)

    # ----------------------------------------------------- helpers
    def remember(self, key: str, value: Any) -> None:
        self.artifacts[key] = value

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2, default=str)
