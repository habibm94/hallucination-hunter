"""Provider abstraction layer.

Defines the contract every LLM provider adapter must satisfy.
The evaluation pipeline (extractor, verifier) depends only on this
interface, never on a concrete provider — enabling drop-in replacement
of Gemini, OpenAI, Anthropic, or Grok without touching business logic.
"""

from __future__ import annotations

import json
import re
import time
from abc import ABC, abstractmethod
from typing import Any

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ProviderError(Exception):
    """Base exception for all provider-related failures."""


class AuthenticationError(ProviderError):
    """Raised when API credentials are missing or rejected."""


class RateLimitError(ProviderError):
    """Raised when the provider's quota is exhausted after retries."""


class ResponseParseError(ProviderError):
    """Raised when the provider's response cannot be decoded as JSON."""


# ---------------------------------------------------------------------------
# Abstract base
# ---------------------------------------------------------------------------


class LLMProvider(ABC):
    """Abstract base class for LLM provider adapters.

    Subclasses must implement ``call`` to perform the actual HTTP request
    to their provider's API. The ``parse_json`` utility is shared so that
    all providers benefit from the same resilient JSON extraction logic.

    Args:
        api_key: Provider API key. Must be non-empty.
        model: Model identifier string (provider-specific).
    """

    def __init__(self, api_key: str, model: str) -> None:
        if not api_key or not api_key.strip():
            raise AuthenticationError("A non-empty API key is required.")
        self.api_key = api_key
        self.model = model

    # Retry policy, shared by every provider. Subclasses may override.
    request_delay_s: float = 0.5  # pause after each success (free-tier pacing)
    max_retries: int = 3
    retry_base_s: float = 5.0  # back-off: 5 s, 10 s, ...

    def call(self, prompt: str) -> str:
        """Send a prompt and return the raw text response (expected JSON).

        Retries rate-limit errors with exponential back-off, maps provider
        SDK errors to this module's exceptions, and paces requests.

        Raises:
            AuthenticationError: If credentials are rejected by the API.
            RateLimitError: If rate limits persist after all retries.
            ProviderError: For all other provider-side errors.
        """
        for attempt in range(self.max_retries):
            try:
                text = self._send(prompt)
            except ProviderError:
                raise
            except Exception as exc:
                kind = self._error_kind(exc)
                if kind == "auth":
                    raise AuthenticationError(
                        f"{self.name} rejected the API key. Check it and try again."
                    ) from exc
                if kind == "rate":
                    if attempt < self.max_retries - 1:
                        time.sleep(self.retry_base_s * (2**attempt))
                        continue
                    raise RateLimitError(
                        f"{self.name} rate limit persisted after {self.max_retries} attempts."
                    ) from exc
                raise ProviderError(f"{self.name} call failed: {exc}") from exc
            if self.request_delay_s:
                time.sleep(self.request_delay_s)
            return text or ""
        raise ProviderError("Unexpected exit from retry loop.")  # pragma: no cover

    @abstractmethod
    def _send(self, prompt: str) -> str:
        """Perform one API request and return the text. May raise SDK errors."""

    def _error_kind(self, exc: Exception) -> str | None:
        """Classify an SDK exception as ``"auth"``, ``"rate"`` or ``None``."""
        msg = str(exc).lower()
        if any(
            t in msg
            for t in (
                "401",
                "403",
                "api key not valid",
                "invalid api key",
                "invalid_api_key",
                "unauthorized",
                "permission_denied",
            )
        ):
            return "auth"
        if any(
            t in msg for t in ("429", "rate limit", "rate_limit", "quota", "resource_exhausted")
        ):
            return "rate"
        return None

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable provider identifier, e.g. ``'gemini'``."""

    @staticmethod
    def parse_json(text: str) -> Any:
        """Extract and parse JSON from a model response.

        Handles the most common LLM output quirks:
        - Markdown code fences (```json ... ```)
        - Leading / trailing whitespace or prose preamble
        - JSON object or array embedded in surrounding text

        Args:
            text: Raw text response from the model.

        Returns:
            Parsed JSON value (dict, list, or primitive).

        Raises:
            ResponseParseError: If no valid JSON can be extracted.
        """
        cleaned = text.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            pass

        # Second attempt: extract the first JSON object or array in the text.
        match = re.search(r"(\{.*\}|\[.*\])", cleaned, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass

        raise ResponseParseError(f"Could not parse JSON from model response: {text[:300]!r}")
