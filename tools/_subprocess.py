"""Shared subprocess helper used by domain tools.

Why a separate module?
  Most tools (docker, kubectl, etc.) execute external programs and need the
  same plumbing: capture stdout/stderr, honor the system encoding, enforce
  timeouts, format the result for the LLM. DRY it up here.
"""

from __future__ import annotations

import locale
import subprocess
from typing import Sequence


# Subprocess output is in the OS's preferred encoding (cp936 on Chinese Windows,
# usually utf-8 elsewhere). Decoding with the wrong codec garbles error text.
SHELL_ENCODING = locale.getpreferredencoding(False)


def run(
    cmd: Sequence[str] | str,
    *,
    timeout: int = 60,
    shell: bool = False,
    cwd: str | None = None,
) -> str:
    """Run a command, return a string formatted for LLM consumption.

    Args:
        cmd: list[str] (preferred, safe from injection) OR str (when shell=True).
        timeout: seconds before SIGTERM.
        shell: pass through to subprocess.run.
        cwd: working directory for the child process.
    """
    try:
        proc = subprocess.run(
            cmd,
            shell=shell,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding=SHELL_ENCODING,
            errors="replace",
        )
    except FileNotFoundError as e:
        return f"[Error] Command not found: {e}"
    except subprocess.TimeoutExpired:
        return f"[Error] Command timed out after {timeout}s"
    except Exception as e:  # noqa: BLE001
        return f"[Error] {type(e).__name__}: {e}"

    parts: list[str] = []
    if proc.stdout:
        parts.append(f"[stdout]\n{proc.stdout.rstrip()}")
    if proc.stderr:
        parts.append(f"[stderr]\n{proc.stderr.rstrip()}")
    parts.append(f"[exit_code] {proc.returncode}")
    return "\n".join(parts)
