"""Web demo launcher.

Usage:
    python serve.py            # http://localhost:8765
    python serve.py --port 9000
    python serve.py --host 127.0.0.1  # local operator only

Tip: open http://localhost:8080 in a browser after starting.
"""

from __future__ import annotations

import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Agent-Driven Deploy web UI")
    parser.add_argument("--host", default="127.0.0.1", choices=["127.0.0.1", "::1"])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Auto-reload on file changes (dev only).",
    )
    args = parser.parse_args()

    print(f"\n  Agent-Driven Deploy")
    print(f"  ───────────────────")
    print(f"  Web UI  : http://{args.host if args.host != '0.0.0.0' else 'localhost'}:{args.port}")
    print(f"  CLI mode: python main.py \"<your task>\"")
    print()

    uvicorn.run(
        "server.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()
