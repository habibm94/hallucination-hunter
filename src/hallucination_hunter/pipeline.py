"""Main evaluation pipeline.

``HallucinationHunter`` is the single entry point for all audits. It wires
together ``ClaimExtractor``, ``NLIVerifier``, ``TaxonomyClassifier``, and
``MetricsEngine`` and exposes a clean API for single audits, batch audits,
and file-based use.

Every stage is wrapped in defensive error handling: any exception that
escapes a stage is converted into a typed ``HallucinationHunterError``
with a stable code. Callers should catch ``HallucinationHunterError`` and
read ``err.detail`` for structured display.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from dotenv import load_dotenv

from hallucination_hunter.errors import (
    AuthError,
    HallucinationHunterError,
    InputError,
    InternalError,
    NetworkError,
    ParseError,
    ProviderError,
    RateLimitError,
    SafetyError,
    make_error,
    validate_answer,
    validate_question,
    validate_source,
)
from hallucination_hunter.extraction import ClaimExtractor
from hallucination_hunter.metrics import MetricsEngine
from hallucination_hunter.models import AuditReport, ClaimResult, Verdict
from hallucination_hunter.providers import PROVIDER_DEFAULT_MODELS, create_provider
from hallucination_hunter.providers.base import (
    AuthenticationError as ProviderAuthenticationError,
)
from hallucination_hunter.providers.base import (
    ProviderError as ProviderRuntimeError,
)
from hallucination_hunter.providers.base import (
    RateLimitError as ProviderRateLimitError,
)
from hallucination_hunter.providers.base import (
    ResponseParseError as ProviderParseError,
)
from hallucination_hunter.relevance import RelevanceJudge
from hallucination_hunter.taxonomy import TaxonomyClassifier
from hallucination_hunter.verification import NLIVerifier

load_dotenv()


PROVIDER_ENV_KEYS: dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "grok": "XAI_API_KEY",
    "groq": "GROQ_API_KEY",
}


def default_model(provider: str) -> str:
    """``<PROVIDER>_MODEL`` from the environment, else the built-in default."""
    key = provider.lower().strip()
    return os.getenv(f"{key.upper()}_MODEL") or PROVIDER_DEFAULT_MODELS.get(key, "")


def provider_env_key(provider: str) -> str:
    """Environment variable holding the API key for ``provider``."""
    return PROVIDER_ENV_KEYS.get(provider.lower().strip(), "GEMINI_API_KEY")


class HallucinationHunter:
    """Orchestrates the full RAG Triad evaluation pipeline.

    Wires together four stateless components:
        1. ``ClaimExtractor``      — breaks the answer into atomic claims.
        2. ``NLIVerifier``         — checks each claim against the source.
        3. ``TaxonomyClassifier``  — classifies hallucination types per claim.
        4. ``MetricsEngine``       — computes faithfulness and builds the report.

    Args:
        api_key: Provider API key. Falls back to the provider's own
            environment variable (see ``PROVIDER_ENV_KEYS``) when omitted.
        provider: Provider name string (default: ``'gemini'``).
        model: Model identifier. Default: ``<PROVIDER>_MODEL`` env var, else
            the provider's built-in default (see ``PROVIDER_DEFAULT_MODELS``).
        max_workers: Parallel judge calls per audit. Default: ``HH_MAX_WORKERS``
            env var, else 4. Use 1 on tight free-tier rate limits.
        _provider_instance: Internal use only — pre-built provider, used
            by the UI and tests to avoid re-instantiating.

    Raises:
        AuthError: If no API key can be resolved.
        ProviderError: If the provider name is not registered.
    """

    def __init__(
        self,
        api_key: str | None = None,
        provider: str = "gemini",
        model: str | None = None,
        _provider_instance=None,
        max_workers: int | None = None,
    ) -> None:
        self.max_workers = max(1, max_workers or int(os.getenv("HH_MAX_WORKERS", "4")))
        if _provider_instance is not None:
            self._llm = _provider_instance
        else:
            try:
                resolved_key = api_key or os.getenv(provider_env_key(provider), "")
                model = model or default_model(provider)
                self._llm = create_provider(provider, resolved_key, model)
            except ProviderAuthenticationError as e:
                raise AuthError(
                    make_error(
                        "HH-AUTH-001",
                        context={"provider": provider, "underlying": str(e)},
                    )
                ) from e
            except ValueError as e:
                # create_provider raises ValueError for unknown provider name
                raise ProviderError(
                    make_error(
                        "HH-PROVIDER-001",
                        context={"provider": provider, "underlying": str(e)},
                        message_override=str(e),
                    )
                ) from e

        self._extractor = ClaimExtractor(self._llm)
        self._verifier = NLIVerifier(self._llm)
        self._taxonomy = TaxonomyClassifier(self._llm)
        self._relevance = RelevanceJudge(self._llm)
        self._scorer = MetricsEngine()
        self.provider_name = provider
        self.model_name = model

    def audit(
        self,
        source: str,
        question: str,
        answer: str,
        progress_callback: Callable[[str], None] | None = None,
    ) -> AuditReport:
        """Run a complete hallucination audit on a single triplet.

        Args:
            source: Ground-truth document provided to the LLM.
            question: The question posed to the LLM.
            answer: The LLM response to audit.
            progress_callback: Optional callable receiving short status
                strings, used for UI progress indicators.

        Returns:
            Complete :class:`AuditReport` with per-claim results and scores.

        Raises:
            InputError: One of the inputs failed validation.
            AuthError: Provider rejected the API key.
            RateLimitError: Provider rate limit hit.
            NetworkError: Connection or timeout failure.
            ParseError: LLM returned malformed output.
            SafetyError: Provider safety filter blocked the request.
            ProviderError: Provider unavailable or model unsupported.
            InternalError: Unexpected pipeline failure (should not occur
                in normal operation).
        """

        def _progress(msg: str) -> None:
            if progress_callback:
                # Never let a UI callback failure break the pipeline.
                with contextlib.suppress(Exception):
                    progress_callback(msg)

        # ------- Stage 0: input validation (no LLM calls) -------
        for validator, value in (
            (validate_source, source),
            (validate_question, question),
            (validate_answer, answer),
        ):
            err = validator(value)
            if err is not None:
                raise InputError(err)

        # ------- Stage 1: claim extraction -------
        _progress("Extracting claims\u2026")
        try:
            claims = self._extractor.extract(answer)
        except HallucinationHunterError:
            raise  # already structured
        except Exception as e:
            raise self._wrap_provider_exception(e, stage="extraction") from e

        if not claims:
            raise ParseError(
                make_error(
                    "HH-PARSE-002",
                    context={"answer_length": len(answer)},
                )
            )

        # ------- Stage 2: verification + relevance, in parallel -------
        # Claims are independent, so up to ``max_workers`` judge calls run
        # at once (I/O bound). Relevance runs alongside and is non-fatal.
        _progress(f"Verifying {len(claims)} claim(s)\u2026")
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            relevance_future = pool.submit(self._relevance.score, source, question, answer)
            try:
                results = list(pool.map(lambda c: self._verifier.verify(c, source), claims))
            except HallucinationHunterError:
                raise
            except Exception as e:
                raise self._wrap_provider_exception(e, stage="verification") from e

            # ------- Stage 2.5: taxonomy for non-ENTAIL claims (non-fatal) -------
            _progress("Classifying hallucination types\u2026")

            def _tag(cr: ClaimResult) -> ClaimResult:
                if cr.verdict == Verdict.ENTAIL:
                    return cr
                try:
                    tags = self._taxonomy.classify(cr.claim, cr.verdict, source)
                except Exception:
                    tags = []  # keep the claim, just without type tags
                return cr.model_copy(update={"hallucination_tags": tags})

            enriched_results = list(pool.map(_tag, results))

            _progress("Scoring relevance\u2026")
            try:
                relevance = relevance_future.result()
            except Exception:
                relevance = None  # informational metric; never fails the audit

        # ------- Stage 3: metrics (pure compute, no LLM) -------
        _progress("Calculating metrics\u2026")
        try:
            return self._scorer.build_report(source, question, answer, enriched_results, relevance)
        except Exception as e:
            raise InternalError(
                make_error(
                    "HH-INTERNAL-001",
                    context={"stage": "metrics", "underlying": str(e)},
                )
            ) from e

    def audit_pair(
        self,
        source: str,
        question: str,
        answer_a: str,
        answer_b: str,
        progress_callback: Callable[[str], None] | None = None,
    ) -> tuple[AuditReport, AuditReport]:
        """Run two audits on the same source/question with different answers.

        Args:
            source: Ground-truth document.
            question: The question posed to the LLM.
            answer_a: First LLM response.
            answer_b: Second LLM response.
            progress_callback: Optional status callback.

        Returns:
            Tuple of ``(report_a, report_b)``.
        """

        def _cb_a(msg: str) -> None:
            if progress_callback:
                progress_callback(f"[A] {msg}")

        def _cb_b(msg: str) -> None:
            if progress_callback:
                progress_callback(f"[B] {msg}")

        report_a = self.audit(source, question, answer_a, progress_callback=_cb_a)
        report_b = self.audit(source, question, answer_b, progress_callback=_cb_b)
        return report_a, report_b

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _wrap_provider_exception(exc: Exception, *, stage: str) -> HallucinationHunterError:
        """Map any exception from a provider/extractor/verifier call onto
        a typed :class:`HallucinationHunterError` with a stable code."""

        if isinstance(exc, ProviderAuthenticationError):
            return AuthError(
                make_error(
                    "HH-AUTH-002",
                    context={"stage": stage, "underlying": str(exc)},
                )
            )
        if isinstance(exc, ProviderRateLimitError):
            return RateLimitError(
                make_error(
                    "HH-RATE-001",
                    context={"stage": stage, "underlying": str(exc)},
                )
            )
        if isinstance(exc, ProviderParseError):
            return ParseError(
                make_error(
                    "HH-PARSE-001",
                    context={"stage": stage, "underlying": str(exc)},
                )
            )
        if isinstance(exc, ProviderRuntimeError):
            # Generic provider error — try to detect network/safety from message
            msg = str(exc).lower()
            if any(t in msg for t in ("timeout", "timed out", "deadline")):
                return NetworkError(
                    make_error(
                        "HH-NETWORK-002",
                        context={"stage": stage, "underlying": str(exc)},
                    )
                )
            if any(t in msg for t in ("connection", "unreachable", "dns", "network")):
                return NetworkError(
                    make_error(
                        "HH-NETWORK-001",
                        context={"stage": stage, "underlying": str(exc)},
                    )
                )
            if any(t in msg for t in ("safety", "blocked", "harm", "filter")):
                return SafetyError(
                    make_error(
                        "HH-SAFETY-001",
                        context={"stage": stage, "underlying": str(exc)},
                    )
                )
            return ProviderError(
                make_error(
                    "HH-PROVIDER-001",
                    context={"stage": stage, "underlying": str(exc)},
                    message_override=str(exc),
                )
            )

        # Last resort: anything else is a bug.
        return InternalError(
            make_error(
                "HH-INTERNAL-001",
                context={
                    "stage": stage,
                    "exc_type": type(exc).__name__,
                    "underlying": str(exc),
                },
            )
        )
