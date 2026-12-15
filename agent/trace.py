"""JSONL trace logger — one file per Agent run.

Each line is a JSON object with at least: ts, event, plus event-specific fields.
This is what we'll show in Day 7 to prove "the agent is really thinking".
"""

from __future__ import annotations

import json
import os
from .redact import redact
import time
import uuid
from pathlib import Path
from typing import Any


class Trace:
    def __init__(self, runs_dir: str | Path = "runs"):
        self.task_id = (
            time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        )
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.runs_dir / f"{self.task_id}.jsonl"

    def write(self, event: str, data: dict[str, Any] | None = None) -> None:
        record: dict[str, Any] = {
            "ts": round(time.time(), 3),
            "task_id": self.task_id,
            "event": event,
        }
        if data:
            record.update(redact(data))
        with os.fdopen(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
