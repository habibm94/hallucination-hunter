"""Report exports: JSON (machines), Excel (analysts), HTML (people; prints to PDF).

Every exporter accepts one of three audit results:

* a single :class:`AuditReport`
* an A/B pair ``(AuditReport, AuditReport)``
* a :class:`BatchResult` (analytics are computed and included)

and returns ``bytes`` ready to download or write to disk.

Safety
------
* HTML: every value is escaped; the page is self-contained (inline CSS and
  SVG charts, no scripts), so it is safe to open and to share.
* Excel: text is always stored as text, never as a formula, so a cell like
  ``=HYPERLINK(...)`` in an answer cannot execute when the file is opened.
* PDF: the HTML report is laid out for A4 printing; "Print -> Save as PDF"
  in any browser renders Bengali correctly, which PDF libraries do not.
"""

from __future__ import annotations

import html
import io
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from hallucination_hunter.analytics import QUADRANTS, BatchAnalytics, analyze, insights
from hallucination_hunter.batch import BatchResult, RowResult
from hallucination_hunter.models import PASS_THRESHOLD, WARNING_THRESHOLD, AuditReport

Result = AuditReport | tuple[AuditReport, AuditReport] | BatchResult


@dataclass(frozen=True)
class ExportMeta:
    provider: str = ""
    model: str = ""
    title: str = "Hallucination Hunter report"

    def describe(self) -> str:
        return " / ".join(p for p in (self.provider, self.model) if p)


def _version() -> str:
    try:
        return version("hallucination-hunter")
    except PackageNotFoundError:
        return "dev"


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _kind(result: Result) -> str:
    if isinstance(result, BatchResult):
        return "batch"
    if isinstance(result, tuple):
        return "ab"
    return "single"


def _report_dict(rep: AuditReport) -> dict[str, Any]:
    return {"question": rep.question, "answer": rep.answer, "source": rep.source, **rep.to_dict()}


def _row_dict(r: RowResult, quadrant: str | None) -> dict[str, Any]:
    d: dict[str, Any] = {"row": r.row, "question": r.question}
    if r.category:
        d["category"] = r.category
    if r.expected:
        d["expected"] = r.expected
    if quadrant:
        d["rag_quadrant"] = quadrant
    d["seconds"] = round(r.duration_s, 2)
    if r.skipped:
        d["skipped"] = r.skipped
    if r.report:
        d["A"] = _report_dict(r.report)
    elif r.error:
        d["A_error"] = r.error.to_dict()
    if r.report_b:
        d["B"] = _report_dict(r.report_b)
    elif r.error_b:
        d["B_error"] = r.error_b.to_dict()
    return d


# ================================================================== #
# JSON                                                                #
# ================================================================== #


def to_json(result: Result, meta: ExportMeta | None = None) -> bytes:
    meta = meta or ExportMeta()
    out: dict[str, Any] = {
        "tool": "hallucination-hunter",
        "version": _version(),
        "generated_at": _now(),
        "type": _kind(result),
        "provider": meta.provider or None,
        "model": meta.model or None,
    }
    if isinstance(result, BatchResult):
        a = analyze(result)
        out["analytics"] = a.to_dict()
        out["rows"] = [_row_dict(r, a.quadrant_by_row.get(r.row)) for r in result.rows]
    elif isinstance(result, tuple):
        out["A"], out["B"] = _report_dict(result[0]), _report_dict(result[1])
    else:
        out["report"] = _report_dict(result)
    return json.dumps(out, indent=2, ensure_ascii=False).encode("utf-8")


# ================================================================== #
# Excel                                                               #
# ================================================================== #

_HEAD_FILL = "1E293B"
_STATUS_FILL = {"PASS": "D1FAE5", "WARNING": "FEF3C7", "FAIL": "FEE2E2"}  # nosec B105 - colours


def _sheet(
    wb: Any,
    title: str,
    header: list[str],
    rows: list[list[Any]],
    widths: dict[int, int] | None = None,
) -> Any:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    ws = wb.create_sheet(title)
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=_HEAD_FILL)
        cell.alignment = Alignment(vertical="center")
    status_col = header.index("Status") + 1 if "Status" in header else None
    for values in rows:
        ws.append([None] * len(values))
        r = ws.max_row
        for c, v in enumerate(values, 1):
            cell = ws.cell(row=r, column=c)
            cell.value = v
            if isinstance(v, str):
                cell.data_type = "s"  # never a formula, even if it starts with "="
                cell.alignment = Alignment(wrap_text=len(v) > 60, vertical="top")
        if status_col:
            fill = _STATUS_FILL.get(str(ws.cell(row=r, column=status_col).value))
            if fill:
                ws.cell(row=r, column=status_col).fill = PatternFill("solid", fgColor=fill)
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(header, 1):
        ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(
            i, max(10, min(len(h) + 4, 18))
        )
    return ws


def _claim_rows(rep: AuditReport, prefix: list[Any]) -> list[list[Any]]:
    return [
        prefix
        + [
            c.claim,
            c.verdict.value,
            c.score,
            ", ".join(t.type.value for t in c.hallucination_tags),
            "; ".join(t.explanation for t in c.hallucination_tags if t.explanation),
            c.source_evidence,
            "yes" if c.verified else "NO",
        ]
        for c in rep.claims
    ]


_CLAIM_HEAD = [
    "Claim",
    "Verdict",
    "Score",
    "Types",
    "Explanation",
    "Evidence from source",
    "Checked",
]


def _report_summary(rep: AuditReport, label: str = "") -> list[list[Any]]:
    p = f"{label} " if label else ""
    return [
        [f"{p}Status", rep.status.value],
        [f"{p}Faithfulness", round(rep.faithfulness_score, 3)],
        [f"{p}Answer relevance", rep.answer_relevance_score],
        [f"{p}Context relevance", rep.context_relevance_score],
        [f"{p}Claims", rep.total_claims],
        [f"{p}Supported", rep.supported_claims],
        [f"{p}Contradicted", rep.contradicted_claims],
        [f"{p}Not found", rep.ungrounded_claims],
        [f"{p}Unchecked", rep.unverified_claims],
    ]


def _batch_summary(a: BatchAnalytics) -> list[list[Any]]:
    def rate(name: str, r: Any) -> list[Any]:
        return [
            name,
            f"{r.rate:.1%}",
            f"95% CI {r.ci_low:.1%} - {r.ci_high:.1%}",
            f"{r.count}/{r.total}",
        ]

    out: list[list[Any]] = [
        ["Rows", a.rows],
        ["Audited", a.audited],
        ["Errors", a.errors],
        ["Skipped", a.skipped],
        ["Mean faithfulness", a.mean],
        ["Median", a.median],
        ["P10 (worst 10% boundary)", a.p10],
        ["Min", a.min],
        ["Max", a.max],
        ["Std dev", a.stdev],
        rate("Pass rate", a.pass_rate),
        rate("Warning rate", a.warning_rate),
        rate("Fail rate", a.fail_rate),
        ["Claims checked", a.claims["total"]],
        ["Contradicted claims", f"{a.contradiction_rate:.1%}"],
        ["Not-found claims", f"{a.not_found_rate:.1%}"],
        ["Unchecked claims", a.claims["unverified"]],
        [],
        ["RAG failure attribution", "Rows"],
    ]
    out += [[QUADRANTS[q], n] for q, n in a.quadrants.items()]
    if a.ab:
        ab = a.ab
        out += [
            [],
            ["A/B comparison", ab.verdict],
            ["Pairs", ab.pairs],
            ["A wins / B wins / ties", f"{ab.wins_a} / {ab.wins_b} / {ab.ties}"],
            ["Mean difference (B - A)", round(ab.mean_delta, 3)],
            ["95% CI of difference", f"{ab.ci_low:+.3f} to {ab.ci_high:+.3f}"],
            ["Sign test p-value", round(ab.p_value, 4)],
        ]
    if a.judge:
        j = a.judge
        out += [
            [],
            ["Judge vs human labels", f"{j.labelled} labelled rows"],
            ["Accuracy", f"{j.accuracy:.1%}"],
            ["Precision (flags that were real)", j.precision],
            ["Recall (real failures caught)", j.recall],
            ["F1", j.f1],
            ["Cohen's kappa", f"{j.kappa} ({j.kappa_label})"],
            ["Confusion TP / FP / FN / TN", f"{j.tp} / {j.fp} / {j.fn} / {j.tn}"],
            ["Disagreement rows", ", ".join(map(str, j.disagreements)) or "-"],
        ]
    out += [
        [],
        ["Total audit time (s)", a.seconds_total],
        ["Mean per row (s)", a.seconds_mean],
        ["P95 per row (s)", a.seconds_p95],
    ]
    return out


def _excel_batch(wb: Any, result: BatchResult, header_info: list[list[Any]]) -> None:
    a = analyze(result)
    _sheet(
        wb,
        "Summary",
        ["Metric", "Value", "Detail", "Count"],
        header_info + _batch_summary(a),
        {1: 44, 2: 26, 3: 26, 4: 10},
    )
    rows = []
    claims: list[list[Any]] = []
    for r in result.rows:
        rep, b = r.report, r.report_b
        rows.append(
            [
                r.row,
                r.category,
                r.expected,
                r.question,
                round(rep.faithfulness_score, 3) if rep else None,
                rep.status.value if rep else ("SKIPPED" if r.skipped else "ERROR"),
                rep.total_claims if rep else None,
                rep.contradicted_claims if rep else None,
                rep.ungrounded_claims if rep else None,
                rep.answer_relevance_score if rep else None,
                rep.context_relevance_score if rep else None,
                a.quadrant_by_row.get(r.row, ""),
                round(b.faithfulness_score, 3) if b else None,
                (r.error.code if r.error else "") or (r.skipped or ""),
                round(r.duration_s, 2),
            ]
        )
        if rep:
            claims += _claim_rows(rep, [r.row, "A"])
        if b:
            claims += _claim_rows(b, [r.row, "B"])
    _sheet(
        wb,
        "Rows",
        [
            "Row",
            "Category",
            "Expected",
            "Question",
            "Score",
            "Status",
            "Claims",
            "Contradicted",
            "Not found",
            "Answer rel.",
            "Context rel.",
            "RAG quadrant",
            "Score B",
            "Note",
            "Seconds",
        ],
        rows,
        {4: 50, 14: 30},
    )
    _sheet(wb, "Claims", ["Row", "Answer"] + _CLAIM_HEAD, claims, {3: 50, 7: 40, 8: 50})
    _sheet(
        wb,
        "Hallucination types",
        ["Type", "Count", "Share", "Cumulative"],
        [[p["type"], p["count"], p["share"], p["cumulative"]] for p in a.type_pareto],
    )
    if a.categories:
        _sheet(
            wb,
            "Categories",
            ["Category", "Rows", "Mean score", "Pass rate", "Top failure type"],
            [[c.category, c.rows, c.mean_score, c.pass_rate, c.top_type] for c in a.categories],
            {1: 24, 5: 20},
        )


def _excel_pair(
    wb: Any, result: tuple[AuditReport, AuditReport], header_info: list[list[Any]]
) -> None:
    ra, rb = result
    _sheet(
        wb,
        "Summary",
        ["Metric", "Value"],
        header_info
        + [["Question", ra.question]]
        + _report_summary(ra, "A")
        + [[]]
        + _report_summary(rb, "B"),
        {1: 28, 2: 60},
    )
    _sheet(
        wb,
        "Claims",
        ["Answer"] + _CLAIM_HEAD,
        _claim_rows(ra, ["A"]) + _claim_rows(rb, ["B"]),
        {2: 50, 6: 40, 7: 50},
    )


def _excel_single(wb: Any, result: AuditReport, header_info: list[list[Any]]) -> None:
    _sheet(
        wb,
        "Summary",
        ["Metric", "Value"],
        header_info
        + [["Question", result.question], ["Answer", result.answer]]
        + _report_summary(result),
        {1: 24, 2: 70},
    )
    _sheet(wb, "Claims", _CLAIM_HEAD, _claim_rows(result, []), {1: 50, 5: 40, 6: 50})


def to_excel(result: Result, meta: ExportMeta | None = None) -> bytes:
    from openpyxl import Workbook

    meta = meta or ExportMeta()
    wb = Workbook()
    wb.remove(wb.active)
    header_info = [
        ["Report", meta.title],
        ["Generated", _now()],
        ["Model", meta.describe() or "-"],
        ["Tool version", _version()],
        [],
    ]

    if isinstance(result, BatchResult):
        _excel_batch(wb, result, header_info)
    elif isinstance(result, tuple):
        _excel_pair(wb, result, header_info)
    else:
        _excel_single(wb, result, header_info)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ================================================================== #
# HTML (print to PDF)                                                 #
# ================================================================== #


def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{x:.0%}"


def _num(x: float | None, nd: int = 2) -> str:
    return "-" if x is None else f"{x:.{nd}f}"


def _status_cls(status: str) -> str:
    return {"PASS": "pass", "WARNING": "warn", "FAIL": "fail"}.get(status, "muted")  # nosec B105 - CSS classes


def _bar_chart(
    labels: list[str],
    values: list[float],
    color: str = "#0891b2",
    width: int = 560,
    value_fmt: str = "{:.0f}",
) -> str:
    """Horizontal bar chart as inline SVG."""
    if not values:
        return "<p class='muted'>No data.</p>"
    row_h, label_w = 24, min(190, width // 3)
    h = row_h * len(values) + 8
    vmax = max(values) or 1
    out = [f"<svg viewBox='0 0 {width} {h}' width='100%' role='img' class='chart'>"]
    for i, (lab, v) in enumerate(zip(labels, values, strict=True)):
        y = 4 + i * row_h
        w = (width - label_w - 60) * v / vmax
        out.append(
            f"<text x='{label_w - 8}' y='{y + 15}' text-anchor='end' class='cl'>{_e(lab)}</text>"
            f"<rect x='{label_w}' y='{y + 3}' width='{max(w, 1):.1f}' height='{row_h - 8}' rx='3' fill='{color}'/>"
            f"<text x='{label_w + w + 6:.1f}' y='{y + 15}' class='cv'>{_e(value_fmt.format(v))}</text>"
        )
    out.append("</svg>")
    return "".join(out)


def _histogram(counts: list[int], width: int = 560, height: int = 150) -> str:
    n = len(counts)
    vmax = max(counts) or 1
    bw = (width - 40) / n
    out = [f"<svg viewBox='0 0 {width} {height + 24}' width='100%' role='img' class='chart'>"]
    for x_thr, cls in ((WARNING_THRESHOLD, "#f59e0b"), (PASS_THRESHOLD, "#10b981")):
        x = 20 + (width - 40) * x_thr
        out.append(
            f"<line x1='{x:.1f}' y1='0' x2='{x:.1f}' y2='{height}' stroke='{cls}' stroke-dasharray='4 3'/>"
        )
    for i, c in enumerate(counts):
        h = (height - 16) * c / vmax
        x = 20 + i * bw
        lo = i / n
        color = (
            "#10b981"
            if lo >= PASS_THRESHOLD - 1e-9
            else "#f59e0b"
            if lo >= WARNING_THRESHOLD - 1e-9
            else "#ef4444"
        )
        out.append(
            f"<rect x='{x + 2:.1f}' y='{height - h:.1f}' width='{bw - 4:.1f}' height='{h:.1f}' rx='2' fill='{color}'/>"
        )
        if c:
            out.append(
                f"<text x='{x + bw / 2:.1f}' y='{height - h - 4:.1f}' text-anchor='middle' class='cv'>{c}</text>"
            )
    for i in range(0, n + 1, 2):
        out.append(
            f"<text x='{20 + i * bw:.1f}' y='{height + 16}' text-anchor='middle' class='cl'>{i / n:.1f}</text>"
        )
    out.append("</svg>")
    return "".join(out)


_CSS = """
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&family=Noto+Sans+Bengali:wght@400;600&display=swap');
:root { --ink:#0f172a; --mute:#64748b; --line:#e2e8f0; --pass:#059669; --warn:#d97706; --fail:#dc2626; --acc:#0891b2; }
* { box-sizing: border-box; }
body { font-family: Inter, 'Noto Sans Bengali', system-ui, -apple-system, 'Segoe UI', sans-serif;
       color: var(--ink); margin: 0; background: #f8fafc; line-height: 1.5; }
main { max-width: 900px; margin: 0 auto; padding: 32px 24px 48px; background: #fff; }
h1 { font-size: 24px; margin: 0 0 4px; } h2 { font-size: 17px; margin: 28px 0 10px; padding-bottom: 6px;
     border-bottom: 2px solid var(--line); } h3 { font-size: 14px; margin: 16px 0 6px; }
.meta { color: var(--mute); font-size: 12px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; margin: 14px 0; }
.tile { border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; }
.tile b { display: block; font-size: 22px; } .tile span { display: block; font-size: 11px; color: var(--mute);
     text-transform: uppercase; letter-spacing: .04em; } .tile small { display: block; color: var(--mute); font-size: 11px; }
.pass { color: var(--pass); } .warn { color: var(--warn); } .fail { color: var(--fail); } .muted { color: var(--mute); }
.badge { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
         border: 1px solid currentColor; }
table { width: 100%; border-collapse: collapse; font-size: 12.5px; margin: 6px 0 12px; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { background: #f1f5f9; font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: #334155; }
td.num, th.num { text-align: right; white-space: nowrap; }
blockquote { margin: 4px 0 0; padding: 4px 10px; border-left: 3px solid var(--acc); background: #f0f9ff;
             color: #334155; font-size: 12px; }
.chart { max-width: 560px; } .chart .cl { font-size: 11px; fill: #475569; } .chart .cv { font-size: 11px; fill: #0f172a; }
.note { font-size: 12px; color: var(--mute); }
.findings { padding-left: 18px; font-size: 13.5px; } .findings li { margin: 4px 0; }
.qa { border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; margin: 8px 0; font-size: 13px; }
.cols { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.row-block { break-inside: avoid; border-top: 1px solid var(--line); padding-top: 8px; margin-top: 12px; }
footer { margin-top: 32px; font-size: 11px; color: var(--mute); }
@media (max-width: 640px) { .cols { grid-template-columns: 1fr; } main { padding: 20px 14px; } }
@media print {
  @page { size: A4; margin: 14mm 12mm; }
  body { background: #fff; } main { padding: 0; max-width: none; }
  h2 { break-after: avoid; } table, .tile, .qa, svg { break-inside: avoid; }
  .noprint { display: none; }
}
"""


def _page(title: str, meta: ExportMeta, body: str) -> bytes:
    model = f" · {_e(meta.describe())}" if meta.describe() else ""
    doc = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{_e(title)}</title><style>{_CSS}</style></head><body><main>"
        f"<h1>{_e(title)}</h1><div class='meta'>Generated {_e(_now())}{model} · Hallucination Hunter {_e(_version())}</div>"
        "<p class='note noprint'>To save as PDF: press Ctrl+P (Cmd+P on Mac) and choose <b>Save as PDF</b>.</p>"
        f"{body}"
        "<footer>Verdicts are produced by an AI judge with evidence quotes from the source; review important cases. "
        f"PASS ≥ {PASS_THRESHOLD:.2f}, WARNING ≥ {WARNING_THRESHOLD:.2f}, otherwise FAIL.</footer>"
        "</main></body></html>"
    )
    return doc.encode("utf-8")


def _tile(label: str, value: str, cls: str = "", sub: str = "") -> str:
    small = f"<small>{_e(sub)}</small>" if sub else ""
    return (
        f"<div class='tile'><b class='{cls}'>{_e(value)}</b><span>{_e(label)}</span>{small}</div>"
    )


def _report_html(rep: AuditReport, show_qa: bool = True) -> str:
    st = rep.status.value
    parts = []
    if show_qa:
        parts.append(
            f"<div class='qa'><b>Question</b><br>{_e(rep.question)}</div>"
            f"<div class='qa'><b>Answer</b><br>{_e(rep.answer)}</div>"
        )
    parts.append(
        "<div class='tiles'>"
        + _tile("Faithfulness", _num(rep.faithfulness_score), _status_cls(st), st)
        + _tile("Answer relevance", _num(rep.answer_relevance_score))
        + _tile("Context relevance", _num(rep.context_relevance_score))
        + _tile(
            "Claims",
            str(rep.total_claims),
            sub=f"{rep.supported_claims} ok · {rep.contradicted_claims} wrong · {rep.ungrounded_claims} not found",
        )
        + "</div>"
    )
    if rep.unverified_claims:
        parts.append(
            f"<p class='warn'>{rep.unverified_claims} claim(s) could not be checked (unreadable judge reply).</p>"
        )
    rows = []
    order = {"CONTRADICT": 0, "NEUTRAL": 1, "ENTAIL": 2}
    for c in sorted(rep.claims, key=lambda c: order.get(c.verdict.value, 1)):
        label = {
            "ENTAIL": ("SUPPORTED", "pass"),
            "CONTRADICT": ("CONTRADICTED", "fail"),
            "NEUTRAL": ("NOT FOUND", "warn"),
        }[c.verdict.value]
        types = ", ".join(t.type.value for t in c.hallucination_tags)
        why = "; ".join(t.explanation for t in c.hallucination_tags if t.explanation)
        ev = f"<blockquote>{_e(c.source_evidence)}</blockquote>" if c.source_evidence else ""
        unchecked = " <span class='badge warn'>unchecked</span>" if not c.verified else ""
        rows.append(
            f"<tr><td><span class='badge {label[1]}'>{label[0]}</span>{unchecked}</td>"
            f"<td>{_e(c.claim)}{ev}{f'<div class=note>{_e(why)}</div>' if why else ''}</td>"
            f"<td>{_e(types) or '-'}</td><td class='num'>{c.score:.2f}</td></tr>"
        )
    parts.append(
        "<table><tr><th>Verdict</th><th>Claim and evidence</th><th>Type</th><th class='num'>Score</th></tr>"
        + "".join(rows)
        + "</table>"
    )
    return "".join(parts)


def _html_summary(result: BatchResult, a: BatchAnalytics) -> str:
    out: list[str] = []
    out.append(
        "<h2>Summary</h2><div class='tiles'>"
        + _tile("Audited", f"{a.audited}/{a.rows}", sub=f"{a.errors} errors · {a.skipped} skipped")
        + _tile(
            "Mean score",
            _num(a.mean),
            _status_cls(
                "PASS"
                if (a.mean or 0) >= PASS_THRESHOLD
                else "WARNING"
                if (a.mean or 0) >= WARNING_THRESHOLD
                else "FAIL"
            ),
            f"median {_num(a.median)} · p10 {_num(a.p10)}",
        )
        + _tile(
            "Pass rate",
            _pct(a.pass_rate.rate),
            "pass",
            f"95% CI {_pct(a.pass_rate.ci_low)}-{_pct(a.pass_rate.ci_high)}",
        )
        + _tile(
            "Fail rate",
            _pct(a.fail_rate.rate),
            "fail",
            f"95% CI {_pct(a.fail_rate.ci_low)}-{_pct(a.fail_rate.ci_high)}",
        )
        + _tile(
            "Wrong claims",
            _pct(a.contradiction_rate),
            sub=f"{a.claims['contradicted']} of {a.claims['total']}",
        )
        + "</div>"
    )
    out.append(
        "<h2>Key findings</h2><ul class='findings'>"
        + "".join(f"<li>{_e(t)}</li>" for t in insights(a))
        + "</ul>"
    )
    out.append(
        "<h2>Score distribution</h2>"
        + _histogram(a.histogram)
        + "<p class='note'>Dashed lines: WARNING and PASS thresholds. The left tail is where to look first.</p>"
    )

    return "".join(out)


def _html_failures(result: BatchResult, a: BatchAnalytics) -> str:
    out: list[str] = []
    out.append(
        "<h2>Where the failures come from</h2><div class='cols'><div><h3>Hallucination types</h3>"
        + _bar_chart(
            [p["type"] for p in a.type_pareto],
            [p["count"] for p in a.type_pareto],
            "#dc2626",
            width=380,
        )
        + "</div><div><h3>RAG failure attribution</h3>"
        + _bar_chart(
            [q.capitalize() for q in a.quadrants], list(a.quadrants.values()), "#0891b2", width=380
        )
        + "</div></div><table><tr><th>Quadrant</th><th>Meaning</th><th class='num'>Rows</th></tr>"
        + "".join(
            f"<tr><td>{_e(q.capitalize())}</td><td>{_e(QUADRANTS[q])}</td><td class='num'>{n}</td></tr>"
            for q, n in a.quadrants.items()
            if n
        )
        + "</table>"
    )

    return "".join(out)


def _html_ab(result: BatchResult, a: BatchAnalytics) -> str:
    out: list[str] = []
    if a.ab:
        ab = a.ab
        out.append(
            "<h2>A/B comparison</h2><div class='tiles'>"
            + _tile("Pairs", str(ab.pairs))
            + _tile("A wins", str(ab.wins_a))
            + _tile("B wins", str(ab.wins_b))
            + _tile("Ties", str(ab.ties))
            + _tile(
                "Mean B - A",
                f"{ab.mean_delta:+.3f}",
                sub=f"95% CI {ab.ci_low:+.3f} to {ab.ci_high:+.3f}",
            )
            + f"</div><p><b>{_e(ab.verdict)}</b></p>"
        )
    return "".join(out)


def _html_judge(result: BatchResult, a: BatchAnalytics) -> str:
    out: list[str] = []
    if a.judge:
        j = a.judge
        out.append(
            "<h2>Judge vs human labels</h2><div class='tiles'>"
            + _tile("Accuracy", _pct(j.accuracy), sub=f"{j.labelled} labelled rows")
            + _tile("Precision", _num(j.precision), sub="flags that were real")
            + _tile("Recall", _num(j.recall), sub="real failures caught")
            + _tile("F1", _num(j.f1))
            + _tile("Cohen's kappa", _num(j.kappa), sub=j.kappa_label)
            + "</div>"
            + "<table><tr><th></th><th class='num'>Judge flagged</th><th class='num'>Judge passed</th></tr>"
            + f"<tr><th>Human: FAIL</th><td class='num'>{j.tp}</td><td class='num'>{j.fn}</td></tr>"
            + f"<tr><th>Human: PASS</th><td class='num'>{j.fp}</td><td class='num'>{j.tn}</td></tr></table>"
            + (
                f"<p class='note'>Disagreements on rows: {_e(', '.join(map(str, j.disagreements)))}</p>"
                if j.disagreements
                else ""
            )
        )
    return "".join(out)


def _html_categories(result: BatchResult, a: BatchAnalytics) -> str:
    out: list[str] = []
    if a.categories:
        out.append(
            "<h2>By category</h2><table><tr><th>Category</th><th class='num'>Rows</th>"
            "<th class='num'>Mean score</th><th class='num'>Pass rate</th><th>Top failure type</th></tr>"
            + "".join(
                f"<tr><td>{_e(c.category)}</td><td class='num'>{c.rows}</td><td class='num'>{c.mean_score:.2f}</td>"
                f"<td class='num'>{c.pass_rate:.0%}</td><td>{_e(c.top_type)}</td></tr>"
                for c in a.categories
            )
            + "</table>"
        )

    return "".join(out)


def _html_rows(result: BatchResult, a: BatchAnalytics) -> str:
    out: list[str] = []
    out.append(
        "<h2>All rows</h2><table><tr><th class='num'>Row</th><th>Question</th><th>Status</th>"
        "<th class='num'>Score</th><th class='num'>Wrong</th><th class='num'>Not found</th><th>Note</th></tr>"
    )
    for r in result.rows:
        rep = r.report
        st = rep.status.value if rep else ("SKIPPED" if r.skipped else "ERROR")
        note = (r.error.code if r.error else "") or (r.skipped or "")
        out.append(
            f"<tr><td class='num'>{r.row}</td><td>{_e(r.question[:140])}</td>"
            f"<td><span class='badge {_status_cls(st)}'>{_e(st)}</span></td>"
            f"<td class='num'>{_num(rep.faithfulness_score) if rep else '-'}</td>"
            f"<td class='num'>{rep.contradicted_claims if rep else '-'}</td>"
            f"<td class='num'>{rep.ungrounded_claims if rep else '-'}</td><td>{_e(note)}</td></tr>"
        )
    out.append("</table>")

    return "".join(out)


def _html_worst(result: BatchResult, a: BatchAnalytics) -> str:
    out: list[str] = []
    worst = {w["row"] for w in a.worst_rows if w["status"] != "PASS"}
    if worst:
        out.append("<h2>Worst rows in detail</h2>")
        for r in result.rows:
            if r.row in worst and r.report:
                out.append(
                    f"<div class='row-block'><h3>Row {r.row}</h3>{_report_html(r.report)}</div>"
                )
    return "".join(out)


def _html_timing(result: BatchResult, a: BatchAnalytics) -> str:
    out: list[str] = []
    if a.seconds_mean is not None:
        out.append(
            f"<p class='note'>Audit time: {a.seconds_total:.1f} s total, {a.seconds_mean:.1f} s mean per row, "
            f"{a.seconds_p95:.1f} s p95.</p>"
        )
    return "".join(out)


def _batch_html(result: BatchResult) -> str:
    a = analyze(result)
    sections = (
        _html_summary,
        _html_failures,
        _html_ab,
        _html_judge,
        _html_categories,
        _html_rows,
        _html_worst,
        _html_timing,
    )
    return "".join(section(result, a) for section in sections)


def to_html(result: Result, meta: ExportMeta | None = None) -> bytes:
    meta = meta or ExportMeta()
    if isinstance(result, BatchResult):
        return _page(f"{meta.title}: batch of {len(result.rows)} rows", meta, _batch_html(result))
    if isinstance(result, tuple):
        ra, rb = result
        sa, sb = ra.faithfulness_score, rb.faithfulness_score
        winner = "Answer A wins" if sa > sb else "Answer B wins" if sb > sa else "Tie"
        body = (
            f"<div class='qa'><b>Question</b><br>{_e(ra.question)}</div>"
            f"<h2>{winner} ({sa:.2f} vs {sb:.2f})</h2>"
            f"<h2>Answer A</h2><div class='qa'>{_e(ra.answer)}</div>{_report_html(ra, show_qa=False)}"
            f"<h2>Answer B</h2><div class='qa'>{_e(rb.answer)}</div>{_report_html(rb, show_qa=False)}"
        )
        return _page(f"{meta.title}: A/B comparison", meta, body)
    return _page(meta.title, meta, _report_html(result))


EXPORTERS = {"json": to_json, "xlsx": to_excel, "html": to_html}
MIME = {
    "json": "application/json",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "html": "text/html",
}
