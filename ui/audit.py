"""Audit page UI for Hallucination Hunter."""

from __future__ import annotations

from typing import Any

import streamlit as st

from hallucination_hunter.bengali import BengaliReport, check_answer
from hallucination_hunter.errors import (
    MAX_ANSWER_CHARS,
    MAX_QUESTION_CHARS,
    MAX_SOURCE_CHARS,
    HallucinationHunterError,
    make_error,
)
from hallucination_hunter.ingest import (
    MAX_BATCH_ROWS,
    MAX_PDF_BYTES,
    MAX_PDF_PAGES,
    MAX_TABLE_BYTES,
    BatchLayout,
    BatchRow,
    IngestError,
    PdfText,
    csv_safe,
    fetch_google_sheet,
    load_table,
    parse_batch,
    read_pdf,
    template_csv,
)
from hallucination_hunter.models import (
    AuditStatus,
)
from hallucination_hunter.pipeline import HallucinationHunter
from hallucination_hunter.providers import (
    PROVIDER_MODELS,
    PROVIDER_STATUS,
    SUPPORTED_PROVIDERS,
    create_provider,
)

_VERDICT_STYLES: dict[str, dict[str, str]] = {
    "ENTAIL": {"cls": "hh-verdict-supported", "icon": "v", "label": "SUPPORTED"},
    "CONTRADICT": {"cls": "hh-verdict-contradicted", "icon": "x", "label": "CONTRADICTED"},
    "NEUTRAL": {"cls": "hh-verdict-notfound", "icon": "?", "label": "NOT FOUND"},
}

_STATUS_STYLES: dict[str, dict[str, str]] = {
    "PASS": {"cls": "hh-status-pass", "label": "PASS"},
    "WARNING": {"cls": "hh-status-warn", "label": "WARNING"},
    "FAIL": {"cls": "hh-status-fail", "label": "FAIL"},
}

_TAXONOMY_COLORS: dict[str, str] = {
    "INTRINSIC": "#FF3D00",
    "EXTRINSIC": "#FF6D00",
    "LOGICAL": "#FF9100",
    "ENTITY": "#FFD600",
    "TEMPORAL": "#00BCD4",
    "NUMERIC": "#7C4DFF",
    "CITATION": "#00C853",
}


def _session_key(provider: str) -> str:
    return f"{provider}_key"


def _get_status_label(status: Any) -> str:
    if isinstance(status, AuditStatus):
        return status.name
    if hasattr(status, "name"):
        return str(status.name)
    return str(status).upper()


def _score_color_class(score: float) -> str:
    if score >= 0.85:
        return "hh-gauge-pass"
    if score >= 0.50:
        return "hh-gauge-warn"
    return "hh-gauge-fail"


def _safe_get(obj: Any, attr: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(attr, default)
    return getattr(obj, attr, default)


def _html_escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _render_char_counter(text: str, limit: int) -> None:
    used = len(text or "")
    pct = (used / limit) if limit else 0
    if pct >= 0.95:
        cls = "hh-counter-warn"
    elif pct >= 0.75:
        cls = "hh-counter-soft"
    else:
        cls = "hh-counter-ok"
    st.markdown(
        f"<div class='hh-char-counter {cls}'>"
        f"{used:,} / {limit:,} chars</div>",
        unsafe_allow_html=True,
    )


# ------------------------------------------------------------------ #
# SECTION A — Provider Setup                                          #
# ------------------------------------------------------------------ #

def _render_provider_setup() -> tuple[str | None, str | None, str | None]:
    st.markdown(
        "<div class='hh-section-head'>"
        "<span class='hh-section-num'>A</span>"
        "<span class='hh-section-title'>Provider Setup</span>"
        "<span class='hh-section-tag'>BYOK \xb7 session-only</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    if not SUPPORTED_PROVIDERS:
        st.error("No providers are registered. Check your providers package.")
        return None, None, None

    col_provider, col_model = st.columns([1, 1])

    with col_provider:
        provider = st.selectbox(
            "Provider",
            options=SUPPORTED_PROVIDERS,
            key="hh_provider_select",
            help="Choose which LLM provider to use for claim extraction and NLI.",
        )

    provider_status_raw = (
        PROVIDER_STATUS.get(provider, "available") if PROVIDER_STATUS else "available"
    )
    status_ok = str(provider_status_raw).lower() == "available"
    if not status_ok:
        st.warning(
            f"{provider} is currently unavailable (status: {provider_status_raw}). "
            "Pick a different provider above."
        )
        return provider, None, None

    available_models_dict = PROVIDER_MODELS.get(provider, {})
    model_ids = list(available_models_dict.keys())

    with col_model:
        if not model_ids:
            st.warning(f"No models registered for {provider}.")
            model = None
        else:
            model = st.selectbox(
                "Model",
                options=model_ids,
                format_func=lambda m: available_models_dict.get(m, m),
                key=f"hh_model_select_{provider}",
                help="Model used for claim extraction and NLI verification.",
            )

    apikey_widget_key = f"hh_apikey_input_{provider}"
    api_key = st.text_input(
        f"{provider} API Key",
        type="password",
        key=apikey_widget_key,
        placeholder="sk-..." if provider.lower() == "openai" else "Paste your API key",
        help=(
            "Stored in session state only. Never written to disk. "
            "Cleared when the tab closes."
        ),
    )

    if api_key:
        st.session_state[_session_key(provider)] = api_key
    else:
        st.session_state.pop(_session_key(provider), None)

    has_key = bool(api_key)
    if has_key and model:
        st.markdown(
            "<div class='hh-ready hh-ready-ok'>"
            "<span class='hh-ready-dot'></span>"
            f"<span>Ready \xb7 {provider} / {model}</span>"
            "</div>",
            unsafe_allow_html=True,
        )
    else:
        missing = []
        if not has_key:
            missing.append("API key")
        if not model:
            missing.append("model")
        missing_text = ", ".join(missing)
        st.markdown(
            "<div class='hh-ready hh-ready-pending'>"
            "<span class='hh-ready-dot'></span>"
            f"<span>Awaiting: {missing_text}</span>"
            "</div>",
            unsafe_allow_html=True,
        )

    return provider, model, api_key if api_key else None


# ------------------------------------------------------------------ #
# SECTION B — Audit Inputs                                            #
# ------------------------------------------------------------------ #

MODE_SINGLE = "Single"
MODE_AB = "A/B Comparison"
MODE_BATCH = "Batch"

CTX_PASTE = "Paste text"
CTX_PDF = "Upload PDF"

SRC_FILE = "Upload Excel / CSV"
SRC_SHEET = "Google Sheet link"

_LAYOUT_LABELS = {
    BatchLayout.CONTEXT_IN_FILE: "Context inside the file",
    BatchLayout.SHARED_CONTEXT: "One shared context (PDF or pasted)",
}


def _section_head(num: str, title: str, tag: str = "") -> None:
    tag_html = f"<span class='hh-section-tag'>{tag}</span>" if tag else ""
    st.markdown(
        "<div class='hh-section-head'>"
        f"<span class='hh-section-num'>{num}</span>"
        f"<span class='hh-section-title'>{title}</span>"
        f"{tag_html}</div>",
        unsafe_allow_html=True,
    )


def _notice(kind: str, text: str) -> None:
    """One-line inline notice. kind: ok | warn | fail | info."""
    st.markdown(
        f"<div class='hh-note hh-note-{kind}'>{text}</div>",
        unsafe_allow_html=True,
    )


@st.cache_data(show_spinner=False, max_entries=8)
def _cached_pdf(data: bytes) -> PdfText:
    return read_pdf(data)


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
        _render_char_counter(text, MAX_SOURCE_CHARS)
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
        _notice("fail", _html_escape(str(e)))
        return ""

    col_a, col_b, col_c = st.columns([1, 1, 2])
    with col_a:
        first = st.number_input("From page", 1, pdf.page_count, 1, key="hh_pdf_first")
    with col_b:
        last = st.number_input(
            "To page", 1, pdf.page_count, pdf.page_count, key="hh_pdf_last"
        )
    if last < first:
        _notice("warn", "'To page' must be after 'From page'.")
        return ""
    text = pdf.text(int(first), int(last))
    with col_c:
        st.markdown("<div style='height:1.9rem'></div>", unsafe_allow_html=True)
        _render_char_counter(text, MAX_SOURCE_CHARS)

    if len(text) > MAX_SOURCE_CHARS:
        _notice(
            "warn",
            f"Selected pages give {len(text):,} chars; limit is {MAX_SOURCE_CHARS:,}. "
            "Narrow the page range.",
        )
        return ""
    _notice("ok", f"{_html_escape(up.name)} · pages {first}–{last} of {pdf.page_count} loaded")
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
        )

    src = st.radio("Batch source", [SRC_FILE, SRC_SHEET], horizontal=True, key="hh_batch_src")
    rows: list[list[str]] | None = None
    try:
        if src == SRC_FILE:
            up = st.file_uploader("Batch file", type=["xlsx", "csv"], key="hh_batch_file")
            if up is not None:
                rows = load_table(up.getvalue(), up.name)
        else:
            url = st.text_input(
                "Google Sheet link",
                placeholder="https://docs.google.com/spreadsheets/d/…",
                key="hh_batch_url",
                help="Sharing must be 'Anyone with the link can view'. The tab in the link (gid) is used.",
            )
            if url:
                rows = _cached_sheet(url.strip())
        if rows is None:
            return None
        batch = parse_batch(rows, layout, shared_context=shared)
    except IngestError as e:
        _notice("fail", _html_escape(str(e)))
        return None

    good = sum(r.ok for r in batch)
    bad = len(batch) - good
    pairs = sum(bool(r.answer_b) for r in batch if r.ok)
    msg = f"{good} row(s) ready"
    if pairs:
        msg += f" · {pairs} with A/B"
    if bad:
        msg += f" · {bad} will be skipped"
    _notice("ok" if not bad else "warn", msg)

    if bad:
        items = "".join(
            f"<li><b>Row {r.row}</b> — {_html_escape('; '.join(r.problems))}</li>"
            for r in batch if not r.ok
        )
        st.markdown(f"<ul class='hh-problems'>{items}</ul>", unsafe_allow_html=True)
    return batch


@st.cache_data(show_spinner="Fetching sheet…", ttl=60, max_entries=4)
def _cached_sheet(url: str) -> list[list[str]]:
    return load_table(fetch_google_sheet(url), "sheet.csv")


_EXPECT_LANG = {"Auto": "auto", "Bengali only (বাংলা)": "bn", "English only": "en"}


def _render_input_fields() -> tuple[str, str, str]:
    _section_head("B", "Audit Inputs", "context · question · answer")

    mode = st.radio(
        "Mode",
        [MODE_SINGLE, MODE_AB, MODE_BATCH],
        horizontal=True,
        key="hh_mode",
        help="Single: one answer. A/B: two answers side by side. Batch: many rows from a file.",
    )
    st.selectbox(
        "Expected answer language",
        list(_EXPECT_LANG),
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
    _render_char_counter(question, MAX_QUESTION_CHARS)

    if mode == MODE_SINGLE:
        answer = st.text_area(
            f"LLM Answer (max {MAX_ANSWER_CHARS:,} chars)",
            placeholder="Paste the model's response here...",
            height=160,
            max_chars=MAX_ANSWER_CHARS,
            key="hh_input_answer",
        )
        _render_char_counter(answer, MAX_ANSWER_CHARS)
        return source, question, answer

    col_a, col_b = st.columns(2)
    with col_a:
        answer_a = st.text_area(
            "Answer A", placeholder="First model response...", height=160,
            max_chars=MAX_ANSWER_CHARS, key="hh_input_answer_a",
        )
        _render_char_counter(answer_a, MAX_ANSWER_CHARS)
    with col_b:
        answer_b = st.text_area(
            "Answer B", placeholder="Second model response...", height=160,
            max_chars=MAX_ANSWER_CHARS, key="hh_input_answer_b",
        )
        _render_char_counter(answer_b, MAX_ANSWER_CHARS)
    st.session_state["hh_answer_b"] = answer_b
    return source, question, answer_a


# ------------------------------------------------------------------ #
# SECTION C — Run Audit                                               #
# ------------------------------------------------------------------ #

_RESULT_KEYS = ("last_report", "last_report_pair", "last_error", "last_batch")


def _set_result(key: str, value: Any) -> None:
    for k in _RESULT_KEYS:
        st.session_state.pop(k, None)
    st.session_state[key] = value


def _as_detail(exc: Exception) -> Any:
    if isinstance(exc, HallucinationHunterError):
        return exc.detail
    return make_error(
        "HH-INTERNAL-001",
        context={"exc_type": type(exc).__name__, "underlying": str(exc)},
    )


def _render_execution(
    provider: str | None,
    model: str | None,
    api_key: str | None,
    source: str,
    question: str,
    answer: str,
) -> None:
    _section_head("C", "Run Audit")
    mode = st.session_state.get("hh_mode")
    batch: list[BatchRow] | None = st.session_state.get("hh_batch_rows")
    runnable = [r for r in (batch or []) if r.ok]

    label = f"Run Batch ({len(runnable)})" if mode == MODE_BATCH else "Run Audit"
    col_run, col_clear, _ = st.columns([1, 1, 3])
    with col_run:
        run_clicked = st.button(label, type="primary", width="stretch", key="hh_run_button")
    with col_clear:
        if st.button("Clear", width="stretch", key="hh_clear_button"):
            for k in _RESULT_KEYS:
                st.session_state.pop(k, None)
            st.rerun()

    if not run_clicked:
        return

    missing = [n for n, v in (("provider", provider), ("model", model), ("API key", api_key)) if not v]
    if missing:
        _notice("warn", f"Section A needs: {', '.join(missing)}.")
        return

    progress_slot = st.empty()
    bar = progress_slot.progress(0.0, text="Starting…")

    try:
        hunter = HallucinationHunter(
            provider=provider,
            model=model,
            _provider_instance=create_provider(provider, api_key, model),
        )
    except Exception as e:  # bad key format, missing SDK, etc.
        progress_slot.empty()
        _set_result("last_error", _as_detail(e))
        return

    if mode == MODE_BATCH:
        if not runnable:
            progress_slot.empty()
            _notice("warn", "No valid rows to run. Load a batch file above.")
            return
        _set_result("last_batch", _run_batch(hunter, runnable, bar))
        progress_slot.empty()
        return

    def _on_progress(msg: str) -> None:
        steps = {"extracting": 0.15, "verifying": 0.4, "classifying": 0.6, "calculating": 0.8}
        pct = next((v for k, v in steps.items() if k in msg.lower()), 0.1)
        bar.progress(pct, text=msg)

    try:
        if mode == MODE_AB:
            pair = hunter.audit_pair(
                source=source, question=question, answer_a=answer,
                answer_b=st.session_state.get("hh_answer_b", ""),
                progress_callback=_on_progress,
            )
            _set_result("last_report_pair", pair)
        else:
            _set_result(
                "last_report",
                hunter.audit(source=source, question=question, answer=answer,
                             progress_callback=_on_progress),
            )
    except Exception as e:
        _set_result("last_error", _as_detail(e))
    finally:
        progress_slot.empty()


_FATAL_CATEGORIES = {"AUTH"}


def _run_batch(hunter: HallucinationHunter, rows: list[BatchRow], bar: Any) -> list[dict]:
    """Audit rows one by one. Per-row failures are recorded, not raised.

    Stops early on auth errors: every remaining row would fail the same way.
    """
    jobs = [(r, "A", r.answer) for r in rows] + [(r, "B", r.answer_b) for r in rows if r.answer_b]
    jobs.sort(key=lambda j: (j[0].row, j[1]))
    by_row: dict[int, dict] = {}

    for i, (row, side, ans) in enumerate(jobs, 1):
        bar.progress((i - 1) / len(jobs), text=f"Row {row.row}{' · B' if side == 'B' else ''} ({i}/{len(jobs)})")
        entry = by_row.setdefault(row.row, {"row": row.row, "question": row.question})
        try:
            entry[side] = hunter.audit(source=row.source, question=row.question, answer=ans)
        except Exception as e:
            detail = _as_detail(e)
            entry[f"{side}_error"] = detail
            cat = _safe_get(detail, "category", "")
            if (cat.value if hasattr(cat, "value") else str(cat)) in _FATAL_CATEGORIES:
                entry["fatal"] = True
                break
    for row in rows:  # rows never reached because of a fatal error
        by_row.setdefault(row.row, {"row": row.row, "question": row.question, "skipped": True})
    bar.progress(1.0, text="Done.")
    return [by_row[k] for k in sorted(by_row)]


# ------------------------------------------------------------------ #
# RENDERING — compact report                                          #
# ------------------------------------------------------------------ #

def _verdict_of(claim: Any) -> str:
    v = _safe_get(claim, "verdict", "NEUTRAL")
    return v.value if hasattr(v, "value") else str(v).upper()


def _render_summary_strip(report: Any) -> None:
    score = float(_safe_get(report, "faithfulness_score", 0.0) or 0.0)
    status = _get_status_label(_safe_get(report, "status", "WARNING"))
    style = _STATUS_STYLES.get(status, _STATUS_STYLES["WARNING"])
    claims = _safe_get(report, "claims", []) or []
    verdicts = [_verdict_of(c) for c in claims]
    pct = max(0.0, min(1.0, score)) * 100
    color = _score_color_class(score)

    counts = "".join(
        f"<span class='hh-mini {_VERDICT_STYLES[k]['cls']}'>"
        f"{verdicts.count(k)} {_VERDICT_STYLES[k]['label'].lower()}</span>"
        for k in ("ENTAIL", "CONTRADICT", "NEUTRAL")
    )
    rel = _safe_get(report, "answer_relevancy_score", None)
    rel_html = (
        f"<span class='hh-strip-sub'>relevance {float(rel):.2f}</span>" if rel is not None else ""
    )

    st.markdown(
        "<div class='hh-strip'>"
        f"<div class='hh-strip-score {color}'>{score:.2f}</div>"
        "<div class='hh-strip-mid'>"
        f"<div class='hh-strip-top'><span class='hh-status-badge {style['cls']}'>{style['label']}</span>"
        f"<span class='hh-strip-sub'>faithfulness</span>{rel_html}</div>"
        f"<div class='hh-strip-bar'><div class='hh-gauge-fill {color}' style='width:{pct:.1f}%'></div>"
        "<i style='left:50%'></i><i style='left:85%'></i></div>"
        f"<div class='hh-strip-counts'>{counts}</div>"
        "</div></div>",
        unsafe_allow_html=True,
    )


def _render_taxonomy_chips(report: Any) -> None:
    summary = report.hallucination_summary() if hasattr(report, "hallucination_summary") else {}
    found = [(ht, len(v)) for ht, v in summary.items() if v]
    if not found:
        return
    chips = "".join(
        f"<span class='hh-tag-chip' style='background:{_TAXONOMY_COLORS.get(ht.value, '#9AA0AC')}22;"
        f"color:{_TAXONOMY_COLORS.get(ht.value, '#9AA0AC')};"
        f"border:1px solid {_TAXONOMY_COLORS.get(ht.value, '#9AA0AC')}55'>{ht.value} ×{n}</span>"
        for ht, n in found
    )
    st.markdown(
        f"<div class='hh-tax-line'><span class='hh-strip-sub'>Hallucination types</span>{chips}</div>",
        unsafe_allow_html=True,
    )


def _claim_row_html(claim: Any, idx: int) -> str:
    text = _safe_get(claim, "claim", "") or ""
    verdict = _verdict_of(claim)
    style = _VERDICT_STYLES.get(verdict, _VERDICT_STYLES["NEUTRAL"])
    score = float(_safe_get(claim, "score", 0.0) or 0.0)
    evidence = _safe_get(claim, "source_evidence", "") or ""

    tags = ""
    expl = ""
    for tag in _safe_get(claim, "hallucination_tags", []) or []:
        t = _safe_get(tag, "type", None)
        if t is None:
            continue
        tv = t.value if hasattr(t, "value") else str(t).upper()
        c = _TAXONOMY_COLORS.get(tv, "#9AA0AC")
        tags += f"<span class='hh-tag-chip' style='color:{c};border:1px solid {c}55'>{tv}</span>"
        e = _safe_get(tag, "explanation", "")
        if e:
            expl += f"<div class='hh-claim-why'>{_html_escape(e)}</div>"

    ev = (
        f"<blockquote class='hh-evidence-quote'>{_html_escape(evidence)}</blockquote>"
        if evidence else "<div class='hh-claim-why'>No matching evidence in source.</div>"
    )
    return (
        f"<details class='hh-claim-row'>"
        f"<summary><span class='hh-claim-n'>{idx + 1}</span>"
        f"<span class='hh-verdict-badge {style['cls']}'>{style['label']}</span>"
        f"<span class='hh-claim-t'>{_html_escape(text)}</span>{tags}"
        f"<span class='hh-claim-s'>{score:.2f}</span></summary>"
        f"<div class='hh-claim-body'>{expl}{ev}</div>"
        f"</details>"
    )


def _lang_check(report: Any) -> BengaliReport:
    expected = _EXPECT_LANG.get(st.session_state.get("hh_expect_lang", "Auto"), "auto")
    return check_answer(
        _safe_get(report, "answer", "") or "", expected, _safe_get(report, "source", "") or ""
    )


def _render_bengali_panel(bn: BengaliReport) -> None:
    reg = {"sadhu": "সাধু (Sadhu)", "cholito": "চলিত (Cholito)", "mixed": "Mixed", "none": "-"}
    lang = {"bn": "বাংলা", "en": "English", "mixed": "Mixed", "unknown": "-"}
    facts = (
        f"<span class='hh-strip-sub'>Language</span> <b>{lang[bn.language.value]}</b> "
        f"({bn.bengali_ratio:.0%} Bengali)"
        f"<span class='hh-dot'>·</span><span class='hh-strip-sub'>Register</span> "
        f"<b>{reg[bn.register.value]}</b>"
    )
    if bn.acronyms:
        facts += (
            "<span class='hh-dot'>·</span><span class='hh-strip-sub'>Acronyms allowed</span> "
            + _html_escape(", ".join(bn.acronyms[:5]))
        )
    if bn.passed:
        body = "<div class='hh-bn-ok'>No language issues.</div>"
        cls = "hh-bn-pass"
    else:
        body = "".join(f"<div class='hh-bn-flag'>{_html_escape(f)}</div>" for f in bn.flags)
        cls = "hh-bn-fail"
    st.markdown(
        f"<div class='hh-bn {cls}'><div class='hh-bn-head'>"
        f"<span class='hh-bn-title'>বাংলা checks</span>{facts}</div>{body}</div>",
        unsafe_allow_html=True,
    )


def _render_single_report(report: Any) -> None:
    _render_summary_strip(report)
    _render_taxonomy_chips(report)
    bn = _lang_check(report)
    if bn.relevant:
        _render_bengali_panel(bn)
    claims = _safe_get(report, "claims", []) or []
    if not claims:
        _notice("info", "No claims were extracted from the answer.")
        return
    # Problems first, supported last: reviewers care about drift.
    order = {"CONTRADICT": 0, "NEUTRAL": 1, "ENTAIL": 2}
    ranked = sorted(enumerate(claims), key=lambda p: order.get(_verdict_of(p[1]), 1))
    rows = "".join(_claim_row_html(c, i) for i, c in ranked)
    st.markdown(
        f"<div class='hh-claims'><div class='hh-claims-head'>Claims · click to see evidence</div>{rows}</div>",
        unsafe_allow_html=True,
    )


def _error_parts(detail: Any) -> tuple[str, str, str, bool]:
    code = _safe_get(detail, "code", "HH-INTERNAL-001")
    message = _safe_get(detail, "message", "Unknown error.")
    suggestion = _safe_get(detail, "suggestion", "")
    retry = bool(_safe_get(detail, "retry_safe", False))
    return code, message, suggestion, retry


def _render_error(detail: Any) -> None:
    code, message, suggestion, retry = _error_parts(detail)
    ctx = _safe_get(detail, "context", {}) or {}
    tech = ""
    if ctx:
        lines = "".join(
            f"<div><b>{_html_escape(k)}</b>: {_html_escape(str(v)[:300])}</div>"
            for k, v in ctx.items()
        )
        tech = f"<details class='hh-err-tech'><summary>Technical details</summary>{lines}</details>"
    retry_txt = "Safe to retry." if retry else ""
    st.markdown(
        "<div class='hh-err'>"
        f"<div class='hh-err-top'><span class='hh-err-icon'>!</span>"
        f"<span class='hh-err-msg'>{_html_escape(message)}</span>"
        f"<span class='hh-err-code'>{_html_escape(code)}</span></div>"
        f"<div class='hh-err-fix'>{_html_escape(suggestion)} {retry_txt}</div>"
        f"{tech}</div>",
        unsafe_allow_html=True,
    )


# ------------------------------------------------------------------ #
# RENDERING — batch                                                   #
# ------------------------------------------------------------------ #

def _score_or_none(rep: Any) -> float | None:
    return None if rep is None else float(_safe_get(rep, "faithfulness_score", 0.0) or 0.0)


def _batch_table(results: list[dict]) -> list[dict]:
    table = []
    for r in results:
        a, b = r.get("A"), r.get("B")
        row = {
            "Row": r["row"],
            "Prompt": (r["question"][:70] + "…") if len(r["question"]) > 70 else r["question"],
            "Score": _score_or_none(a),
            "Status": _get_status_label(a.status) if a else ("SKIPPED" if r.get("skipped") else "ERROR"),
            "Claims": a.total_claims if a else None,
            "Contradicted": a.contradicted_claims if a else None,
            "Not found": a.ungrounded_claims if a else None,
        }
        if "B" in r or "B_error" in r:
            row["Score B"] = _score_or_none(b)
            sa, sb = row["Score"], row["Score B"]
            row["Winner"] = (
                "-" if sa is None or sb is None else "A" if sa > sb else "B" if sb > sa else "Tie"
            )
        errs = [_safe_get(r.get(k), "code", "") for k in ("A_error", "B_error") if r.get(k)]
        if a is not None:
            bn = _lang_check(a)
            if bn.relevant:
                row["Language"] = "OK" if bn.passed else f"{len(bn.flags)} issue(s)"
        row["Error"] = ", ".join(errs)
        table.append(row)
    return table


def _render_batch_results(results: list[dict]) -> None:
    import pandas as pd

    _section_head("D", "Batch Report")
    table = _batch_table(results)
    scores = [t["Score"] for t in table if t["Score"] is not None]
    statuses = [t["Status"] for t in table]
    avg = sum(scores) / len(scores) if scores else 0.0

    tiles = [
        ("Rows", str(len(table)), ""),
        ("Avg score", f"{avg:.2f}", _score_color_class(avg) if scores else ""),
        ("Pass", str(statuses.count("PASS")), "hh-gauge-pass"),
        ("Warning", str(statuses.count("WARNING")), "hh-gauge-warn"),
        ("Fail", str(statuses.count("FAIL")), "hh-gauge-fail"),
        ("Errors", str(statuses.count("ERROR") + statuses.count("SKIPPED")),
         "hh-gauge-fail" if {"ERROR", "SKIPPED"} & set(statuses) else ""),
    ]
    st.markdown(
        "<div class='hh-tiles'>" + "".join(
            f"<div class='hh-tile'><div class='hh-tile-v {c}'>{v}</div><div class='hh-tile-k'>{k}</div></div>"
            for k, v, c in tiles
        ) + "</div>",
        unsafe_allow_html=True,
    )

    if any(r.get("fatal") for r in results):
        _notice("fail", "Batch stopped early: the API key was rejected. Fix it in Section A and rerun.")

    df = pd.DataFrame(table)
    if "Language" in df:  # keep Error as the last column
        df = df[[c for c in df.columns if c != "Error"] + ["Error"]]
    for col in ("Score B", "Winner", "Language", "Error"):
        if col in df:
            df[col] = df[col].astype(object).where(df[col].notna(), "")
    st.dataframe(
        df,
        hide_index=True,
        width="stretch",
        column_config={
            "Score": st.column_config.NumberColumn("Score", format="%.2f"),

        },
    )
    export = df.map(csv_safe) if hasattr(df, "map") else df.applymap(csv_safe)
    st.download_button(
        "Download CSV",
        data=export.to_csv(index=False).encode("utf-8-sig"),
        file_name="hallucination_hunter_batch.csv",
        mime="text/csv",
        key="hh_batch_dl",
    )

    st.markdown("<div class='hh-sub'>Row detail</div>", unsafe_allow_html=True)
    pick = st.selectbox(
        "Row", [r["row"] for r in results],
        format_func=lambda n: f"Row {n}", key="hh_batch_pick", label_visibility="collapsed",
    )
    entry = next(r for r in results if r["row"] == pick)
    sides = [s for s in ("A", "B") if s in entry or f"{s}_error" in entry] or ["A"]
    cols = st.columns(len(sides))
    for col, side in zip(cols, sides, strict=True):
        with col:
            if len(sides) > 1:
                st.markdown(f"<div class='hh-ab-report-label'>Answer {side}</div>", unsafe_allow_html=True)
            if entry.get(side) is not None:
                _render_single_report(entry[side])
            elif entry.get("skipped"):
                _notice("info", "Not run: the batch stopped before this row.")
            else:
                _render_error(entry[f"{side}_error"])


# ------------------------------------------------------------------ #
# SECTION D — Results                                                 #
# ------------------------------------------------------------------ #

def _render_results() -> None:
    error = st.session_state.get("last_error")
    if error is not None:
        _section_head("D", "Audit Failed")
        _render_error(error)
        return

    batch = st.session_state.get("last_batch")
    if batch is not None:
        _render_batch_results(batch)
        return

    pair = st.session_state.get("last_report_pair")
    if pair is not None:
        report_a, report_b = pair
        _section_head("D", "A/B Comparison Report")
        sa = float(_safe_get(report_a, "faithfulness_score", 0.0) or 0.0)
        sb = float(_safe_get(report_b, "faithfulness_score", 0.0) or 0.0)
        if sa > sb:
            cls, txt = "hh-ab-winner-a", f"Answer A wins ({sa:.2f} vs {sb:.2f})"
        elif sb > sa:
            cls, txt = "hh-ab-winner-b", f"Answer B wins ({sb:.2f} vs {sa:.2f})"
        else:
            cls, txt = "hh-ab-winner-tie", f"Tie ({sa:.2f} each)"
        st.markdown(f"<div class='hh-ab-verdict {cls}'>{txt}</div>", unsafe_allow_html=True)
        col_a, col_b = st.columns(2)
        for col, label, rep in ((col_a, "A", report_a), (col_b, "B", report_b)):
            with col:
                st.markdown(f"<div class='hh-ab-report-label'>Answer {label}</div>", unsafe_allow_html=True)
                _render_single_report(rep)
        return

    report = st.session_state.get("last_report")
    if report is not None:
        _section_head("D", "Audit Report")
        _render_single_report(report)


# ------------------------------------------------------------------ #
# PUBLIC ENTRY POINT                                                  #
# ------------------------------------------------------------------ #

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
    provider, model, api_key = _render_provider_setup()
    st.markdown("<div class='hh-section-gap'></div>", unsafe_allow_html=True)
    source, question, answer = _render_input_fields()
    st.markdown("<div class='hh-section-gap'></div>", unsafe_allow_html=True)
    _render_execution(provider, model, api_key, source, question, answer)
    st.markdown("<div class='hh-section-gap'></div>", unsafe_allow_html=True)
    _render_results()
