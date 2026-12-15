"""FastAPI server: web UI that streams Agent thinking over WebSocket.

Architecture:

    [Browser]  ── WS /api/stream ──>  [FastAPI]
                                          │
                          (Thread)  ┌─────┴──── on_event callback ─┐
                                    │                              │
                              Agent.run()                     asyncio.Queue
                                    │                              │
                                Tools / Docker                     │
                                                                   ▼
                                                       send_json back to browser

We run the Agent in a worker thread (its loop is synchronous and blocking),
and bridge thread → asyncio via `run_coroutine_threadsafe`.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import re
from urllib.parse import urlsplit
from agent.redact import redact
from pathlib import Path
from threading import Thread
from typing import Any

from envs.bootstrap import load_project_env
from envs.config import get_env_config

load_project_env()

import tools  # noqa: F401, E402 — register all tools at import
from agent import Agent  # noqa: E402
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pipeline import PipelineContext  # noqa: E402
from pipelines import build_repo_to_prod  # noqa: E402


_HERE = Path(__file__).parent
_STATIC = _HERE / "static"


# Single-user operator demo. Do not expose to a shared network.
_ACCESS_TOKEN = os.getenv("DEMO_ACCESS_TOKEN") or secrets.token_urlsafe(24)
if not os.getenv("DEMO_ACCESS_TOKEN"):
    print(f"Local demo access token: {_ACCESS_TOKEN}", flush=True)


def _local_origin(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin", "")
    host = ws.headers.get("host", "")
    try:
        parsed = urlsplit(origin)
        return (
            ws.client is not None and ws.client.host in {"127.0.0.1", "::1"}
            and parsed.scheme in {"http", "https"}
            and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            and parsed.netloc == host
        )
    except ValueError:
        return False


async def _authorized_payload(ws: WebSocket):
    if not _local_origin(ws):
        await ws.close(code=1008)
        return None
    await ws.accept()
    try:
        payload = await asyncio.wait_for(ws.receive_json(), timeout=15)
        token = payload.get("token", "") if isinstance(payload, dict) else ""
        if isinstance(token, str) and secrets.compare_digest(token.encode(), _ACCESS_TOKEN.encode()):
            payload.pop("token", None)
            return payload
    except (WebSocketDisconnect, ValueError, asyncio.TimeoutError):
        pass
    try:
        await ws.close(code=1008)
    except RuntimeError:
        pass
    return None


app = FastAPI(title="Agent-Driven Deploy", version="0.2.0")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
app.mount("/static", StaticFiles(directory=_STATIC), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(_STATIC / "index.html")


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/scenarios")
async def scenarios() -> JSONResponse:
    """Pre-canned tasks shown as one-click chips on the homepage."""
    return JSONResponse(
        [
            {
                "id": "list_docker",
                "title": "查看 docker 状态",
                "description": "列出本地容器（轻量、零副作用）",
                "task": "看看本地有哪些 docker 容器在跑？",
            },
            {
                "id": "runtime_version",
                "title": "查看 Docker 版本",
                "description": "只读检查 Docker 版本",
                "task": "查看 Docker 版本。",
            },
        ]
    )


@app.get("/api/pipeline-presets")
async def pipeline_presets() -> JSONResponse:
    """Pre-canned repos for the structured v2 Pipeline tab."""
    return JSONResponse(
        [
            {
                "id": "ci_hello_local",
                "title": "本地 ci-hello（推荐）",
                "description": "Python · FastAPI · 有 Dockerfile · 示例项目",
                "repo": "ci-hello",
                "service": "ci-hello",
                "env": "dev",
            },
            {
                "id": "ci_hello_k8s",
                "title": "本地 ci-hello（走 K8s mock 路径）",
                "description": "同上但 deploy_strategy=kubernetes (mock)",
                "repo": "ci-hello",
                "service": "ci-hello",
                "env": "staging",
            },
        ]
    )


@app.get("/api/tools")
async def list_tools() -> JSONResponse:
    """Show the registered tools on the homepage (for the demo wow-factor)."""
    from agent.tool import get_tools

    return JSONResponse(
        [
            {
                "name": t.name,
                "description": t.description,
                "params": list(t.parameters.get("properties", {}).keys()),
            }
            for t in get_tools()
        ]
    )


# --------------------------------------------------------------------- WebSocket

@app.websocket("/api/stream")
async def stream(ws: WebSocket) -> None:
    """Run one Agent task, streaming events back to the client.

    Protocol:
        1. Client connects, sends {"task": "..."} as the first message.
        2. Server runs Agent in a thread; for each event, sends JSON over WS.
        3. Final event has type="done"; server closes the socket.
    """
    first = await _authorized_payload(ws)
    if first is None:
        return

    task = first.get("task", "")
    task = task.strip() if isinstance(task, str) else ""
    if not task:
        await ws.send_json({"type": "error", "message": "Empty task."})
        await ws.close()
        return

    loop = asyncio.get_event_loop()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def on_event(event: dict[str, Any]) -> None:
        try:
            asyncio.run_coroutine_threadsafe(queue.put(redact(event)), loop)
        except RuntimeError:
            pass  # event loop already closed

    def run_agent_in_thread() -> None:
        try:
            from agent.tool import get_tools
            readonly = {"run_shell", "docker_ps"}
            agent = Agent(tools=[t for t in get_tools() if t.name in readonly],
                          on_event=on_event, quiet_console=True)
            agent.run(task)
        except Exception as e:  # noqa: BLE001
            on_event({"type": "error", "message": f"{type(e).__name__}: {e}"})
        finally:
            on_event({"type": "done"})

    Thread(target=run_agent_in_thread, daemon=True).start()

    try:
        while True:
            event = await queue.get()
            await ws.send_json(event)
            if event.get("type") == "done":
                break
    except WebSocketDisconnect:
        return
    finally:
        try:
            await ws.close()
        except RuntimeError:
            pass


# --------------------------------------------------------- Pipeline (v2) WS

@app.websocket("/api/pipeline-stream")
async def pipeline_stream(ws: WebSocket) -> None:
    """Run repo_to_prod pipeline and stream every event back.

    Protocol:
        Client sends: {"repo": "...", "service": "...", "env": "dev"}
        Server streams: pipeline_start / stage_* / pipeline_done / done
    """
    first = await _authorized_payload(ws)
    if first is None:
        return

    repo = first.get("repo", "")
    repo = repo.strip() if isinstance(repo, str) else ""
    if not repo:
        await ws.send_json({"type": "error", "message": "Empty repo URL/path."})
        await ws.close()
        return
    service = first.get("service") or _derive_service(repo)
    env = first.get("env") or "dev"
    if not isinstance(service, str) or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", service) or env not in ("dev", "staging"):
        await ws.send_json({"type": "error", "message": "Use a valid demo service name and dev/staging environment."})
        await ws.close(code=1008)
        return
    # Web UI is only for the bundled demo, not arbitrary host paths or repositories.
    if repo != "ci-hello":
        await ws.send_json({"type": "error", "message": "Web demo only accepts the bundled ci-hello repository. Use CLI for trusted projects."})
        await ws.close(code=1008)
        return

    loop = asyncio.get_event_loop()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def on_event(event: dict[str, Any]) -> None:
        try:
            asyncio.run_coroutine_threadsafe(queue.put(redact(event)), loop)
        except RuntimeError:
            pass

    def run_pipeline_in_thread() -> None:
        try:
            ctx = PipelineContext(repo_url=repo, env=env, service_name=service)
            cfg = get_env_config(env)
            on_event({
                "type": "pipeline_context",
                "env": env,
                "k8s_namespace": cfg.k8s_namespace,
                "service_name": service,
            })
            pipeline = build_repo_to_prod()
            result = pipeline.execute(ctx, on_event=on_event)
            on_event({
                "type": "pipeline_result",
                "status": result.status,
                "failed_stage": result.failed_stage,
                "error": result.error,
                "duration_s": result.duration_s,
                "service_url": ctx.service_url,
                "image_ref": ctx.image_ref,
                "access_urls": ctx.artifacts.get("access_urls"),
            })
        except Exception as e:  # noqa: BLE001
            on_event({"type": "error", "message": f"{type(e).__name__}: {e}"})
        finally:
            on_event({"type": "done"})

    Thread(target=run_pipeline_in_thread, daemon=True).start()

    try:
        while True:
            event = await queue.get()
            await ws.send_json(event)
            if event.get("type") == "done":
                break
    except WebSocketDisconnect:
        return
    finally:
        try:
            await ws.close()
        except RuntimeError:
            pass


def _derive_service(repo: str) -> str:
    import os
    base = os.path.basename(repo.rstrip("/\\"))
    if base.endswith(".git"):
        base = base[:-4]
    return base or "app"
