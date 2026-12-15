"""Stage base class + retry / failure types.

A Stage is the atomic unit of a Pipeline. It MUST be:
  - **Idempotent** when retried.
  - **Recoverable**: define `rollback()` to undo side effects.
  - **Observable**: emit progress via the `emit` callable.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from .context import PipelineContext
from .events import EventEmitter, NoopEmitter


# --------------------------------------------------------------- exceptions

class StageFailed(Exception):
    """Hard failure — pipeline should give up (after exhausting retries)."""


class TransientError(StageFailed):
    """Soft failure — eligible for retry under RetryPolicy."""


# --------------------------------------------------------------- result / policy

@dataclass
class StageResult:
    outputs: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    duration_s: float = 0.0


@dataclass
class RetryPolicy:
    max_attempts: int = 1
    backoff_seconds: float = 2.0
    backoff_multiplier: float = 2.0
    retry_on: tuple[type[Exception], ...] = (TransientError,)

    def sleep_before(self, attempt: int) -> float:
        """Returns seconds to sleep before attempt N (N>=2)."""
        if attempt <= 1:
            return 0.0
        return self.backoff_seconds * (self.backoff_multiplier ** (attempt - 2))


# --------------------------------------------------------------- Stage base

class Stage(ABC):
    name: str = "stage"
    description: str = ""
    retry_policy: RetryPolicy = RetryPolicy()

    def can_skip(self, ctx: PipelineContext) -> tuple[bool, str]:
        """Return (skip?, reason). Default = never skip."""
        return False, ""

    @abstractmethod
    def run(self, ctx: PipelineContext, emit: EventEmitter) -> StageResult:
        """Do the work. Raise StageFailed/TransientError on failure."""

    def rollback(self, ctx: PipelineContext, emit: EventEmitter) -> None:
        """Best-effort undo. Default = no-op. Should NOT raise."""
        return None

    # ----------------------------------------------------- internal: execute
    def execute(
        self,
        ctx: PipelineContext,
        emit: EventEmitter | None = None,
    ) -> StageResult:
        """Run with retry policy and event emission. Raises StageFailed on final failure."""
        emit = emit or NoopEmitter()
        skip, reason = self.can_skip(ctx)
        if skip:
            emit("stage_skipped", stage=self.name, reason=reason)
            return StageResult(summary=f"skipped: {reason}")

        emit(
            "stage_start",
            stage=self.name,
            description=self.description,
        )

        last_err: Exception | None = None
        start = time.time()
        for attempt in range(1, self.retry_policy.max_attempts + 1):
            if attempt > 1:
                delay = self.retry_policy.sleep_before(attempt)
                emit("stage_log", stage=self.name, message=f"backoff {delay:.1f}s, then retry")
                time.sleep(delay)
            emit("stage_attempt", stage=self.name, attempt=attempt)
            try:
                result = self.run(ctx, emit)
                result.duration_s = round(time.time() - start, 2)
                emit(
                    "stage_done",
                    stage=self.name,
                    outputs=result.outputs,
                    summary=result.summary,
                    duration_s=result.duration_s,
                )
                ctx.completed_stages.append(self.name)
                return result
            except self.retry_policy.retry_on as e:
                last_err = e
                emit(
                    "stage_log",
                    stage=self.name,
                    level="warn",
                    message=f"transient error on attempt {attempt}: {e}",
                )
                continue
            except StageFailed as e:
                emit("stage_failed", stage=self.name, error=str(e), error_type=type(e).__name__)
                raise
            except Exception as e:  # noqa: BLE001  — wrap unknown as StageFailed
                emit("stage_failed", stage=self.name, error=str(e), error_type=type(e).__name__)
                raise StageFailed(f"{self.name}: {type(e).__name__}: {e}") from e

        emit(
            "stage_failed",
            stage=self.name,
            error=f"exhausted {self.retry_policy.max_attempts} attempts: {last_err}",
            error_type=type(last_err).__name__ if last_err else "Unknown",
        )
        raise StageFailed(f"{self.name}: exhausted retries: {last_err}")
