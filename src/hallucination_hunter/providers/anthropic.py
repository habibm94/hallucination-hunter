"""Anthropic (Claude) provider. Keys: https://console.anthropic.com

The messages API has no JSON mode, so a JSON-only instruction is appended
to every prompt. Retry and error mapping live in :class:`LLMProvider`.
"""

from __future__ import annotations

import anthropic as _anthropic

from hallucination_hunter.providers.base import LLMProvider

ANTHROPIC_MODELS: dict[str, str] = {
    "claude-haiku-4-5": "Fast · pay-per-use",
    "claude-sonnet-4-6": "Balanced · pay-per-use",
}
DEFAULT_ANTHROPIC_MODEL = "claude-haiku-4-5"

_JSON_SUFFIX = "\n\nRespond with valid JSON only. No explanation, no markdown, no preamble."


class AnthropicProvider(LLMProvider):
    def __init__(self, api_key: str, model: str = DEFAULT_ANTHROPIC_MODEL) -> None:
        super().__init__(api_key=api_key, model=model)
        self._client = _anthropic.Anthropic(api_key=api_key)

    @property
    def name(self) -> str:
        return "anthropic"

    def _send(self, prompt: str) -> str:
        response = self._client.messages.create(
            model=self.model,
            max_tokens=1024,
            temperature=0.0,
            messages=[{"role": "user", "content": prompt + _JSON_SUFFIX}],
        )
        return response.content[0].text

    def _error_kind(self, exc: Exception) -> str | None:
        if isinstance(exc, _anthropic.AuthenticationError):
            return "auth"
        if isinstance(exc, _anthropic.RateLimitError):
            return "rate"
        return None
