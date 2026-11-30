"""Section D for batch runs: summary tiles, results table, CSV export, row detail."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from hallucination_hunter.batch import BatchResult, RowResult
from hallucination_hunter.ingest import csv_safe
from ui.components import esc, notice, score_class, section_head
from ui.report import lang_check, render_error, render_report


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


def _row_record(r: RowResult, with_b: bool) -> dict[str, object]:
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


def _winner(sa: float, sb: float) -> str:
    return "A" if sa > sb else "B" if sb > sa else "Tie"


def batch_table(result: BatchResult) -> pd.DataFrame:
    """One row per input row, all cells as display text ("" for blanks)."""
    with_b = any(r.has_b for r in result.rows)
    df = pd.DataFrame([_row_record(r, with_b) for r in result.rows])
    for col in ("Answer rel.", "Language"):
        if col in df and df[col].isna().all():
            df = df.drop(columns=col)
    # Mixed number/blank columns break Streamlit's Arrow serialisation.
    for col in df.columns:
        df[col] = df[col].map(_cell)
    return df


def render_batch_results(result: BatchResult) -> None:
    section_head("D", "Batch Report")
    s = result.summary()
    avg = s["avg_score"]
    problems = s["errors"] + s["skipped"]
    tiles = [
        ("Rows", s["rows"], ""),
        (
            "Avg score",
            f"{avg:.2f}" if avg is not None else "-",
            score_class(avg) if avg is not None else "",
        ),
        ("Pass", s["pass"], "hh-gauge-pass"),
        ("Warning", s["warning"], "hh-gauge-warn"),
        ("Fail", s["fail"], "hh-gauge-fail"),
        ("Errors / skipped", problems, "hh-gauge-fail" if problems else ""),
    ]
    st.markdown(
        "<div class='hh-tiles'>"
        + "".join(
            f"<div class='hh-tile'><div class='hh-tile-v {c}'>{v}</div>"
            f"<div class='hh-tile-k'>{k}</div></div>"
            for k, v, c in tiles
        )
        + "</div>",
        unsafe_allow_html=True,
    )
    if result.stopped_early:
        notice(
            "fail", "Batch stopped early: the API key was rejected. Fix it in Section A and rerun."
        )

    df = batch_table(result)
    st.dataframe(df, hide_index=True, width="stretch")
    st.download_button(
        "Download CSV",
        data=df.map(csv_safe).to_csv(index=False).encode("utf-8-sig"),
        file_name="hallucination_hunter_batch.csv",
        mime="text/csv",
        key="hh_batch_dl",
    )

    st.markdown("<div class='hh-sub'>Row detail</div>", unsafe_allow_html=True)
    pick = st.selectbox(
        "Row",
        [r.row for r in result.rows],
        format_func=lambda n: f"Row {n}",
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
