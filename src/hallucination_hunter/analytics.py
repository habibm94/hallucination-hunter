"""Batch analytics: the numbers an evaluation engineer looks at after a run.

Pure functions over a :class:`~hallucination_hunter.batch.BatchResult`.
No I/O, no LLM calls, no third-party dependencies, so results are exact,
fast and reproducible (the bootstrap uses a fixed seed).

What is computed
----------------
* **Distribution** of faithfulness: mean, median, p10 (the worst-10 %
  boundary), min, max, standard deviation, and a 10-bin histogram.
* **Pass / warning / fail rates** with 95 % Wilson confidence intervals,
  which stay honest on small batches.
* **Claim-level rates** and the **hallucination type Pareto** (most
  frequent failure types first, with cumulative share).
* **RAG failure attribution**: each row is placed in a quadrant from its
  context relevance and faithfulness, telling a team whether to fix
  retrieval or generation.
* **Worst rows** to inspect first.
* **Per-category** breakdown when the batch has a Category column.
* **A/B comparison**: win / loss / tie, mean score difference with a
  bootstrap 95 % CI, and an exact two-sided sign test.
* **Judge agreement** against human labels (Expected column): confusion
  matrix, accuracy, precision, recall, F1 and Cohen's kappa, with
  hallucination (FAIL) as the positive class.
* **Timing**: total, mean and p95 seconds per row.
"""

from __future__ import annotations

import math
import random
import statistics
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from hallucination_hunter.batch import BatchResult, RowResult
from hallucination_hunter.models import PASS_THRESHOLD, WARNING_THRESHOLD, AuditStatus, Verdict

Z95 = 1.959964
CONTEXT_OK = 0.5  # context relevance at or above this = retrieval found what was needed
HIST_BINS = 10
BOOTSTRAP_SAMPLES = 2000
WORST_N = 5


# ------------------------------------------------------------------ #
# Small statistics helpers (exact, dependency-free)                    #
# ------------------------------------------------------------------ #


def wilson_interval(successes: int, n: int, z: float = Z95) -> tuple[float, float]:
    """95 % Wilson score interval for a proportion. (0, 0) when n == 0."""
    if n == 0:
        return 0.0, 0.0
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def percentile(values: list[float], q: float) -> float:
    """Linear-interpolated percentile, q in [0, 100]."""
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * q / 100
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def sign_test_p(wins: int, losses: int) -> float:
    """Exact two-sided sign test p-value (ties excluded)."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def bootstrap_mean_ci(
    values: list[float], samples: int = BOOTSTRAP_SAMPLES, seed: int = 7
) -> tuple[float, float]:
    """Percentile bootstrap 95 % CI for the mean (deterministic)."""
    if len(values) < 2:
        v = values[0] if values else 0.0
        return v, v
    rng = random.Random(seed)  # nosec B311 - statistics resampling, not security
    n = len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(samples))
    return means[int(0.025 * samples)], means[int(0.975 * samples) - 1]


def cohens_kappa(tp: int, fp: int, fn: int, tn: int) -> float | None:
    n = tp + fp + fn + tn
    if n == 0:
        return None
    po = (tp + tn) / n
    pe = ((tp + fp) * (tp + fn) + (fn + tn) * (fp + tn)) / (n * n)
    return None if pe == 1 else (po - pe) / (1 - pe)


def _r(x: float | None, nd: int = 3) -> float | None:
    return None if x is None else round(x, nd)


# ------------------------------------------------------------------ #
# Result containers                                                    #
# ------------------------------------------------------------------ #


@dataclass
class Rate:
    count: int
    total: int
    rate: float
    ci_low: float
    ci_high: float

    @classmethod
    def of(cls, count: int, total: int) -> Rate:
        lo, hi = wilson_interval(count, total)
        return cls(count, total, (count / total) if total else 0.0, lo, hi)


@dataclass
class ABStats:
    pairs: int
    wins_a: int
    wins_b: int
    ties: int
    mean_delta: float  # mean of (B - A)
    ci_low: float
    ci_high: float
    p_value: float
    verdict: str


@dataclass
class JudgeAgreement:
    labelled: int
    tp: int  # human FAIL, judge flagged
    fp: int  # human PASS, judge flagged
    fn: int  # human FAIL, judge passed
    tn: int  # human PASS, judge passed
    accuracy: float
    precision: float | None
    recall: float | None
    f1: float | None
    kappa: float | None
    kappa_label: str
    disagreements: list[int] = field(default_factory=list)  # row numbers


@dataclass
class CategoryStats:
    category: str
    rows: int
    mean_score: float
    pass_rate: float
    top_type: str


@dataclass
class BatchAnalytics:
    rows: int
    audited: int
    errors: int
    skipped: int
    mean: float | None
    median: float | None
    p10: float | None
    min: float | None
    max: float | None
    stdev: float | None
    histogram: list[int]
    pass_rate: Rate
    warning_rate: Rate
    fail_rate: Rate
    claims: dict[str, int]
    contradiction_rate: float
    not_found_rate: float
    type_pareto: list[dict[str, Any]]
    quadrants: dict[str, int]
    quadrant_by_row: dict[int, str]
    off_topic_rows: list[int]
    worst_rows: list[dict[str, Any]]
    categories: list[CategoryStats]
    ab: ABStats | None
    judge: JudgeAgreement | None
    seconds_total: float
    seconds_mean: float | None
    seconds_p95: float | None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["quadrant_by_row"] = {str(k): v for k, v in self.quadrant_by_row.items()}
        return d


QUADRANTS = {
    "healthy": "Healthy: source had what was needed and the answer stayed faithful",
    "generation": "Generation problem: source was fine, the answer drifted (fix prompt / model)",
    "retrieval": "Retrieval gap: source lacked what was needed (fix retrieval / documents)",
    "both": "Both: weak source and an unfaithful answer",
    "unknown": "Not measured: relevance could not be scored",
}


def _quadrant(rr: RowResult) -> str:
    rep = rr.report
    cr = rep.context_relevance_score
    if cr is None:
        return "unknown"
    retrieval_ok = cr >= CONTEXT_OK
    generation_ok = rep.faithfulness_score >= PASS_THRESHOLD
    if retrieval_ok and generation_ok:
        return "healthy"
    if retrieval_ok:
        return "generation"
    if generation_ok:
        return "retrieval"
    return "both"


def _kappa_label(k: float | None) -> str:
    if k is None:
        return "n/a"
    # Landis & Koch (1977) bands
    for limit, label in ((0.2, "slight"), (0.4, "fair"), (0.6, "moderate"), (0.8, "substantial")):
        if k < limit:
            return "poor" if k < 0 else label
    return "almost perfect"


def _ab(result: BatchResult) -> ABStats | None:
    pairs = [
        (r.report.faithfulness_score, r.report_b.faithfulness_score)
        for r in result.rows
        if r.report and r.report_b
    ]
    if not pairs:
        return None
    wins_a = sum(a > b for a, b in pairs)
    wins_b = sum(b > a for a, b in pairs)
    deltas = [b - a for a, b in pairs]
    lo, hi = bootstrap_mean_ci(deltas)
    p = sign_test_p(wins_a, wins_b)
    if p < 0.05 and wins_a != wins_b:
        verdict = f"Answer {'B' if wins_b > wins_a else 'A'} is better (sign test p = {p:.3f})"
    else:
        verdict = f"No significant difference (sign test p = {p:.3f}, {len(pairs)} pairs)"
    return ABStats(
        len(pairs),
        wins_a,
        wins_b,
        len(pairs) - wins_a - wins_b,
        statistics.fmean(deltas),
        lo,
        hi,
        p,
        verdict,
    )


def _judge(result: BatchResult) -> JudgeAgreement | None:
    labelled = [r for r in result.rows if r.expected and r.report]
    if not labelled:
        return None
    tp = fp = fn = tn = 0
    disagree = []
    for r in labelled:
        human_fail = r.expected == "FAIL"
        judge_flag = r.report.status is not AuditStatus.PASS
        if human_fail and judge_flag:
            tp += 1
        elif human_fail:
            fn += 1
            disagree.append(r.row)
        elif judge_flag:
            fp += 1
            disagree.append(r.row)
        else:
            tn += 1
    n = len(labelled)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else None
    kappa = cohens_kappa(tp, fp, fn, tn)
    return JudgeAgreement(
        n,
        tp,
        fp,
        fn,
        tn,
        (tp + tn) / n,
        _r(precision),
        _r(recall),
        _r(f1),
        _r(kappa),
        _kappa_label(kappa),
        disagree,
    )


def _categories(audited: list[RowResult]) -> list[CategoryStats]:
    groups: dict[str, list[RowResult]] = {}
    for r in audited:
        if r.category:
            groups.setdefault(r.category, []).append(r)
    out = []
    for name, rows in groups.items():
        scores = [r.report.faithfulness_score for r in rows]
        types = Counter(
            t.type.value for r in rows for c in r.report.claims for t in c.hallucination_tags
        )
        out.append(
            CategoryStats(
                name,
                len(rows),
                round(statistics.fmean(scores), 3),
                round(sum(r.report.status is AuditStatus.PASS for r in rows) / len(rows), 3),
                types.most_common(1)[0][0] if types else "-",
            )
        )
    return sorted(out, key=lambda c: c.mean_score)


def _distribution(scores: list[float]) -> dict[str, Any]:
    if not scores:
        return dict.fromkeys(("mean", "median", "p10", "min", "max", "stdev"))
    return {
        "mean": _r(statistics.fmean(scores)),
        "median": _r(statistics.median(scores)),
        "p10": _r(percentile(scores, 10)),
        "min": _r(min(scores)),
        "max": _r(max(scores)),
        "stdev": _r(statistics.stdev(scores)) if len(scores) > 1 else None,
    }


def _histogram(scores: list[float]) -> list[int]:
    hist = [0] * HIST_BINS
    for s in scores:
        hist[min(int(s * HIST_BINS), HIST_BINS - 1)] += 1
    return hist


def _claim_counts(claims: list[Any]) -> dict[str, int]:
    verdicts = Counter(c.verdict for c in claims)
    return {
        "total": len(claims),
        "supported": verdicts[Verdict.ENTAIL],
        "contradicted": verdicts[Verdict.CONTRADICT],
        "not_found": verdicts[Verdict.NEUTRAL],
        "unverified": sum(not c.verified for c in claims),
    }


def _pareto(claims: list[Any]) -> list[dict[str, Any]]:
    types = Counter(t.type.value for c in claims for t in c.hallucination_tags)
    total = sum(types.values())
    out, cum = [], 0
    for name, count in types.most_common():
        cum += count
        out.append(
            {
                "type": name,
                "count": count,
                "share": round(count / total, 3),
                "cumulative": round(cum / total, 3),
            }
        )
    return out


def _share(part: int, whole: int) -> float:
    return round(part / whole, 3) if whole else 0.0


def _count_quadrants(by_row: dict[int, str]) -> dict[str, int]:
    out = dict.fromkeys(QUADRANTS, 0)
    for q in by_row.values():
        out[q] += 1
    return out


def _worst(audited: list[RowResult]) -> list[dict[str, Any]]:
    worst = sorted(audited, key=lambda r: r.report.faithfulness_score)[:WORST_N]
    return [
        {
            "row": r.row,
            "score": round(r.report.faithfulness_score, 3),
            "status": r.report.status.value,
            "question": r.question[:120],
        }
        for r in worst
    ]


def _off_topic(audited: list[RowResult]) -> list[int]:
    # Explicit None check: a relevance of exactly 0.0 is the most off-topic case.
    return [
        r.row
        for r in audited
        if r.report.answer_relevance_score is not None and r.report.answer_relevance_score < 0.5
    ]


def _timing(rows: list[RowResult]) -> dict[str, float | None]:
    times = [r.duration_s for r in rows if r.duration_s > 0]
    if not times:
        return {"seconds_total": 0.0, "seconds_mean": None, "seconds_p95": None}
    return {
        "seconds_total": round(sum(times), 2),
        "seconds_mean": _r(statistics.fmean(times), 2),
        "seconds_p95": _r(percentile(times, 95), 2),
    }


def analyze(result: BatchResult) -> BatchAnalytics:
    """Compute every batch metric. Uses answer A of each row."""
    audited = [r for r in result.rows if r.report]
    scores = [r.report.faithfulness_score for r in audited]
    n = len(audited)
    statuses = Counter(r.report.status for r in audited)
    claims = [c for r in audited for c in r.report.claims]
    counts = _claim_counts(claims)
    quadrant_by_row = {r.row: _quadrant(r) for r in audited}

    return BatchAnalytics(
        rows=len(result.rows),
        audited=n,
        errors=sum(1 for r in result.rows if r.error and not r.report),
        skipped=sum(1 for r in result.rows if r.skipped),
        **_distribution(scores),
        histogram=_histogram(scores),
        pass_rate=Rate.of(statuses[AuditStatus.PASS], n),
        warning_rate=Rate.of(statuses[AuditStatus.WARNING], n),
        fail_rate=Rate.of(statuses[AuditStatus.FAIL], n),
        claims=counts,
        contradiction_rate=_share(counts["contradicted"], len(claims)),
        not_found_rate=_share(counts["not_found"], len(claims)),
        type_pareto=_pareto(claims),
        quadrants=_count_quadrants(quadrant_by_row),
        quadrant_by_row=quadrant_by_row,
        off_topic_rows=_off_topic(audited),
        worst_rows=_worst(audited),
        categories=_categories(audited),
        ab=_ab(result),
        judge=_judge(result),
        **_timing(result.rows),
    )


def insights(a: BatchAnalytics) -> list[str]:
    """Plain-language conclusions, most important first. No jargon."""
    if not a.audited:
        return ["No rows were audited, so there is nothing to analyse yet."]
    out = []
    pr = a.pass_rate
    out.append(
        f"{pr.count} of {pr.total} answers passed ({pr.rate:.0%}). With this many rows the true pass "
        f"rate is likely between {pr.ci_low:.0%} and {pr.ci_high:.0%}."
    )
    if a.p10 is not None and a.p10 < WARNING_THRESHOLD and a.audited >= 5:
        out.append(f"The worst 10% of answers score {a.p10:.2f} or lower: review those first.")
    fixable = {q: a.quadrants[q] for q in ("generation", "retrieval", "both")}
    if sum(fixable.values()):
        top = max(fixable, key=fixable.get)
        n, total = fixable[top], sum(fixable.values())
        advice = {
            "generation": "the documents had the answer but the model drifted. Fix the prompt or the model.",
            "retrieval": "the documents did not contain what was asked. Fix retrieval or add documents.",
            "both": "both the retrieved documents and the answers were weak.",
        }[top]
        out.append(f"{n} of {total} problem rows are {top} problems: {advice}")
    if a.type_pareto:
        t = a.type_pareto[0]
        out.append(
            f"The most common hallucination type is {t['type']} ({t['share']:.0%} of all tagged failures)."
        )
    if len(a.categories) >= 2 and a.categories[0].mean_score < a.categories[-1].mean_score:
        w = a.categories[0]
        out.append(
            f'Weakest category: "{w.category}" (mean score {w.mean_score:.2f}, pass rate {w.pass_rate:.0%}).'
        )
    if a.off_topic_rows:
        out.append(
            f"{len(a.off_topic_rows)} answer(s) do not really address the question (low answer relevance)."
        )
    if a.claims["unverified"]:
        out.append(
            f"{a.claims['unverified']} claim(s) could not be checked by the judge; re-run those rows."
        )
    if a.ab:
        out.append(a.ab.verdict + ".")
    if a.judge:
        j = a.judge
        out.append(
            f"The AI judge agrees with your labels on {j.accuracy:.0%} of {j.labelled} rows "
            f"(Cohen's kappa {j.kappa if j.kappa is not None else '-'}, {j.kappa_label} agreement)."
        )
    return out
