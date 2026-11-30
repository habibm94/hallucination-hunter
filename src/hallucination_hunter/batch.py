"""One batch runner shared by the web UI, the MCP server and the CLI.

Semantics
---------
* Rows that failed validation are reported as skipped, never sent to the LLM.
* An error on one row is recorded on that row; the batch continues.
* An authentication error stops the batch: every remaining row would fail
  the same way, so they are marked skipped instead of burning time.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from hallucination_hunter.errors import ErrorCategory, ErrorDetail, to_error_detail
from hallucination_hunter.ingest import BatchRow
from hallucination_hunter.models import AuditReport, AuditStatus

ProgressFn = Callable[[int, int, str], None]  # (done, total, label)

STOPPED_MESSAGE = "Not run: the batch stopped because the API key was rejected."


@dataclass
class RowResult:
    row: int
    question: str
    answer: str
    source: str
    answer_b: str = ""
    report: AuditReport | None = None
    report_b: AuditReport | None = None
    error: ErrorDetail | None = None
    error_b: ErrorDetail | None = None
    skipped: str | None = None
    category: str = ""
    expected: str = ""
    duration_s: float = 0.0  # wall time spent auditing this row (A and B)

    @property
    def has_b(self) -> bool:
        return bool(self.answer_b)


@dataclass
class BatchResult:
    rows: list[RowResult] = field(default_factory=list)
    stopped_early: bool = False

    @property
    def scores(self) -> list[float]:
        return [r.report.faithfulness_score for r in self.rows if r.report]

    def summary(self) -> dict[str, object]:
        statuses = [r.report.status for r in self.rows if r.report]
        scores = self.scores
        return {
            "rows": len(self.rows),
            "audited": len(scores),
            "avg_score": round(sum(scores) / len(scores), 3) if scores else None,
            "pass": statuses.count(AuditStatus.PASS),
            "warning": statuses.count(AuditStatus.WARNING),
            "fail": statuses.count(AuditStatus.FAIL),
            "errors": sum(1 for r in self.rows if r.error and not r.report),
            "skipped": sum(1 for r in self.rows if r.skipped),
            "stopped_early": self.stopped_early,
        }


def run_batch(
    hunter: object,
    rows: Iterable[BatchRow],
    on_progress: ProgressFn | None = None,
) -> BatchResult:
    """Audit every row (and its optional answer B) with ``hunter.audit``."""
    rows = list(rows)
    total = sum(1 + bool(r.answer_b) for r in rows if r.ok)
    done = 0
    result = BatchResult()

    for row in rows:
        rr = RowResult(
            row.row,
            row.question,
            row.answer,
            row.source,
            row.answer_b,
            category=row.category,
            expected=row.expected,
        )
        result.rows.append(rr)
        if not row.ok:
            rr.skipped = "; ".join(row.problems)
            continue
        if result.stopped_early:
            rr.skipped = STOPPED_MESSAGE
            continue
        for side in ("A", "B"):
            answer = row.answer if side == "A" else row.answer_b
            if not answer:
                continue
            if on_progress:
                on_progress(done, total, f"Row {row.row}" + (" · B" if side == "B" else ""))
            started = time.perf_counter()
            try:
                report = hunter.audit(source=row.source, question=row.question, answer=answer)
            except Exception as exc:  # recorded per row, never raised
                detail = to_error_detail(exc)
                if side == "A":
                    rr.error = detail
                else:
                    rr.error_b = detail
                if detail.category is ErrorCategory.AUTH:
                    result.stopped_early = True
                    break
            else:
                if side == "A":
                    rr.report = report
                else:
                    rr.report_b = report
            finally:
                rr.duration_s += time.perf_counter() - started
                done += 1
    if on_progress:
        on_progress(total, total, "Done")
    return result
