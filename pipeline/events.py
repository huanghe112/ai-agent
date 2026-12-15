"""Structured event types emitted by the pipeline / stages / agent.

All events are JSON-serializable dicts with a `type` field, so they can flow
through the same WebSocket channel as the existing Agent events.
"""

from __future__ import annotations

import time
from agent.redact import redact
from typing import Any, Callable, Protocol


# ----------------------------------------------------------- pipeline events
PIPELINE_START = "pipeline_start"
PIPELINE_DONE = "pipeline_done"

# stage events
STAGE_START = "stage_start"
STAGE_ATTEMPT = "stage_attempt"
STAGE_DONE = "stage_done"
STAGE_SKIPPED = "stage_skipped"
STAGE_FAILED = "stage_failed"
STAGE_ROLLED_BACK = "stage_rolled_back"

# log/info events (Stage 内部输出)
STAGE_LOG = "stage_log"

# agent events (defined in agent/core.py)
AGENT_THINK = "think"
AGENT_TOOL_CALL = "tool_call"
AGENT_TOOL_RESULT = "tool_result"
AGENT_FINAL = "final"
AGENT_ERROR = "error"


class EventEmitter(Protocol):
    def __call__(self, event_type: str, /, **data: Any) -> None: ...


class NoopEmitter:
    """Default emitter used when no UI is attached (e.g. plain CLI runs)."""

    def __call__(self, event_type: str, /, **data: Any) -> None:
        return None


def wrap_callback(
    cb: Callable[[dict[str, Any]], None] | None,
) -> EventEmitter:
    """Wrap a single-dict-arg callback into our **data emitter API."""

    if cb is None:
        return NoopEmitter()

    def emitter(event_type: str, /, **data: Any) -> None:
        payload = {"type": event_type, "ts": round(time.time(), 3), **data}
        try:
            cb(redact(payload))
        except Exception:  # noqa: BLE001 — never let UI errors kill the loop
            pass

    return emitter
