"""LLM client wrapper.

Supports any OpenAI-compatible provider via `LLM_PROVIDER` env var:
  - openai    (default model: gpt-4o-mini)
  - deepseek  (default model: deepseek-chat)

Why one client class instead of an abstract base?
  Both providers speak the OpenAI Chat Completions + function calling protocol,
  so a thin wrapper that just swaps `base_url` and `api_key` is enough.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from openai import OpenAI


@dataclass(frozen=True)
class ProviderConfig:
    base_url: str | None
    default_model: str
    api_key_env: str


_PROVIDERS: dict[str, ProviderConfig] = {
    "openai": ProviderConfig(
        base_url=None,
        default_model="gpt-4o-mini",
        api_key_env="OPENAI_API_KEY",
    ),
    "deepseek": ProviderConfig(
        base_url="https://api.deepseek.com",
        default_model="deepseek-chat",
        api_key_env="DEEPSEEK_API_KEY",
    ),
}


class LLMClient:
    """Thin OpenAI-compatible chat client."""

    def __init__(self, provider: str | None = None, model: str | None = None):
        provider = (provider or os.getenv("LLM_PROVIDER", "openai")).lower()
        if provider not in _PROVIDERS:
            raise ValueError(
                f"Unsupported LLM_PROVIDER: {provider!r}. "
                f"Choose one of: {sorted(_PROVIDERS)}"
            )

        cfg = _PROVIDERS[provider]
        api_key = os.getenv(cfg.api_key_env)
        if not api_key:
            raise RuntimeError(
                f"Missing API key. Please set {cfg.api_key_env} in your .env file."
            )

        self.provider = provider
        self.model = model or os.getenv("LLM_MODEL") or cfg.default_model
        self.client = OpenAI(api_key=api_key, base_url=cfg.base_url)

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ):
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        return self.client.chat.completions.create(**kwargs)
