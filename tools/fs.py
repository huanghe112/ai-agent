"""Filesystem tools — let the healing Agent patch repo files in-place.

Safety: paths must resolve under an allowed root (repo workspace).
"""

from __future__ import annotations

from pathlib import Path
from contextvars import ContextVar
from contextlib import contextmanager

from agent.tool import tool

# Scope is local to the current execution context, not the process.
_ALLOWED_ROOT: ContextVar[Path | None] = ContextVar("allowed_root", default=None)

@contextmanager
def allowed_root(path: str | Path):
    token = _ALLOWED_ROOT.set(Path(path).resolve())
    try:
        yield
    finally:
        _ALLOWED_ROOT.reset(token)


def _resolve_safe(rel_path: str) -> Path | str:
    root = _ALLOWED_ROOT.get()
    if root is None:
        return "[Error] No allowed root configured for filesystem tools."
    raw = Path(rel_path)
    target = (raw if raw.is_absolute() else root / raw).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return f"[Error] Path escapes workspace: {rel_path}"
    if any(part == ".git" or part == ".env" or (part.startswith(".env.") and part != ".env.example") for part in target.relative_to(root).parts):
        return "[Error] Restricted file path."
    return target


@tool(
    name="read_text_file",
    description="Read a text file under the repository workspace (Dockerfile, k8s yaml, package.json, etc.).",
    parameters={
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Relative path from repo root, e.g. 'Dockerfile' or 'k8s/deployment.yaml'.",
            },
            "max_chars": {
                "type": "integer",
                "description": "Max characters to return. Default 8000.",
            },
        },
        "required": ["path"],
        "additionalProperties": False,
    },
)
def read_text_file(path: str, max_chars: int = 8000) -> str:
    target = _resolve_safe(path)
    if isinstance(target, str):
        return target
    if not target.exists():
        return f"[Error] File not found: {path}"
    if not target.is_file():
        return f"[Error] Not a file: {path}"
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return f"[Error] {type(e).__name__}: {e}"
    if len(text) > max_chars:
        return text[:max_chars] + f"\n... [truncated, total {len(text)} chars]"
    return text


@tool(
    name="write_text_file",
    description=(
        "Overwrite a text file under the repository workspace. Use to fix Dockerfile "
        "after a failed build, or patch k8s manifests (add env vars, fix image tag)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Relative path from repo root.",
            },
            "content": {
                "type": "string",
                "description": "Full new file contents.",
            },
        },
        "required": ["path", "content"],
        "additionalProperties": False,
    },
)
def write_text_file(path: str, content: str) -> str:
    target = _resolve_safe(path)
    if isinstance(target, str):
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.write_text(content, encoding="utf-8")
    except OSError as e:
        return f"[Error] {type(e).__name__}: {e}"
    return f"[OK] Wrote {len(content)} bytes to {path}"
