"""Permit only fixed, read-only inspection commands; no shell interpreter."""
from __future__ import annotations
import shlex
import subprocess
from pathlib import Path
from agent.tool import tool

_ALLOWED = {
    ("git", "--version"),
    ("docker", "--version"),
    ("docker", "ps"),
    ("docker", "ps", "-a"),
    ("kubectl", "version", "--client"),
}

@tool(
    name="run_shell",
    description="Read-only inspection. Allowed: pwd, ls, git --version, docker --version, docker ps, docker ps -a, kubectl version --client.",
    parameters={"type":"object","properties":{"command":{"type":"string"}},"required":["command"],"additionalProperties":False},
)
def run_shell(command: str) -> str:
    try:
        args = tuple(shlex.split(command))
    except (ValueError, TypeError):
        return "[Error] Invalid inspection command."
    if args == ("pwd",):
        return str(Path.cwd())
    if args == ("ls",):
        return "\n".join(sorted(p.name for p in Path.cwd().iterdir() if not p.name.startswith(".")))
    if args not in _ALLOWED:
        return "[Error] Command not authorized. Use a dedicated tool."
    try:
        result = subprocess.run(args, shell=False, capture_output=True, text=True, errors="replace", timeout=30)
        return f"[stdout]\n{result.stdout}\n[stderr]\n{result.stderr}\n[exit_code] {result.returncode}"
    except (OSError, subprocess.TimeoutExpired):
        return "[Error] Inspection unavailable or timed out."
