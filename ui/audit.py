"""Audit page: wires Sections A-D together and runs the audit.

A  Provider setup   -> ui/provider.py
B  Inputs           -> ui/inputs.py
C  Run              -> this module
D  Results          -> ui/report.py (single, A/B) and ui/batch_view.py (batch)
"""

from __future__ import annotations

import streamlit as st

from hallucination_hunter.batch import run_batch
from hallucination_hunter.errors import to_error_detail
from hallucination_hunter.exports import ExportMeta
from hallucination_hunter.ingest import BatchRow
from hallucination_hunter.pipeline import HallucinationHunter
from ui.batch_view import render_batch_results
from ui.components import (
    MODE_AB,
    MODE_BATCH,
    RESULT_KEYS,
    guard,
    render_downloads,
    section_head,
    set_result,
)
from ui.guide import PAGE_GUIDE, go_to
from ui.inputs import render_inputs
from ui.provider import render_provider_setup
from ui.report import render_error, render_report

_PROGRESS_STEPS = {
    "extracting": 0.15,
    "verifying": 0.45,
    "classifying": 0.7,
    "scoring": 0.85,
    "calculating": 0.95,
}


def _blocked_reason(
    provider: str | None, model: str | None, api_key: str | None, is_batch: bool, runnable: int
) -> str | None:
    """Why the Run button is disabled, or None when it can run."""
    missing = [
        n for n, v in (("provider", provider), ("model", model), ("API key", api_key)) if not v
    ]
    if missing:
        return f"Section A needs: {', '.join(missing)}."
    if is_batch and not runnable:
        return "Load a batch file with at least one valid row."
    return None


# One audit = 1 claim extraction + 1 relevance call + 1 call per claim
# + 1 per failed claim. Typical answers have 3 to 8 claims.
CALLS_PER_ANSWER = (5, 12)


def _cost_hint(batch: list[BatchRow] | None, mode: str | None) -> str:
    """Rough model-call estimate, so nobody burns a free-tier quota by surprise."""
    if batch is not None:
        answers = sum(1 + bool(r.answer_b) for r in batch if r.ok)
    else:
        answers = 2 if mode == MODE_AB else 1
    lo, hi = (answers * n for n in CALLS_PER_ANSWER)
    return f"{answers} answer(s) to check · about {lo}–{hi} model calls"


def _render_execution(
    provider: str | None,
    model: str | None,
    api_key: str | None,
    source: str,
    question: str,
    answer: str,
) -> None:
    section_head("C", "Run Audit")
    mode = st.session_state.get("hh_mode")
    batch: list[BatchRow] | None = st.session_state.get("hh_batch_rows")
    runnable = sum(r.ok for r in batch or [])
    is_batch = mode == MODE_BATCH

    why = _blocked_reason(provider, model, api_key, is_batch, runnable)
    blocked = why is not None

    col_run, col_clear, col_hint = st.columns([1, 1, 3])
    with col_run:
        run_clicked = st.button(
            f"Run Batch ({runnable})" if is_batch else "Run Audit",
            type="primary",
            width="stretch",
            key="hh_run_button",
            disabled=blocked,
        )
    with col_clear:
        if st.button("Clear", width="stretch", key="hh_clear_button"):
            for k in RESULT_KEYS:
                st.session_state.pop(k, None)
            st.rerun()
    with col_hint:
        hint = why or _cost_hint(batch if is_batch else None, mode)
        st.markdown(f"<div class='hh-run-hint'>{hint}</div>", unsafe_allow_html=True)

    if not run_clicked:
        return

    progress_slot = st.empty()
    bar = progress_slot.progress(0.0, text="Starting…")
    try:
        hunter = HallucinationHunter(api_key=api_key, provider=provider, model=model)
        st.session_state["last_meta"] = ExportMeta(provider or "", model or "")

        if is_batch:
            set_result(
                "last_batch",
                run_batch(
                    hunter,
                    batch or [],
                    lambda done, total, label: bar.progress(
                        done / max(total, 1), text=f"{label} ({done}/{total})"
                    ),
                ),
            )
            return

        def on_progress(msg: str) -> None:
            pct = next((v for k, v in _PROGRESS_STEPS.items() if k in msg.lower()), 0.1)
            bar.progress(pct, text=msg)

        if mode == MODE_AB:
            set_result(
                "last_report_pair",
                hunter.audit_pair(
                    source=source,
                    question=question,
                    answer_a=answer,
                    answer_b=st.session_state.get("hh_answer_b", ""),
                    progress_callback=on_progress,
                ),
            )
        else:
            set_result(
                "last_report",
                hunter.audit(
                    source=source,
                    question=question,
                    answer=answer,
                    progress_callback=on_progress,
                ),
            )
    except Exception as e:  # shown as a compact error card, never a traceback
        set_result("last_error", to_error_detail(e))
    finally:
        progress_slot.empty()


def _render_ab(report_a, report_b) -> None:
    section_head("D", "A/B Comparison Report")
    sa, sb = report_a.faithfulness_score, report_b.faithfulness_score
    if sa > sb:
        cls, txt = "hh-ab-winner-a", f"Answer A wins ({sa:.2f} vs {sb:.2f})"
    elif sb > sa:
        cls, txt = "hh-ab-winner-b", f"Answer B wins ({sb:.2f} vs {sa:.2f})"
    else:
        cls, txt = "hh-ab-winner-tie", f"Tie ({sa:.2f} each)"
    st.markdown(f"<div class='hh-ab-verdict {cls}'>{txt}</div>", unsafe_allow_html=True)
    render_downloads((report_a, report_b), "ab")
    for col, label, rep in zip(st.columns(2), ("A", "B"), (report_a, report_b), strict=True):
        with col:
            st.markdown(
                f"<div class='hh-ab-report-label'>Answer {label}</div>", unsafe_allow_html=True
            )
            render_report(rep)


def _render_results() -> None:
    state = st.session_state
    if state.get("last_error") is not None:
        section_head("D", "Audit Failed")
        render_error(state["last_error"])
    elif state.get("last_batch") is not None:
        guard("The batch report", render_batch_results, state["last_batch"])
    elif state.get("last_report_pair") is not None:
        guard("The A/B report", _render_ab, *state["last_report_pair"])
    elif state.get("last_report") is not None:
        section_head("D", "Audit Report")
        guard("The download buttons", render_downloads, state["last_report"], "single")
        guard("The report", render_report, state["last_report"])


def audit_ui() -> None:
    st.markdown(
        "<div class='hh-page-head'>"
        "<h1 class='hh-page-title'>Audit an LLM Answer</h1>"
        "<p class='hh-page-sub'>"
        "Paste or upload a source, add the answer (or a whole batch), and get a "
        "per-claim verdict on every drift."
        "</p>"
        "</div>",
        unsafe_allow_html=True,
    )
    st.button(
        "📖 New here? Open the step-by-step guide",
        key="hh_open_guide",
        type="tertiary",
        on_click=go_to,
        args=(PAGE_GUIDE,),
    )
    provider, model, api_key = render_provider_setup()
    st.markdown("<div class='hh-section-gap'></div>", unsafe_allow_html=True)
    source, question, answer = render_inputs()
    st.markdown("<div class='hh-section-gap'></div>", unsafe_allow_html=True)
    _render_execution(provider, model, api_key, source, question, answer)
    st.markdown("<div class='hh-section-gap'></div>", unsafe_allow_html=True)
    _render_results()
