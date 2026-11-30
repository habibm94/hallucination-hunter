"""Section D for batch runs: key findings, analytics tabs, downloads, row detail."""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from hallucination_hunter.analytics import QUADRANTS, BatchAnalytics, analyze, insights
from hallucination_hunter.batch import BatchResult, RowResult
from hallucination_hunter.models import PASS_THRESHOLD, WARNING_THRESHOLD
from ui.components import esc, guard, notice, render_downloads, score_class, section_head
from ui.report import lang_check, render_error, render_report

_PASS, _WARN, _FAIL, _ACC, _MUTED = "#00C853", "#FFD600", "#FF3D00", "#00D9FF", "#9AA0AC"


# ------------------------------------------------------------------ #
# Results table                                                        #
# ------------------------------------------------------------------ #


def _status(r: RowResult) -> str:
    if r.report:
        return r.report.status.value
    return "SKIPPED" if r.skipped else "ERROR"


def _cell(v: object) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float):
        return f"{v:.2f}"
    return str(v)


def _winner(sa: float, sb: float) -> str:
    return "A" if sa > sb else "B" if sb > sa else "Tie"


def _row_record(r: RowResult, with_b: bool, quadrant: str) -> dict[str, object]:
    a = r.report
    rec: dict[str, object] = {
        "Row": r.row,
        "Prompt": (r.question[:70] + "…") if len(r.question) > 70 else r.question,
        "Score": a.faithfulness_score if a else None,
        "Status": _status(r),
        "Claims": a.total_claims if a else None,
        "Contradicted": a.contradicted_claims if a else None,
        "Not found": a.ungrounded_claims if a else None,
        "Answer rel.": a.answer_relevance_score if a else None,
        "RAG": quadrant,
        "Category": r.category,
        "Expected": r.expected,
    }
    if with_b:
        b = r.report_b
        rec["Score B"] = b.faithfulness_score if b else None
        rec["Winner"] = _winner(a.faithfulness_score, b.faithfulness_score) if a and b else None
    if a is not None:
        bn = lang_check(a)
        if bn.relevant:
            rec["Language"] = "OK" if bn.passed else f"{len(bn.flags)} issue(s)"
    rec["Note"] = r.error.code if r.error else (r.skipped or "")
    return rec


def batch_table(result: BatchResult, analytics: BatchAnalytics | None = None) -> pd.DataFrame:
    """One row per input row, all cells as display text ("" for blanks)."""
    a = analytics or analyze(result)
    with_b = any(r.has_b for r in result.rows)
    df = pd.DataFrame(
        [_row_record(r, with_b, a.quadrant_by_row.get(r.row, "")) for r in result.rows]
    )
    for col in ("Answer rel.", "Language", "RAG", "Category", "Expected"):
        if col in df and (df[col].isna() | (df[col] == "")).all():
            df = df.drop(columns=col)
    # Mixed number/blank columns break Streamlit's Arrow serialisation.
    for col in df.columns:
        df[col] = df[col].map(_cell)
    return df


# ------------------------------------------------------------------ #
# Charts (Altair)                                                      #
# ------------------------------------------------------------------ #


def _histogram(scores: list[float]) -> alt.LayerChart:
    df = pd.DataFrame({"score": scores})
    bars = (
        alt.Chart(df)
        .transform_calculate(
            band=f"datum.score >= {PASS_THRESHOLD} ? 'PASS' : "
            f"datum.score >= {WARNING_THRESHOLD} ? 'WARNING' : 'FAIL'"
        )
        .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
        .encode(
            x=alt.X("score:Q", bin=alt.Bin(extent=[0, 1], step=0.1), title="Faithfulness score"),
            y=alt.Y("count():Q", title="Rows"),
            color=alt.Color(
                "band:N",
                scale=alt.Scale(domain=["FAIL", "WARNING", "PASS"], range=[_FAIL, _WARN, _PASS]),
                legend=alt.Legend(title=None, orient="top"),
            ),
            tooltip=[alt.Tooltip("count():Q", title="Rows")],
        )
    )
    rules = (
        alt.Chart(pd.DataFrame({"x": [WARNING_THRESHOLD, PASS_THRESHOLD]}))
        .mark_rule(strokeDash=[4, 3], color=_MUTED)
        .encode(x="x:Q")
    )
    return (bars + rules).properties(height=220)


def _hbar_height(n: int) -> int:
    return max(110, 34 * n + 60)


def _show(chart: alt.TopLevelMixin, height: int) -> None:
    # Explicit pixel height: charts inside tabs that are hidden on first render
    # would otherwise measure their height as zero and draw no bars.
    st.altair_chart(chart, width="stretch", height=height)


def _hbar(
    df: pd.DataFrame, label: str, value: str, color: str, title: str, integer: bool = True
) -> alt.Chart:
    return (
        alt.Chart(df)
        .mark_bar(color=color, cornerRadiusEnd=3)
        .encode(
            y=alt.Y(f"{label}:N", sort="-x", title=None),
            x=alt.X(
                f"{value}:Q",
                title=title,
                axis=alt.Axis(tickMinStep=1, format="d") if integer else alt.Axis(format=".2f"),
            ),
            tooltip=list(df.columns),
        )
        .properties(height=_hbar_height(len(df)) - 50)
    )


# ------------------------------------------------------------------ #
# Tabs                                                                 #
# ------------------------------------------------------------------ #


def _tiles(a: BatchAnalytics) -> None:
    pr, fr = a.pass_rate, a.fail_rate
    mean_cls = score_class(a.mean) if a.mean is not None else ""
    tiles = [
        ("Audited", f"{a.audited}/{a.rows}", "", f"{a.errors} errors · {a.skipped} skipped"),
        (
            "Mean score",
            "-" if a.mean is None else f"{a.mean:.2f}",
            mean_cls,
            "" if a.mean is None else f"median {a.median:.2f} · p10 {a.p10:.2f}",
        ),
        (
            "Pass rate",
            f"{pr.rate:.0%}",
            "hh-gauge-pass",
            f"95% CI {pr.ci_low:.0%}–{pr.ci_high:.0%}",
        ),
        (
            "Fail rate",
            f"{fr.rate:.0%}",
            "hh-gauge-fail",
            f"95% CI {fr.ci_low:.0%}–{fr.ci_high:.0%}",
        ),
        (
            "Wrong claims",
            f"{a.contradiction_rate:.0%}",
            "",
            f"{a.claims['contradicted']} of {a.claims['total']}",
        ),
        (
            "Time / row",
            "-" if a.seconds_mean is None else f"{a.seconds_mean:.1f}s",
            "",
            "" if a.seconds_p95 is None else f"p95 {a.seconds_p95:.1f}s",
        ),
    ]
    st.markdown(
        "<div class='hh-tiles'>"
        + "".join(
            f"<div class='hh-tile'><div class='hh-tile-v {c}'>{esc(v)}</div>"
            f"<div class='hh-tile-k'>{esc(k)}</div><div class='hh-tile-s'>{esc(sub)}</div></div>"
            for k, v, c, sub in tiles
        )
        + "</div>",
        unsafe_allow_html=True,
    )


def _tab_overview(a: BatchAnalytics, result: BatchResult) -> None:
    items = "".join(f"<li>{esc(t)}</li>" for t in insights(a))
    st.markdown(
        f"<div class='hh-findings'><div class='hh-sub'>Key findings</div><ul>{items}</ul></div>",
        unsafe_allow_html=True,
    )
    if result.scores:
        st.markdown("<div class='hh-sub'>Score distribution</div>", unsafe_allow_html=True)
        _show(_histogram(result.scores), 270)
        st.caption(
            "Dashed lines are the WARNING (0.50) and PASS (0.85) thresholds. Look at the left tail first."
        )


def _tab_failures(a: BatchAnalytics) -> None:
    col1, col2 = st.columns(2)
    with col1:
        st.markdown("<div class='hh-sub'>Hallucination types</div>", unsafe_allow_html=True)
        if a.type_pareto:
            df = pd.DataFrame(a.type_pareto).rename(columns={"type": "Type", "count": "Count"})
            _show(
                _hbar(df[["Type", "Count"]], "Type", "Count", _FAIL, "Tagged claims"),
                _hbar_height(len(df)),
            )
        else:
            notice("ok", "No hallucination types were tagged.")
    with col2:
        st.markdown("<div class='hh-sub'>RAG failure attribution</div>", unsafe_allow_html=True)
        qdf = pd.DataFrame(
            {"Where": [q.capitalize() for q in a.quadrants], "Rows": list(a.quadrants.values())}
        )
        qdf = qdf[qdf.Rows > 0]
        if len(qdf):
            _show(_hbar(qdf, "Where", "Rows", _ACC, "Rows"), _hbar_height(len(qdf)))
        else:
            notice("info", "Relevance was not measured for these rows.")
    st.markdown(
        "<div class='hh-legend'>"
        + "".join(
            f"<div><b>{q.capitalize()}</b> · {esc(QUADRANTS[q].split(': ', 1)[1])}</div>"
            for q in ("generation", "retrieval", "both")
        )
        + "</div>",
        unsafe_allow_html=True,
    )
    bad = [w for w in a.worst_rows if w["status"] != "PASS"]
    if bad:
        st.markdown(
            "<div class='hh-sub'>Worst rows (open them in the Rows tab)</div>",
            unsafe_allow_html=True,
        )
        st.dataframe(
            pd.DataFrame(bad).rename(columns=str.capitalize).astype(str),
            hide_index=True,
            width="stretch",
        )


def _tab_categories(a: BatchAnalytics) -> None:
    df = pd.DataFrame(
        [
            {
                "Category": c.category,
                "Rows": c.rows,
                "Mean score": c.mean_score,
                "Pass rate": f"{c.pass_rate:.0%}",
                "Top failure type": c.top_type,
            }
            for c in a.categories
        ]
    )
    _show(
        _hbar(
            df[["Category", "Mean score"]],
            "Category",
            "Mean score",
            _ACC,
            "Mean faithfulness",
            integer=False,
        ),
        _hbar_height(len(df)),
    )
    st.dataframe(df.astype(str), hide_index=True, width="stretch")


def _tab_ab(a: BatchAnalytics) -> None:
    ab = a.ab
    st.markdown(
        f"<div class='hh-ab-verdict hh-ab-winner-tie'>{esc(ab.verdict)}</div>",
        unsafe_allow_html=True,
    )
    c = st.columns(4)
    c[0].metric("A wins", ab.wins_a)
    c[1].metric("B wins", ab.wins_b)
    c[2].metric("Ties", ab.ties)
    c[3].metric(
        "Mean B − A", f"{ab.mean_delta:+.3f}", help=f"95% CI {ab.ci_low:+.3f} to {ab.ci_high:+.3f}"
    )
    st.caption(
        f"{ab.pairs} pairs. Sign test p = {ab.p_value:.3f}: below 0.05 means the difference is unlikely to be chance."
    )


def _fmt(v: float | None) -> str:
    return "-" if v is None else f"{v:.2f}"


def _tab_judge(a: BatchAnalytics) -> None:
    j = a.judge
    c = st.columns(5)
    c[0].metric("Accuracy", f"{j.accuracy:.0%}", help=f"{j.labelled} rows with a human label")
    c[1].metric(
        "Precision",
        _fmt(j.precision),
        help="Of the rows the judge flagged, how many humans marked FAIL",
    )
    c[2].metric(
        "Recall", _fmt(j.recall), help="Of the rows humans marked FAIL, how many the judge caught"
    )
    c[3].metric("F1", _fmt(j.f1))
    c[4].metric("Cohen's κ", _fmt(j.kappa), help=f"Agreement beyond chance: {j.kappa_label}")
    st.dataframe(
        pd.DataFrame(
            {
                "": ["Human: FAIL", "Human: PASS"],
                "Judge flagged": [j.tp, j.fp],
                "Judge passed": [j.fn, j.tn],
            }
        ).astype(str),
        hide_index=True,
        width="stretch",
    )
    if j.disagreements:
        st.caption("Disagreements on rows: " + ", ".join(map(str, j.disagreements)))
    st.caption("The judge 'flags' a row when its status is WARNING or FAIL.")


def _row_label(r: RowResult) -> str:
    if r.report:
        return f"Row {r.row} · {r.report.status.value} · {r.report.faithfulness_score:.2f} · {r.question[:50]}"
    return f"Row {r.row} · {'SKIPPED' if r.skipped else 'ERROR'} · {r.question[:50]}"


def _tab_rows(result: BatchResult, a: BatchAnalytics) -> None:
    by_row = {r.row: r for r in result.rows}
    st.dataframe(batch_table(result, a), hide_index=True, width="stretch")
    st.markdown("<div class='hh-sub'>Row detail</div>", unsafe_allow_html=True)
    pick = st.selectbox(
        "Row",
        [r.row for r in result.rows],
        format_func=lambda n: _row_label(by_row[n]),
        key="hh_batch_pick",
        label_visibility="collapsed",
    )
    r = next(x for x in result.rows if x.row == pick)
    if r.skipped:
        notice("info", esc(r.skipped))
        return
    sides = [("A", r.report, r.error)] + ([("B", r.report_b, r.error_b)] if r.has_b else [])
    for col, (label, rep, err) in zip(st.columns(len(sides)), sides, strict=True):
        with col:
            if len(sides) > 1:
                st.markdown(
                    f"<div class='hh-ab-report-label'>Answer {label}</div>", unsafe_allow_html=True
                )
            if rep is not None:
                render_report(rep)
            elif err is not None:
                render_error(err)
            else:
                notice("info", "Not run.")


def render_batch_results(result: BatchResult) -> None:
    section_head("D", "Batch Report")
    a = analyze(result)
    _tiles(a)
    if result.stopped_early:
        notice(
            "fail", "Batch stopped early: the API key was rejected. Fix it in Section A and rerun."
        )
    guard("The download buttons", render_downloads, result, "batch")

    tabs = [("Overview", lambda: _tab_overview(a, result)), ("Failures", lambda: _tab_failures(a))]
    if a.categories:
        tabs.append(("Categories", lambda: _tab_categories(a)))
    if a.ab:
        tabs.append(("A/B", lambda: _tab_ab(a)))
    if a.judge:
        tabs.append(("Judge vs human", lambda: _tab_judge(a)))
    tabs.append(("Rows", lambda: _tab_rows(result, a)))
    for tab, (name, fn) in zip(st.tabs([t for t, _ in tabs]), tabs, strict=True):
        with tab:
            guard(f"The {name} tab", fn)
