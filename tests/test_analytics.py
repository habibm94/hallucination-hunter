"""Tests for batch analytics. Reference values are from standard tables."""

from __future__ import annotations

import pytest

from hallucination_hunter.analytics import (
    analyze,
    bootstrap_mean_ci,
    cohens_kappa,
    percentile,
    sign_test_p,
    wilson_interval,
)
from hallucination_hunter.batch import BatchResult, RowResult
from hallucination_hunter.metrics import MetricsEngine
from hallucination_hunter.models import (
    AuditReport,
    AuditStatus,
    ClaimResult,
    HallucinationTag,
    HallucinationType,
    Verdict,
)


def rep(
    score: float, context: float | None = 0.9, answer_rel: float | None = 0.9, types=()
) -> AuditReport:
    claims = [
        ClaimResult(
            claim="c",
            verdict=Verdict.CONTRADICT if types else Verdict.ENTAIL,
            score=0.0 if types else 1.0,
            hallucination_tags=[HallucinationTag(type=t) for t in types],
        )
    ]
    return AuditReport(
        source="s",
        question="q",
        answer="a",
        claims=claims,
        faithfulness_score=score,
        status=MetricsEngine.status_for(score),
        context_relevance_score=context,
        answer_relevance_score=answer_rel,
    )


def row(n, report=None, b=None, category="", expected="", seconds=1.0, **kw) -> RowResult:
    return RowResult(
        n,
        f"question {n}",
        "a",
        "s",
        "b" if b else "",
        report=report,
        report_b=b,
        category=category,
        expected=expected,
        duration_s=seconds,
        **kw,
    )


# ---------------------------------------------------------------- statistics helpers


class TestStatHelpers:
    def test_wilson_reference(self):
        lo, hi = wilson_interval(8, 10)
        assert (round(lo, 3), round(hi, 3)) == (0.49, 0.943)

    def test_wilson_edges(self):
        assert wilson_interval(0, 0) == (0.0, 0.0)
        lo, hi = wilson_interval(10, 10)
        assert hi == pytest.approx(1.0) and lo > 0.69

    def test_sign_test_reference(self):
        assert sign_test_p(9, 1) == pytest.approx(0.021484375)
        assert sign_test_p(5, 5) == 1.0 and sign_test_p(0, 0) == 1.0

    def test_kappa_reference(self):
        assert cohens_kappa(20, 5, 10, 15) == pytest.approx(0.4)
        assert cohens_kappa(0, 0, 0, 0) is None

    def test_percentile_matches_numpy_linear(self):
        assert percentile(list(range(1, 11)), 10) == pytest.approx(1.9)
        assert percentile([], 50) == 0.0

    def test_bootstrap_is_deterministic_and_brackets_mean(self):
        vals = [0.1, 0.3, 0.2, 0.5, 0.4, 0.2]
        lo, hi = bootstrap_mean_ci(vals)
        assert (lo, hi) == bootstrap_mean_ci(vals)
        assert lo <= sum(vals) / len(vals) <= hi


# ---------------------------------------------------------------- analyze


@pytest.fixture
def batch() -> BatchResult:
    return BatchResult(
        rows=[
            row(2, rep(1.0), category="billing", expected="PASS", seconds=2.0),
            row(3, rep(0.95), category="billing", expected="FAIL"),  # judge missed it (FN)
            row(
                4, rep(0.6, types=[HallucinationType.NUMERIC]), category="shipping", expected="FAIL"
            ),
            row(
                5,
                rep(0.2, context=0.1, types=[HallucinationType.NUMERIC, HallucinationType.ENTITY]),
                category="shipping",
                expected="PASS",
            ),  # judge flagged a good one (FP)
            row(6, rep(0.9, context=0.2, answer_rel=0.1)),
            row(7, rep(0.5, context=None)),
            row(8, skipped="Prompt is empty"),
            row(9, error=None, skipped=None),  # neither report nor error: ignored
        ]
    )


class TestAnalyze:
    def test_counts_and_distribution(self, batch):
        a = analyze(batch)
        assert (a.rows, a.audited, a.skipped) == (8, 6, 1)
        assert a.mean == pytest.approx(0.692, abs=1e-3)
        assert a.min == 0.2 and a.max == 1.0 and a.median == pytest.approx(0.75)
        assert sum(a.histogram) == 6 and a.histogram[9] == 3  # 0.9, 0.95 and 1.0 (bin 0.9-1.0)

    def test_rates_with_ci(self, batch):
        a = analyze(batch)
        assert a.pass_rate.count == 3 and a.pass_rate.total == 6
        assert a.pass_rate.ci_low < 0.5 < a.pass_rate.ci_high
        assert a.fail_rate.count == 1

    def test_type_pareto(self, batch):
        p = analyze(batch).type_pareto
        assert p[0] == {"type": "NUMERIC", "count": 2, "share": 0.667, "cumulative": 0.667}
        assert p[-1]["cumulative"] == 1.0

    def test_rag_quadrants(self, batch):
        a = analyze(batch)
        assert a.quadrant_by_row[2] == "healthy"
        assert a.quadrant_by_row[4] == "generation"
        assert a.quadrant_by_row[5] == "both"
        assert a.quadrant_by_row[6] == "retrieval"
        assert a.quadrant_by_row[7] == "unknown"
        assert sum(a.quadrants.values()) == 6
        assert a.off_topic_rows == [6]

    def test_worst_rows(self, batch):
        assert [w["row"] for w in analyze(batch).worst_rows] == [5, 7, 4, 6, 3]

    def test_categories_sorted_worst_first(self, batch):
        cats = analyze(batch).categories
        assert [c.category for c in cats] == ["shipping", "billing"]
        assert cats[0].top_type == "NUMERIC" and cats[1].pass_rate == 1.0

    def test_judge_agreement(self, batch):
        j = analyze(batch).judge
        assert (j.tp, j.fp, j.fn, j.tn) == (1, 1, 1, 1)
        assert j.accuracy == 0.5 and j.kappa == 0.0 and j.kappa_label == "slight"
        assert j.disagreements == [3, 5]

    def test_timing(self, batch):
        a = analyze(batch)
        assert a.seconds_total == pytest.approx(9.0) and a.seconds_mean == pytest.approx(
            1.12, abs=0.01
        )

    def test_no_ab_or_judge_when_absent(self):
        a = analyze(BatchResult(rows=[row(2, rep(0.9))]))
        assert a.ab is None and a.judge is None and a.stdev is None

    def test_empty_batch(self):
        a = analyze(BatchResult(rows=[row(2, skipped="x")]))
        assert a.audited == 0 and a.mean is None and a.pass_rate.rate == 0.0

    def test_to_dict_is_json_ready(self, batch):
        import json

        json.dumps(analyze(batch).to_dict())


class TestAB:
    def test_b_significantly_better(self):
        rows = [row(i, rep(0.4), b=rep(0.9)) for i in range(2, 12)]
        ab = analyze(BatchResult(rows=rows)).ab
        assert (ab.pairs, ab.wins_b, ab.wins_a, ab.ties) == (10, 10, 0, 0)
        assert ab.mean_delta == pytest.approx(0.5) and ab.p_value < 0.01
        assert ab.verdict.startswith("Answer B is better")

    def test_small_sample_not_significant(self):
        rows = [row(2, rep(0.4), b=rep(0.9)), row(3, rep(0.8), b=rep(0.7))]
        ab = analyze(BatchResult(rows=rows)).ab
        assert ab.verdict.startswith("No significant difference")
        assert ab.ci_low <= ab.mean_delta <= ab.ci_high


def test_status_matches_thresholds():
    assert rep(0.85).status is AuditStatus.PASS and rep(0.84).status is AuditStatus.WARNING


class TestInsights:
    def test_insights_cover_key_findings(self, batch):
        from hallucination_hunter.analytics import insights

        text = " ".join(insights(analyze(batch)))
        assert "3 of 6 answers passed" in text
        assert "NUMERIC" in text and 'Weakest category: "shipping"' in text
        assert "do not really address the question" in text
        assert "agrees with your labels on 50%" in text

    def test_generation_vs_retrieval_advice(self):
        from hallucination_hunter.analytics import insights

        rows = [row(i, rep(0.3, context=0.9)) for i in range(2, 6)] + [
            row(9, rep(0.9, context=0.1))
        ]
        text = " ".join(insights(analyze(BatchResult(rows=rows))))
        assert "4 of 5 problem rows are generation problems" in text and "Fix the prompt" in text

    def test_empty(self):
        from hallucination_hunter.analytics import insights

        assert "nothing to analyse" in insights(analyze(BatchResult(rows=[])))[0]


def test_zero_answer_relevance_counts_as_off_topic():
    # Regression: 0.0 is falsy and was once treated as "not measured".
    a = analyze(
        BatchResult(rows=[row(2, rep(0.9, answer_rel=0.0)), row(3, rep(0.9, answer_rel=None))])
    )
    assert a.off_topic_rows == [2]


def test_no_weakest_category_when_all_equal():
    from hallucination_hunter.analytics import insights

    rows = [row(2, rep(1.0), category="a"), row(3, rep(1.0), category="b")]
    assert not any("Weakest category" in t for t in insights(analyze(BatchResult(rows=rows))))
