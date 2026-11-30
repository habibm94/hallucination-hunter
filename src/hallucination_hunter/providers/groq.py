"""Groq provider. OpenAI-compatible API, free tier available.

Keys: https://console.groq.com/keys
"""

from __future__ import annotations

from hallucination_hunter.providers.openai import OpenAICompatibleProvider

GROQ_MODELS: dict[str, str] = {
    "llama-3.3-70b-versatile": "Llama 3.3 70B · free tier",
    "llama-3.1-8b-instant": "Llama 3.1 8B · free tier, fastest",
}
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"


class GroqProvider(OpenAICompatibleProvider):
    base_url = "https://api.groq.com/openai/v1"
    request_delay_s = 0.3

    def __init__(self, api_key: str, model: str = DEFAULT_GROQ_MODEL) -> None:
        super().__init__(api_key=api_key, model=model)

    @property
    def name(self) -> str:
        return "groq"
