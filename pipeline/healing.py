"""Stage-level Agent healing loop.

This is where "AI DevOps Engineer" actually lives:
  1. Something failed (docker build, pod CrashLoopBackOff, health check)
  2. Agent reads logs / describe output via tools
  3. Agent patches files (Dockerfile, k8s yaml) or re-applies
  4. Caller retries the operation

Pipeline skeleton (WHAT) stays in Stage classes; healing (HOW to recover) is here.
"""

from __future__ import annotations

from typing import Any, Callable

from agent import Agent
from agent.tool import Tool, get_tool
from tools import fs as fs_tools


HEALING_SYSTEM_PROMPT = """You are an expert AI DevOps engineer fixing a failed CI/CD step.

Rules:
1. Read the failure evidence (build log, kubectl describe, container logs) FIRST.
2. Identify the root cause in one sentence, then take the smallest fix.
3. Use write_text_file to patch Dockerfile or k8s YAML under the repo.
4. For missing env vars (e.g. DB_HOST), add them to the Deployment manifest env: section
   or create/patch a ConfigMap reference — do NOT invent external databases.
5. Do NOT run exploratory ls/dir unless you need a file you don't know the path of.
6. When you have applied a fix, end your message with the line: HEALING_DONE
7. Be concise. No filler."""


class StageHealer:
    """Run a focused Agent sub-loop inside one Pipeline stage."""

    def __init__(
        self,
        max_iterations: int = 8,
        quiet_console: bool = True,
    ):
        self.max_iterations = max_iterations
        self.quiet_console = quiet_console

    def run(
        self,
        task: str,
        *,
        repo_path: str,
        tool_names: list[str],
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> str:
        """Execute healing Agent. Returns final message (check for HEALING_DONE)."""

        tools: list[Tool] = []
        for name in tool_names:
            t = get_tool(name)
            if t is None:
                raise ValueError(f"Unknown healing tool: {name!r}")
            tools.append(t)

        def emit_adapter(ev: dict[str, Any]) -> None:
            ev = dict(ev)
            ev["healing"] = True
            if on_event:
                on_event(ev)

        agent = Agent(
            tools=tools,
            system_prompt=HEALING_SYSTEM_PROMPT,
            max_iterations=self.max_iterations,
            on_event=emit_adapter,
            quiet_console=self.quiet_console,
        )
        with fs_tools.allowed_root(repo_path):
            return agent.run(task)

    @staticmethod
    def succeeded(final_message: str) -> bool:
        return "HEALING_DONE" in (final_message or "")
