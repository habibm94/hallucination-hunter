"""Shared UI building blocks: styles maps, small widgets, session helpers."""

from __future__ import annotations

import functools
import html
from typing import Any

import streamlit as st

from hallucination_hunter.models import PASS_THRESHOLD, WARNING_THRESHOLD, AuditStatus

MODE_SINGLE = "Single"
MODE_AB = "A/B Comparison"
MODE_BATCH = "Batch"

EXPECT_LANG = {"Auto": "auto", "Bengali only (বাংলা)": "bn", "English only": "en"}

RESULT_KEYS = ("last_report", "last_report_pair", "last_error", "last_batch")

VERDICT_STYLES: dict[str, dict[str, str]] = {
    "ENTAIL": {"cls": "hh-verdict-supported", "icon": "v", "label": "SUPPORTED"},
    "CONTRADICT": {"cls": "hh-verdict-contradicted", "icon": "x", "label": "CONTRADICTED"},
    "NEUTRAL": {"cls": "hh-verdict-notfound", "icon": "?", "label": "NOT FOUND"},
}

STATUS_STYLES: dict[str, dict[str, str]] = {
    "PASS": {"cls": "hh-status-pass", "label": "PASS"},
    "WARNING": {"cls": "hh-status-warn", "label": "WARNING"},
    "FAIL": {"cls": "hh-status-fail", "label": "FAIL"},
}

TAXONOMY_COLORS: dict[str, str] = {
    "INTRINSIC": "#FF3D00",
    "EXTRINSIC": "#FF6D00",
    "LOGICAL": "#FF9100",
    "ENTITY": "#FFD600",
    "TEMPORAL": "#00BCD4",
    "NUMERIC": "#7C4DFF",
    "CITATION": "#00C853",
}


def status_label(status: Any) -> str:
    if isinstance(status, AuditStatus):
        return status.name
    if hasattr(status, "name"):
        return str(status.name)
    return str(status).upper()


def score_class(score: float) -> str:
    if score >= PASS_THRESHOLD:
        return "hh-gauge-pass"
    if score >= WARNING_THRESHOLD:
        return "hh-gauge-warn"
    return "hh-gauge-fail"


def safe_get(obj: Any, attr: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(attr, default)
    return getattr(obj, attr, default)


def esc(text: Any) -> str:
    """HTML-escape any value for use inside unsafe_allow_html markup."""
    return html.escape(str(text), quote=True)


def char_counter(text: str, limit: int) -> None:
    used = len(text or "")
    pct = (used / limit) if limit else 0
    if pct >= 0.95:
        cls = "hh-counter-warn"
    elif pct >= 0.75:
        cls = "hh-counter-soft"
    else:
        cls = "hh-counter-ok"
    st.markdown(
        f"<div class='hh-char-counter {cls}'>{used:,} / {limit:,} chars</div>",
        unsafe_allow_html=True,
    )


def section_head(num: str, title: str, tag: str = "") -> None:
    tag_html = f"<span class='hh-section-tag'>{tag}</span>" if tag else ""
    st.markdown(
        "<div class='hh-section-head'>"
        f"<span class='hh-section-num'>{num}</span>"
        f"<span class='hh-section-title'>{title}</span>"
        f"{tag_html}</div>",
        unsafe_allow_html=True,
    )


def notice(kind: str, text: str) -> None:
    """One-line inline notice. kind: ok | warn | fail | info."""
    st.markdown(
        f"<div class='hh-note hh-note-{kind}'>{text}</div>",
        unsafe_allow_html=True,
    )


def set_result(key: str, value: Any) -> None:
    for k in RESULT_KEYS:
        st.session_state.pop(k, None)
    st.session_state[key] = value


_DOWNLOADS = (
    ("json", "JSON", "Full data for engineers, scripts and CI."),
    ("xlsx", "Excel", "Summary, rows, every claim with evidence. Sort and filter."),
    ("html", "Report (PDF)", "Readable report. Open it, press Ctrl+P, choose Save as PDF."),
)


def render_downloads(result: Any, key: str) -> None:
    """JSON, Excel and HTML-report buttons for any audit result.

    Files are built only when a button is clicked (lazy), and clicking does
    not rerun the page, so large batches stay fast to browse.
    """
    from hallucination_hunter.exports import EXPORTERS, MIME, ExportMeta

    meta = st.session_state.get("last_meta") or ExportMeta()
    cols = st.columns([1, 1, 1.3, 2.7])
    for col, (ext, label, tip) in zip(cols, _DOWNLOADS, strict=False):
        with col:
            st.download_button(
                f"⤓ {label}",
                data=functools.partial(EXPORTERS[ext], result, meta),
                file_name=f"hallucination_hunter_{key}.{ext}",
                mime=MIME[ext],
                key=f"hh_dl_{key}_{ext}",
                help=tip,
                on_click="ignore",
                width="stretch",
            )


# ------------------------------------------------------------------ #
# Robustness helpers                                                   #
# ------------------------------------------------------------------ #


def guard(label: str, fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Run one page section; if it fails, show a small error and keep the page alive.

    With many features on one page, a bug in one chart or export must never
    blank the whole report.
    """
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - last-resort boundary for UI sections
        notice(
            "fail",
            f"{esc(label)} could not be shown ({esc(type(exc).__name__)}). "
            "The rest of the report is unaffected. Please report this if it repeats.",
        )
        return None


def session_cache(namespace: str, key: str, compute: Any, max_entries: int = 4) -> Any:
    """Per-browser-session memo. Unlike st.cache_data it is never shared between
    visitors, so uploaded documents stay private to the session that sent them."""
    store: dict[str, Any] = st.session_state.setdefault(f"_cache_{namespace}", {})
    if key not in store:
        if len(store) >= max_entries:
            store.pop(next(iter(store)))
        store[key] = compute()
    return store[key]
