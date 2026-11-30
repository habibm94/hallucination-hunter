"""OpenAI provider, plus the shared base for OpenAI-compatible APIs.

Grok (xAI) and Groq expose the same chat-completions API, so they
subclass :class:`OpenAICompatibleProvider` and only change the base URL.
Retry, back-off and error mapping live in :class:`LLMProvider`.
"""

from __future__ import annotations

import openai as _openai

from hallucination_hunter.providers.base import LLMProvider

OPENAI_MODELS: dict[str, str] = {
    "gpt-4o-mini": "Fast · pay-per-use",
    "gpt-4o": "Powerful · pay-per-use",
}
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


class OpenAICompatibleProvider(LLMProvider):
    """Any provider that speaks the OpenAI chat-completions API."""

    base_url: str | None = None  # None = api.openai.com

    def __init__(self, api_key: str, model: str) -> None:
        super().__init__(api_key=api_key, model=model)
        self._client = _openai.OpenAI(api_key=api_key, base_url=self.base_url)

    def _send(self, prompt: str) -> str:
        response = self._client.chat.completions.create(
            model=self.model,
            temperature=0.0,
            response_format={"type": "json_object"},
            messages=[{"role": "user", "content": prompt}],
        )
        return response.choices[0].message.content

    def _error_kind(self, exc: Exception) -> str | None:
        if isinstance(exc, _openai.AuthenticationError):
            return "auth"
        if isinstance(exc, _openai.RateLimitError):
            return "rate"
        return None


class OpenAIProvider(OpenAICompatibleProvider):
    """GPT models via https://platform.openai.com"""

    def __init__(self, api_key: str, model: str = DEFAULT_OPENAI_MODEL) -> None:
        super().__init__(api_key=api_key, model=model)

    @property
    def name(self) -> str:
        return "openai"
