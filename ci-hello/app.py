"""ci-hello — minimal FastAPI demo service.

Two endpoints:
  - GET /         -> hello world
  - GET /healthz  -> liveness probe target

This is the service the agent will build, deploy, and health-check.
"""

from __future__ import annotations

import os
import socket

from fastapi import FastAPI


APP_VERSION = os.getenv("APP_VERSION", "v1")
HOSTNAME = socket.gethostname()


app = FastAPI(title="ci-hello", version=APP_VERSION)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": "ci-hello",
        "version": APP_VERSION,
        "host": HOSTNAME,
        "message": "hello from ci-hello",
    }


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": APP_VERSION}
