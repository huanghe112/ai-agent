"""git_clone — clone a public Git repository into a working directory.

Demo-oriented:
  - Clones into `workspace/<repo-name>/` (relative to the agent's cwd).
  - Shallow clone (--depth 1) so even big repos finish in seconds.
  - Refuses to overwrite an existing destination.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from agent.tool import tool

from ._subprocess import run


_WORKSPACE = Path("workspace")
_REPO_NAME_RE = re.compile(r"[^/]+?(?:\.git)?$")


def _derive_repo_name(url: str) -> str:
    """Pull the repo name from a URL like https://github.com/foo/bar.git -> 'bar'."""
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return tail[:-4] if tail.endswith(".git") else tail


@tool(
    name="git_clone",
    description=(
        "Clone a public Git repository into a working directory. Returns the "
        "local path where the repo was cloned. Uses shallow clone (--depth 1) "
        "for speed. Existing destinations are not overwritten."
    ),
    parameters={
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "HTTPS Git URL, e.g. 'https://github.com/octocat/Hello-World.git'.",
            },
            "name": {
                "type": "string",
                "description": (
                    "Optional local directory name under 'workspace/'. "
                    "Defaults to the repo name derived from URL."
                ),
            },
        },
        "required": ["url"],
        "additionalProperties": False,
    },
)
def git_clone(url: str, name: str | None = None) -> str:
    if not (url.startswith("https://") or url.startswith("http://") or url.startswith("git@")):
        return f"[Error] Refusing to clone non-http(s)/ssh URL: {url}"

    repo_name = name or _derive_repo_name(url)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", repo_name) or ".." in repo_name:
        return f"[Error] Invalid repo name derived from URL: {repo_name!r}"

    _WORKSPACE.mkdir(parents=True, exist_ok=True)
    dest = _WORKSPACE / repo_name

    if dest.is_symlink():
        return "[Error] Refusing symlink workspace destination."
    if dest.exists():
        return "[Error] Workspace destination already exists; choose a new name."

    out = run(
        ["git", "clone", "--depth", "1", url, str(dest)],
        timeout=120,
    )

    if dest.exists():
        return f"[Cloned] {url} -> {dest}\n{out}"
    return f"[Failed]\n{out}"
