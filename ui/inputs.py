"""Section B: context (paste / PDF), question, answers, and batch files."""

from __future__ import annotations

import hashlib
from pathlib import Path

import streamlit as st

from hallucination_hunter.errors import MAX_ANSWER_CHARS, MAX_QUESTION_CHARS, MAX_SOURCE_CHARS
from hallucination_hunter.ingest import (
    MAX_BATCH_ROWS,
    MAX_PDF_BYTES,
    MAX_PDF_PAGES,
    MAX_TABLE_BYTES,
    BatchLayout,
    BatchRow,
    IngestError,
    PdfText,
    fetch_google_sheet,
    load_table,
    parse_batch,
    read_pdf,
    template_csv,
)
from ui.components import (
    EXPECT_LANG,
    MODE_AB,
    MODE_BATCH,
    MODE_SINGLE,
    char_counter,
    esc,
    notice,
    section_head,
    session_cache,
)

CTX_PASTE = "Paste text"

CTX_PDF = "Upload PDF"

SRC_FILE = "Upload Excel / CSV"

SRC_SHEET = "Google Sheet link"

SRC_DEMO = "Demo file (10 rows)"
DEMO_FILE = Path(__file__).resolve().parents[1] / "examples" / "demo_batch.csv"

_LAYOUT_LABELS = {
    BatchLayout.CONTEXT_IN_FILE: "Context inside the file",
    BatchLayout.SHARED_CONTEXT: "One shared context (PDF or pasted)",
}


def _cached_pdf(data: bytes) -> PdfText:
    key = hashlib.sha256(data).hexdigest()
    return session_cache("pdf", key, lambda: read_pdf(data))


def _render_context_input(required: bool = True) -> str:
    """Context from pasted text or an uploaded PDF. Returns the text."""
    label = "Source Context" if required else "Shared Context"
    choice = st.radio(
        label,
        [CTX_PASTE, CTX_PDF],
        horizontal=True,
        key="hh_ctx_choice",
        help="The ground truth every claim is checked against.",
    )

    if choice == CTX_PASTE:
        text = st.text_area(
            f"{label} (max {MAX_SOURCE_CHARS:,} chars)",
            placeholder="Paste a policy doc, KB article, or retrieved chunks...",
            height=200,
            max_chars=MAX_SOURCE_CHARS,
            key="hh_input_source",
            label_visibility="collapsed",
        )
        char_counter(text, MAX_SOURCE_CHARS)
        return text

    up = st.file_uploader(
        f"PDF · max {MAX_PDF_BYTES // 1_048_576} MB · {MAX_PDF_PAGES} pages · text-based (not scanned)",
        type=["pdf"],
        key="hh_ctx_pdf",
    )
    if up is None:
        return ""
    try:
        pdf = _cached_pdf(up.getvalue())
    except IngestError as e:
        notice("fail", esc(str(e)))
        return ""

    col_a, col_b, col_c = st.columns([1, 1, 2])
    with col_a:
        first = st.number_input("From page", 1, pdf.page_count, 1, key="hh_pdf_first")
    with col_b:
        last = st.number_input("To page", 1, pdf.page_count, pdf.page_count, key="hh_pdf_last")
    if last < first:
        notice("warn", "'To page' must be after 'From page'.")
        return ""
    text = pdf.text(int(first), int(last))
    with col_c:
        st.markdown("<div style='height:1.9rem'></div>", unsafe_allow_html=True)
        char_counter(text, MAX_SOURCE_CHARS)

    if len(text) > MAX_SOURCE_CHARS:
        notice(
            "warn",
            f"Selected pages give {len(text):,} chars; limit is {MAX_SOURCE_CHARS:,}. "
            "Narrow the page range.",
        )
        return ""
    notice("ok", f"{esc(up.name)} · pages {first}–{last} of {pdf.page_count} loaded")
    with st.popover("Preview extracted text"):
        st.text(text[:3000] + ("\n…" if len(text) > 3000 else ""))
    return text


def _render_format_guide(layout: BatchLayout) -> None:
    cols = layout.columns
    head = "".join(f"<th>{'ABCD'[i]}</th>" for i in range(len(cols)))
    body = "".join(f"<td>{c}</td>" for c in cols)
    st.markdown(
        "<div class='hh-format'>"
        f"<table><tr>{head}</tr><tr>{body}</tr></table>"
        "<div class='hh-format-notes'>"
        "Row 1 = header (skipped) · first sheet only · "
        f"max {MAX_BATCH_ROWS} rows · .xlsx / .csv ≤ {MAX_TABLE_BYTES // 1_048_576} MB · "
        "fill column D/C only to compare two answers"
        "<br><b>Optional extra columns</b> (any position after these, matched by header name): "
        "<code>Category</code> to break results down by topic, model or prompt version · "
        "<code>Expected</code> with PASS / FAIL human labels to measure how well the AI judge agrees with you"
        "</div></div>",
        unsafe_allow_html=True,
    )


def _render_batch_inputs() -> list[BatchRow] | None:
    layout = st.radio(
        "Where is the context?",
        list(BatchLayout),
        format_func=_LAYOUT_LABELS.get,
        horizontal=True,
        key="hh_batch_layout",
    )

    shared = ""
    if layout is BatchLayout.SHARED_CONTEXT:
        shared = _render_context_input(required=False)

    st.markdown("<div class='hh-sub'>Batch file format</div>", unsafe_allow_html=True)
    col_guide, col_tpl = st.columns([4, 1])
    with col_guide:
        _render_format_guide(layout)
    with col_tpl:
        st.download_button(
            "Template",
            data=template_csv(layout),
            file_name=f"hh_batch_template_{layout.value}.csv",
            mime="text/csv",
            width="stretch",
            key=f"hh_tpl_{layout.value}",
            help="Download an example file in this layout.",
            on_click="ignore",
        )

    sources = [SRC_FILE, SRC_SHEET, SRC_DEMO]  # fixed list: changing options under a key is fragile
    src = st.radio(
        "Batch source",
        sources,
        horizontal=True,
        key="hh_batch_src",
        help="The demo file has 10 customer-support answers in 3 categories, each with a second "
        "answer and a human label, so every analytics tab has data.",
    )
    rows: list[list[str]] | None = None
    try:
        if src == SRC_FILE:
            up = st.file_uploader("Batch file", type=["xlsx", "csv"], key="hh_batch_file")
            if up is not None:
                rows = load_table(up.getvalue(), up.name)
        elif src == SRC_SHEET:
            url = st.text_input(
                "Google Sheet link",
                placeholder="https://docs.google.com/spreadsheets/d/…",
                key="hh_batch_url",
                help="Sharing must be 'Anyone with the link can view'. The tab in the link (gid) is used.",
            )
            if url:
                if st.button(
                    "Reload sheet", key="hh_sheet_reload", help="Fetch the latest version"
                ):
                    st.session_state.pop("_cache_sheet", None)
                rows = _cached_sheet(url.strip())
        elif src == SRC_DEMO:
            rows = load_table(DEMO_FILE.read_bytes(), DEMO_FILE.name)
            if layout is not BatchLayout.CONTEXT_IN_FILE:
                notice(
                    "info",
                    "The demo file has its own context column, so it is read as 'Context inside the file'.",
                )
                layout = BatchLayout.CONTEXT_IN_FILE
        if rows is None:
            return None
        batch = parse_batch(rows, layout, shared_context=shared)
    except IngestError as e:
        notice("fail", esc(str(e)))
        return None

    good = sum(r.ok for r in batch)
    bad = len(batch) - good
    pairs = sum(bool(r.answer_b) for r in batch if r.ok)
    msg = f"{good} row(s) ready"
    if pairs:
        msg += f" · {pairs} with A/B"
    if bad:
        msg += f" · {bad} will be skipped"
    notice("ok" if not bad else "warn", msg)

    if bad:
        items = "".join(
            f"<li><b>Row {r.row}</b> — {esc('; '.join(r.problems))}</li>" for r in batch if not r.ok
        )
        st.markdown(f"<ul class='hh-problems'>{items}</ul>", unsafe_allow_html=True)
    return batch


def _cached_sheet(url: str) -> list[list[str]]:
    # Per session; the "Reload sheet" button clears it to pick up edits.
    with st.spinner("Fetching sheet…"):
        return session_cache("sheet", url, lambda: load_table(fetch_google_sheet(url), "sheet.csv"))


EXAMPLES: dict[str, dict[str, str]] = {
    "en": {
        "hh_input_source": (
            "The Eiffel Tower was completed in 1889 for the World's Fair in Paris. "
            "It is 330 metres tall and was designed by Gustave Eiffel's engineering company."
        ),
        "hh_input_question": "When was the Eiffel Tower completed, and how tall is it?",
        "hh_input_answer": (
            "The Eiffel Tower was completed in 1901 and stands 330 metres tall. "
            "It was originally built as a radio antenna for the French army."
        ),
        "hh_expect_lang": "Auto",
    },
    "bn": {
        "hh_input_source": "পণ্য কেনার ৩০ দিনের মধ্যে ফেরত দেওয়া যায়। ফেরতের জন্য রসিদ লাগবে।",
        "hh_input_question": "ফেরতের সময়সীমা কত দিন?",
        "hh_input_answer": "এই policy অনুযায়ী ৪৫ দিনের মধ্যে refund পাওয়া যায়, রসিদ লাগে না।",
        "hh_expect_lang": "Bengali only (বাংলা)",
    },
}


def _load_example(kind: str) -> None:
    """Button callback: runs before widgets are drawn, so it may set their values."""
    st.session_state.update(EXAMPLES[kind], hh_mode=MODE_SINGLE, hh_ctx_choice=CTX_PASTE)


def render_inputs() -> tuple[str, str, str]:
    section_head("B", "Audit Inputs", "context · question · answer")

    ex_en, ex_bn, _ = st.columns([1, 1, 2])
    ex_en.button(
        "Try an example",
        key="hh_ex_en",
        on_click=_load_example,
        args=("en",),
        width="stretch",
        help="Fill the form with a sample containing two hallucinations.",
    )
    ex_bn.button(
        "Try a বাংলা example",
        key="hh_ex_bn",
        on_click=_load_example,
        args=("bn",),
        width="stretch",
        help="Bengali sample with a wrong number and English words mixed in.",
    )

    mode = st.radio(
        "Mode",
        [MODE_SINGLE, MODE_AB, MODE_BATCH],
        horizontal=True,
        key="hh_mode",
        help="Single: one answer. A/B: two answers side by side. Batch: many rows from a file.",
    )
    st.selectbox(
        "Expected answer language",
        list(EXPECT_LANG),
        key="hh_expect_lang",
        help=(
            "Adds rule-based language checks to the report (no extra API cost). "
            "Auto: a Bengali source expects a Bengali answer; an English answer "
            "to a Bengali source is allowed as cross-lingual."
        ),
    )

    if mode == MODE_BATCH:
        st.session_state["hh_batch_rows"] = _render_batch_inputs()
        return "", "", ""

    source = _render_context_input()

    question = st.text_area(
        f"User Question (max {MAX_QUESTION_CHARS:,} chars)",
        placeholder="What was asked of the LLM?",
        height=80,
        max_chars=MAX_QUESTION_CHARS,
        key="hh_input_question",
    )
    char_counter(question, MAX_QUESTION_CHARS)

    if mode == MODE_SINGLE:
        answer = st.text_area(
            f"LLM Answer (max {MAX_ANSWER_CHARS:,} chars)",
            placeholder="Paste the model's response here...",
            height=160,
            max_chars=MAX_ANSWER_CHARS,
            key="hh_input_answer",
        )
        char_counter(answer, MAX_ANSWER_CHARS)
        return source, question, answer

    col_a, col_b = st.columns(2)
    with col_a:
        answer_a = st.text_area(
            "Answer A",
            placeholder="First model response...",
            height=160,
            max_chars=MAX_ANSWER_CHARS,
            key="hh_input_answer_a",
        )
        char_counter(answer_a, MAX_ANSWER_CHARS)
    with col_b:
        answer_b = st.text_area(
            "Answer B",
            placeholder="Second model response...",
            height=160,
            max_chars=MAX_ANSWER_CHARS,
            key="hh_input_answer_b",
        )
        char_counter(answer_b, MAX_ANSWER_CHARS)
    st.session_state["hh_answer_b"] = answer_b
    return source, question, answer_a
