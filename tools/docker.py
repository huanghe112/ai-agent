"""Docker tools — real, talks to local Docker Desktop / dockerd."""

from __future__ import annotations

import subprocess

from agent.tool import tool

from ._subprocess import SHELL_ENCODING, run


# Build can be slow (network pulls, layers) — give it 10 minutes.
_BUILD_TIMEOUT = 600
# Most other docker subcommands are fast.
_DEFAULT_TIMEOUT = 30


@tool(
    name="docker_build",
    description=(
        "Build a Docker image from a Dockerfile. May take 1–5 minutes on first "
        "build (downloading base image + dependencies). Use ABSOLUTE or "
        "PROJECT-RELATIVE paths for context."
    ),
    parameters={
        "type": "object",
        "properties": {
            "context": {
                "type": "string",
                "description": "Build context directory (where Dockerfile lives), e.g. 'ci-hello'.",
            },
            "image": {
                "type": "string",
                "description": "Image name without tag, e.g. 'ci-hello'.",
            },
            "tag": {
                "type": "string",
                "description": "Image tag, e.g. 'v1' or 'latest'. Defaults to 'latest'.",
            },
        },
        "required": ["context", "image"],
        "additionalProperties": False,
    },
)
def docker_build(context: str, image: str, tag: str = "latest") -> str:
    return run(
        ["docker", "build", "-t", f"{image}:{tag}", context],
        timeout=_BUILD_TIMEOUT,
    )


@tool(
    name="docker_run",
    description=(
        "Run a container in detached mode. If a container with the same name "
        "already exists (running or stopped), it is FORCIBLY removed first. "
        "Returns the new container ID on success."
    ),
    parameters={
        "type": "object",
        "properties": {
            "image": {
                "type": "string",
                "description": "Full image reference with tag, e.g. 'ci-hello:v1'.",
            },
            "name": {
                "type": "string",
                "description": "Container name (used for later stop/logs/remove).",
            },
            "port": {
                "type": "string",
                "description": "Optional port mapping like '8000:8000' (host:container).",
            },
            "env": {
                "type": "object",
                "description": "Optional env vars as {KEY: VALUE} pairs.",
                "additionalProperties": {"type": "string"},
            },
        },
        "required": ["image", "name"],
        "additionalProperties": False,
    },
)
def docker_run(
    image: str,
    name: str,
    port: str | None = None,
    env: dict[str, str] | None = None,
) -> str:
    subprocess.run(
        ["docker", "rm", "-f", name],
        capture_output=True,
        timeout=15,
        encoding=SHELL_ENCODING,
        errors="replace",
    )

    cmd = ["docker", "run", "-d", "--name", name]
    if port:
        cmd += ["-p", port]
    if env:
        for k, v in env.items():
            cmd += ["-e", f"{k}={v}"]
    cmd.append(image)
    return run(cmd, timeout=_DEFAULT_TIMEOUT)


@tool(
    name="docker_ps",
    description="List Docker containers. Pass all=true to include stopped ones.",
    parameters={
        "type": "object",
        "properties": {
            "all": {
                "type": "boolean",
                "description": "Include stopped containers. Defaults to false.",
            },
        },
        "additionalProperties": False,
    },
)
def docker_ps(all: bool = False) -> str:
    cmd = ["docker", "ps"]
    if all:
        cmd.append("-a")
    return run(cmd, timeout=_DEFAULT_TIMEOUT)


@tool(
    name="docker_logs",
    description="Get the last N lines of logs from a container by name.",
    parameters={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Container name.",
            },
            "lines": {
                "type": "integer",
                "description": "Number of last lines to fetch. Defaults to 100.",
            },
        },
        "required": ["name"],
        "additionalProperties": False,
    },
)
def docker_logs(name: str, lines: int = 100) -> str:
    return run(
        ["docker", "logs", "--tail", str(lines), name],
        timeout=_DEFAULT_TIMEOUT,
    )


@tool(
    name="docker_stop",
    description="Stop and remove a container by name. Idempotent — no error if absent.",
    parameters={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Container name.",
            },
        },
        "required": ["name"],
        "additionalProperties": False,
    },
)
def docker_stop(name: str) -> str:
    return run(["docker", "rm", "-f", name], timeout=_DEFAULT_TIMEOUT)
