"""Google Gemini provider (default; free tier available).

Uses the current ``google-genai`` SDK. The older ``google-generativeai``
package is end-of-life. Keys: https://aistudio.google.com/app/apikey
Free-tier limits change; check AI Studio for current numbers.
"""

from __future__ import annotations

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from hallucination_hunter.providers.base import LLMProvider

GEMINI_MODELS: dict[str, str] = {
    "gemini-2.5-flash-lite": "Gemini 2.5 Flash-Lite · free tier, fastest",
    "gemini-2.5-flash": "Gemini 2.5 Flash · free tier",
    "gemini-2.5-pro": "Gemini 2.5 Pro · free tier, lowest quota",
}
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash-lite"


class GeminiProvider(LLMProvider):
    """Temperature 0 and JSON response mode for deterministic judging."""

    def __init__(self, api_key: str, model: str = DEFAULT_GEMINI_MODEL) -> None:
        super().__init__(api_key, model)
        self._client = genai.Client(api_key=self.api_key)
        self._config = genai_types.GenerateContentConfig(
            temperature=0.0,
            response_mime_type="application/json",
        )

    @property
    def name(self) -> str:
        return "gemini"

    def _send(self, prompt: str) -> str:
        response = self._client.models.generate_content(
            model=self.model, contents=prompt, config=self._config
        )
        return response.text

    def _error_kind(self, exc: Exception) -> str | None:
        if isinstance(exc, genai_errors.APIError):
            if exc.code == 429:
                return "rate"
            # Gemini answers a bad key with 400 "API key not valid" or 401/403.
            if exc.code in (401, 403) or "api key" in str(exc).lower():
                return "auth"
        return super()._error_kind(exc)
