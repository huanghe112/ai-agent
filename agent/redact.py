"""Best-effort redaction for operator events and model observations."""
import os
import re

_SECRET_NAME = re.compile(r"(?i)(password|passwd|secret|token|api.?key|credential|authorization)")
_PATTERNS = (
    (re.compile(r"(?i)\bBearer\s+[^\s,;]+"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(\b(?:password|passwd|api[_-]?key|access[_-]?token|secret|authorization)\s*[:=]\s*)[^\s,;]+"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), "[REDACTED]"),
    (re.compile(r"(https?://)[^/@\s]+:[^/@\s]+@"), r"\1[REDACTED]@"),
)

def redact(value):
    if isinstance(value, dict):
        return {k: "[REDACTED]" if _SECRET_NAME.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if not isinstance(value, str):
        return value
    for key, secret in os.environ.items():
        if _SECRET_NAME.search(key) and secret and len(secret) >= 4:
            value = value.replace(secret, "[REDACTED]")
    for pattern, replacement in _PATTERNS:
        value = pattern.sub(replacement, value)
    return value
