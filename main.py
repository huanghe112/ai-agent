"""CLI entrypoint.

Usage:
    python main.py "your task in natural language"

Examples:
    python main.py "看看当前目录有哪些 Python 文件"
    python main.py "git status 一下，告诉我有什么改动"
    python main.py "python --version 和 pip --version 各是多少？"
"""

from __future__ import annotations

import sys

from envs.bootstrap import load_project_env

load_project_env()

import tools  # noqa: F401  (side-effect: register all tools)

from agent import Agent


console = Console()


def main() -> int:
    if len(sys.argv) < 2:
        console.print(
            '[bold red]Usage:[/bold red] python main.py "<your task>"\n'
            '[dim]Example:[/dim] python main.py "看看当前目录有哪些 Python 文件"'
        )
        return 1

    task = " ".join(sys.argv[1:]).strip()
    if not task:
        console.print("[bold red]Empty task.[/bold red]")
        return 1

    try:
        agent = Agent()
    except (RuntimeError, ValueError) as e:
        console.print(f"[bold red]Init failed:[/bold red] {e}")
        console.print(
            "[dim]Hint: copy .env.example to .env and fill in your API key.[/dim]"
        )
        return 2

    agent.run(task)
    console.print(
        f"[dim]Trace saved to:[/dim] [bold]{agent.trace.path}[/bold]"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
