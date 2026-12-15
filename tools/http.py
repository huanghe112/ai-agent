"""HTTP probe tool — used to verify a freshly-deployed service is healthy."""

from __future__ import annotations

import requests

from agent.tool import tool


@tool(
    name="health_check",
    description=(
        "Perform an HTTP GET and verify the response status code. Use this to "
        "confirm a service is up after deploying. Returns OK/FAIL + status code "
        "+ a short body preview."
    ),
    parameters={
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "Full URL to probe, e.g. 'http://localhost:8000/healthz'.",
            },
            "expect_status": {
                "type": "integer",
                "description": "Expected HTTP status code. Defaults to 200.",
            },
            "timeout": {
                "type": "integer",
                "description": "Request timeout in seconds. Defaults to 10.",
            },
        },
        "required": ["url"],
        "additionalProperties": False,
    },
)
def health_check(url: str, expect_status: int = 200, timeout: int = 10) -> str:
    try:
        r = requests.get(url, timeout=timeout)
    except requests.exceptions.ConnectionError as e:
        return f"[Health] FAIL — connection error to {url}: {e}"
    except requests.exceptions.Timeout:
        return f"[Health] FAIL — timeout after {timeout}s probing {url}"
    except Exception as e:  # noqa: BLE001
        return f"[Health] FAIL — {type(e).__name__}: {e}"

    ok = r.status_code == expect_status
    verdict = "OK" if ok else "FAIL"
    body_preview = (r.text or "")[:200].replace("\n", "\\n")
    return (
        f"[Health] {verdict} — GET {url}\n"
        f"  status_code: {r.status_code} (expected {expect_status})\n"
        f"  body_preview: {body_preview or '(empty)'}"
    )
