"""Metric calculation for the RAG Triad framework.

Aggregates per-claim verification results into the three quality metrics
that comprise the RAG Triad: Faithfulness (groundedness), Answer Relevance
and Context Relevance. Faithfulness is the primary signal for hallucination
detection and the only one that sets the PASS / WARNING / FAIL status.
"""

from __future__ import annotations

from hallucination_hunter.models import (
    PASS_THRESHOLD,
    WARNING_THRESHOLD,
    AuditReport,
    AuditStatus,
    ClaimResult,
)
from hallucination_hunter.relevance import RelevanceScores


class MetricsEngine:
    """Calculates aggregate metrics and assembles audit reports."""

    @staticmethod
    def faithfulness(claim_results: list[ClaimResult]) -> float:
        """Compute faithfulness as the mean of claim scores.

        Returns 0.0 when no claims are present, since an answer that asserts
        nothing cannot be considered grounded.
        """
        if not claim_results:
            return 0.0
        return sum(c.score for c in claim_results) / len(claim_results)

    @staticmethod
    def status_for(faithfulness_score: float) -> AuditStatus:
        """Map a faithfulness score to a discrete pass/warning/fail status."""
        if faithfulness_score >= PASS_THRESHOLD:
            return AuditStatus.PASS
        if faithfulness_score >= WARNING_THRESHOLD:
            return AuditStatus.WARNING
        return AuditStatus.FAIL

    @classmethod
    def build_report(
        cls,
        source: str,
        question: str,
        answer: str,
        claim_results: list[ClaimResult],
        relevance: RelevanceScores | None = None,
    ) -> AuditReport:
        """Assemble a complete ``AuditReport`` from verified claims.

        Args:
            source: The ground-truth source document.
            question: The question that was asked.
            answer: The LLM response under audit.
            claim_results: Per-claim verification outcomes.
            relevance: Answer / context relevance, if measured.

        Returns:
            A populated ``AuditReport`` with computed metrics and status.
        """
        faithfulness = cls.faithfulness(claim_results)
        relevance = relevance or RelevanceScores()
        return AuditReport(
            source=source,
            question=question,
            answer=answer,
            claims=claim_results,
            faithfulness_score=faithfulness,
            answer_relevance_score=relevance.answer_relevance,
            context_relevance_score=relevance.context_relevance,
            status=cls.status_for(faithfulness),
        )
