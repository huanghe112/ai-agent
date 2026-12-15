"""v2 Pipeline framework — DAG execution with retry & rollback.

See ARCHITECTURE.md for the design rationale.
"""

from .context import PipelineContext, RepoMeta
from .events import EventEmitter, NoopEmitter
from .stage import RetryPolicy, Stage, StageFailed, StageResult, TransientError
from .runner import Pipeline, PipelineResult

__all__ = [
    "PipelineContext",
    "RepoMeta",
    "Stage",
    "StageFailed",
    "StageResult",
    "RetryPolicy",
    "TransientError",
    "Pipeline",
    "PipelineResult",
    "EventEmitter",
    "NoopEmitter",
]
