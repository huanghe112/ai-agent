"""Agent — the loop that ties LLM, tools, and trace together.

The loop is intentionally short (~60 lines of real logic):

    while not done and i < max_iterations:
        resp = llm.chat(messages, tools)
        if resp has tool_calls:
            execute each, append observations
        else:
            return resp.content as final answer

That's the whole "Agent". Everything else is plumbing (trace, console,
event callbacks for the web UI).
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel

from .llm import LLMClient
from .tool import Tool, get_tools
from .redact import redact
from .trace import Trace


console = Console()


DEFAULT_SYSTEM_PROMPT = """You are an action-oriented AI agent for CI/CD tasks.

Rules:
1. ACT, don't verify. When the user gives a clear instruction, execute it
   directly — DO NOT pre-check that files exist, DO NOT read files just to
   confirm their content, DO NOT list directories "just in case". Trust the
   user's description and use the specialized tools.
2. Prefer the dedicated tool over `run_shell` whenever one matches the task
   (e.g. use `docker_build` instead of `run_shell("docker build ...")`).
3. After each tool result, decide one of: continue, change plan, or finish.
4. If a tool fails, read the error carefully and adapt — don't repeat the
   exact same call. Common Windows adaptations: `ls`->`dir`, `cat`->`type`,
   forward `/` vs backslash `\\` in paths.
5. When health checks fail immediately after starting a service, wait a few
   seconds and retry once or twice — services need startup time.
6. Final answer in the user's language. Be concise.
7. NEVER fabricate tool results — only report what tools actually returned."""


# Each tool result is truncated to this many characters before being sent back
# to the LLM. Prevents log floods from blowing up the context window.
_MAX_TOOL_OUTPUT_CHARS = 4000


# Event types emitted via the on_event callback.
EventType = str  # "start" | "think" | "tool_call" | "tool_result" | "final" | "error" | "done"


class Agent:
    def __init__(
        self,
        llm: LLMClient | None = None,
        tools: list[Tool] | None = None,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        max_iterations: int | None = None,
        runs_dir: str = "runs",
        on_event: Callable[[dict[str, Any]], None] | None = None,
        quiet_console: bool = False,
    ):
        """
        Args:
            on_event: Optional callback invoked on every significant event.
                Receives a dict like:
                    {"type": "tool_call", "step": 3, "name": "docker_build", "args": {...}}
                Used by the web UI to stream agent thinking. Safe to leave None
                for CLI usage — console output is unchanged.
            quiet_console: If True, suppress rich console output (web UI uses
                its own renderer via on_event).
        """
        self.llm = llm or LLMClient()
        self.tools = list(tools) if tools is not None else get_tools()
        self._allowed_tools = {tool.name: tool for tool in self.tools}
        self.system_prompt = system_prompt
        self.max_iterations = max_iterations or int(
            os.getenv("AGENT_MAX_ITERATIONS", "15")
        )
        self.trace = Trace(runs_dir=runs_dir)
        self.on_event = on_event
        self.quiet_console = quiet_console

    # ------------------------------------------------------------------ utils

    def _emit(self, event_type: EventType, **data: Any) -> None:
        """Fan-out a single event to trace + callback."""
        data = redact(data)
        self.trace.write(event_type, data)
        if self.on_event:
            try:
                self.on_event({"type": event_type, **data})
            except Exception as e:  # noqa: BLE001 — never let UI errors kill the loop
                console.print(f"[red][on_event error][/red] {type(e).__name__}: {e}")

    def _say(self, *args: Any, **kwargs: Any) -> None:
        if not self.quiet_console:
            console.print(*args, **kwargs)

    # ------------------------------------------------------------------- run

    def run(self, user_input: str) -> str:
        user_input = redact(user_input)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user_input},
        ]
        self._emit("start", task_id=self.trace.task_id, content=user_input)
        self._say(Panel(user_input, title="[bold cyan]User[/bold cyan]"))

        tool_schemas = [t.to_openai_schema() for t in self.tools] or None

        for step in range(1, self.max_iterations + 1):
            try:
                response = self.llm.chat(messages, tools=tool_schemas)
            except Exception as e:  # noqa: BLE001
                err = redact(f"LLM call failed: {type(e).__name__}: {e}")
                self._emit("error", step=step, message=err)
                self._say(f"[red]{err}[/red]")
                self._emit("done", task_id=self.trace.task_id)
                return err

            msg = response.choices[0].message

            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": redact(msg.content),
            }
            if msg.tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ]
            messages.append(assistant_msg)

            if msg.content:
                self._emit("think", step=step, content=msg.content)
                self._say(
                    f"[blue][step {step} · think][/blue] {redact(msg.content)}"
                )

            if not msg.tool_calls:
                final = redact(msg.content or "")
                self._emit("final", step=step, content=final)
                self._say(
                    Panel(
                        Markdown(final) if final else "(empty)",
                        title="[bold green]Final Answer[/bold green]",
                    )
                )
                self._emit("done", task_id=self.trace.task_id)
                return final

            for tc in msg.tool_calls:
                name = tc.function.name
                raw_args = tc.function.arguments or "{}"
                try:
                    args = json.loads(raw_args)
                except json.JSONDecodeError:
                    args = {}

                self._emit("tool_call", step=step, name=name, args=args)
                self._say(
                    f"[yellow][step {step} · tool][/yellow] "
                    f"{name}({json.dumps(redact(args), ensure_ascii=False)})"
                )

                tool_obj = self._allowed_tools.get(name)
                if tool_obj is None:
                    result = f"[Error] Tool not authorized for this run: {name}"
                elif not isinstance(args, dict):
                    result = "[Error] Tool arguments must be an object."
                else:
                    result = tool_obj.run(args)
                result = redact(result)

                if len(result) > _MAX_TOOL_OUTPUT_CHARS:
                    result = (
                        result[:_MAX_TOOL_OUTPUT_CHARS]
                        + f"\n... [truncated, total {len(result)} chars]"
                    )

                self._emit("tool_result", step=step, name=name, result=result)
                preview = result if len(result) <= 500 else result[:500] + "..."
                self._say(f"[green][result][/green] {preview}")

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result,
                    }
                )

        msg_text = (
            f"[Agent] Reached max_iterations={self.max_iterations} "
            f"without a final answer."
        )
        self._emit("error", message=msg_text)
        self._emit("done", task_id=self.trace.task_id)
        self._say(f"[red]{msg_text}[/red]")
        return msg_text
