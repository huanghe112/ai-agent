"""Deploy CLI — run the repo_to_prod Pipeline from the command line.

Usage:
    python deploy.py <repo_url_or_path>
    python deploy.py ci-hello --service ci-hello --env dev
    python deploy.py https://github.com/foo/bar.git --service bar
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from rich.console import Console

from envs.bootstrap import load_project_env
from envs.config import get_env_config

load_project_env()

import tools  # noqa: F401, E402  register tools
from pipeline import PipelineContext  # noqa: E402
from pipelines import build_repo_to_prod  # noqa: E402


console = Console()


# ANSI color per event class — same palette as the web UI
_PALETTE = {
    "pipeline_start": "bold cyan",
    "pipeline_done": "bold magenta",
    "stage_start": "yellow",
    "stage_attempt": "dim yellow",
    "stage_done": "green",
    "stage_skipped": "dim",
    "stage_failed": "bold red",
    "stage_rolled_back": "red",
    "stage_log": "dim",
    "rule_healing": "bold green",
    "think": "blue",
    "tool_call": "yellow",
    "tool_result": "green",
    "final": "magenta",
    "error": "bold red",
}


def _format_event(ev: dict[str, Any]) -> str:
    et = ev.get("type", "?")
    style = _PALETTE.get(et, "white")
    stage = ev.get("stage") or ev.get("pipeline") or ""

    # Build suffix from the FIRST non-empty field in priority order.
    # Using .get(...) returns None for missing keys, which is falsy.
    suffix = ""
    if ev.get("summary"):
        suffix = f" — {ev['summary']}"
    elif ev.get("message"):
        suffix = f" — {ev['message']}"
    elif et == "pipeline_done":
        bits = [ev.get("status", "?")]
        if ev.get("duration_s") is not None:
            bits.append(f"{ev['duration_s']}s")
        if ev.get("service_url"):
            bits.append(ev["service_url"])
        suffix = " — " + " · ".join(bits)
    elif ev.get("error"):
        suffix = f" — {ev['error']}"
    elif ev.get("outputs"):
        suffix = f" — {json.dumps(ev['outputs'], ensure_ascii=False)[:200]}"
    elif ev.get("status"):
        suffix = f" — {ev['status']}"

    # rich uses [name] as markup. Escape the event_type brackets so they print literally.
    return f"[{style}]\\[{et}][/{style}] {stage}{suffix}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Repo → Production pipeline runner.",
    )
    parser.add_argument(
        "repo",
        help="Git URL (https://...) or local path (e.g. 'ci-hello').",
    )
    parser.add_argument(
        "--service",
        default=None,
        help="Service name (used for container/image naming). Default = repo dir name.",
    )
    parser.add_argument(
        "--env",
        default="dev",
        choices=["dev", "staging", "prod"],
        help="Target environment. Default 'dev'.",
    )
    args = parser.parse_args()

    service = args.service or _derive_service_name(args.repo)
    ctx = PipelineContext(
        repo_url=args.repo,
        env=args.env,
        service_name=service,
    )

    pipeline = build_repo_to_prod()

    console.print(
        f"[bold cyan]▶ Pipeline:[/bold cyan] {pipeline.name} "
        f"[dim]({len(pipeline.stages)} stages)[/dim]"
    )
    console.print(
        f"[bold cyan]▶ Repo:[/bold cyan]    {ctx.repo_url}"
    )
    cfg = get_env_config(args.env)
    console.print(
        f"[bold cyan]▶ Service:[/bold cyan] {ctx.service_name}   "
        f"[bold cyan]Env:[/bold cyan] {ctx.env}   "
        f"[bold cyan]K8s NS:[/bold cyan] {cfg.k8s_namespace}\n"
    )

    def on_event(ev: dict[str, Any]) -> None:
        console.print(_format_event(ev))

    result = pipeline.execute(ctx, on_event=on_event)

    console.print()
    if result.status == "success":
        console.print(
            f"[bold green]✓ Deployed successfully[/bold green] "
            f"({result.duration_s}s)"
        )
        if ctx.service_url:
            console.print(f"  URL: [link]{ctx.service_url}[/link]")
        access = ctx.artifacts.get("access_urls") or {}
        if access.get("in_cluster_url") and access.get("in_cluster_url") != ctx.service_url:
            console.print(f"  In-cluster: {access['in_cluster_url']}")
        if ctx.image_ref:
            console.print(f"  Image: {ctx.image_ref}")
        return 0
    elif result.status == "failed":
        console.print(
            f"[bold red]✗ Pipeline failed[/bold red] "
            f"at stage [yellow]{result.failed_stage}[/yellow] (no rollback)"
        )
        console.print(f"  Error: {result.error}")
        return 1
    else:
        console.print(
            f"[bold red]✗ Pipeline {result.status}[/bold red] "
            f"failed at stage [yellow]{result.failed_stage}[/yellow]"
        )
        console.print(f"  Error: {result.error}")
        return 1


def _derive_service_name(repo: str) -> str:
    import os
    base = os.path.basename(repo.rstrip("/\\"))
    if base.endswith(".git"):
        base = base[:-4]
    return base or "app"


if __name__ == "__main__":
    sys.exit(main())
