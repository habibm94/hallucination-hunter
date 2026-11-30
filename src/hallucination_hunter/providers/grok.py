"""Grok (xAI) provider. OpenAI-compatible API at https://api.x.ai/v1.

Keys: https://console.x.ai
"""

from __future__ import annotations

from hallucination_hunter.providers.openai import OpenAICompatibleProvider

GROK_MODELS: dict[str, str] = {
    "grok-3-mini": "Fast · pay-per-use",
    "grok-3": "Powerful · pay-per-use",
}
DEFAULT_GROK_MODEL = "grok-3-mini"


class GrokProvider(OpenAICompatibleProvider):
    base_url = "https://api.x.ai/v1"

    def __init__(self, api_key: str, model: str = DEFAULT_GROK_MODEL) -> None:
        super().__init__(api_key=api_key, model=model)

    @property
    def name(self) -> str:
        return "grok"
