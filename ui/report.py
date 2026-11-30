"""Rendering of a single audit report and of errors."""

from __future__ import annotations

from typing import Any

import streamlit as st

from hallucination_hunter.bengali import BengaliReport, check_answer
from hallucination_hunter.models import PASS_THRESHOLD, WARNING_THRESHOLD
from ui.components import (
    EXPECT_LANG,
    STATUS_STYLES,
    TAXONOMY_COLORS,
    VERDICT_STYLES,
    esc,
    notice,
    safe_get,
    score_class,
    status_label,
)


def _verdict_of(claim: Any) -> str:
    v = safe_get(claim, "verdict", "NEUTRAL")
    return v.value if hasattr(v, "value") else str(v).upper()


def _render_summary_strip(report: Any) -> None:
    score = float(safe_get(report, "faithfulness_score", 0.0) or 0.0)
    status = status_label(safe_get(report, "status", "WARNING"))
    style = STATUS_STYLES.get(status, STATUS_STYLES["WARNING"])
    claims = safe_get(report, "claims", []) or []
    verdicts = [_verdict_of(c) for c in claims]
    pct = max(0.0, min(1.0, score)) * 100
    color = score_class(score)

    counts = "".join(
        f"<span class='hh-mini {VERDICT_STYLES[k]['cls']}'>"
        f"{verdicts.count(k)} {VERDICT_STYLES[k]['label'].lower()}</span>"
        for k in ("ENTAIL", "CONTRADICT", "NEUTRAL")
    )
    rel_html = ""
    for label, attr in (
        ("answer relevance", "answer_relevance_score"),
        ("context relevance", "context_relevance_score"),
    ):
        val = safe_get(report, attr, None)
        if val is not None:
            rel_html += f"<span class='hh-strip-sub'>· {label} <b>{float(val):.2f}</b></span>"

    st.markdown(
        "<div class='hh-strip'>"
        f"<div class='hh-strip-score {color}'>{score:.2f}</div>"
        "<div class='hh-strip-mid'>"
        f"<div class='hh-strip-top'><span class='hh-status-badge {style['cls']}'>{style['label']}</span>"
        f"<span class='hh-strip-sub'>faithfulness</span>{rel_html}</div>"
        f"<div class='hh-strip-bar'><div class='hh-gauge-fill {color}' style='width:{pct:.1f}%'></div>"
        f"<i style='left:{WARNING_THRESHOLD:.0%}'></i><i style='left:{PASS_THRESHOLD:.0%}'></i></div>"
        f"<div class='hh-strip-counts'>{counts}</div>"
        "</div></div>",
        unsafe_allow_html=True,
    )


def _render_unverified(report: Any) -> None:
    n = sum(1 for c in safe_get(report, "claims", []) or [] if not safe_get(c, "verified", True))
    if n:
        notice(
            "warn",
            f"{n} claim(s) could not be checked: the judge model returned an unreadable "
            "answer. They count as NOT FOUND, so the score may be too low. Re-run to retry.",
        )


def _render_taxonomy_chips(report: Any) -> None:
    summary = report.hallucination_summary() if hasattr(report, "hallucination_summary") else {}
    found = [(ht, len(v)) for ht, v in summary.items() if v]
    if not found:
        return
    chips = "".join(
        f"<span class='hh-tag-chip' style='background:{TAXONOMY_COLORS.get(ht.value, '#9AA0AC')}22;"
        f"color:{TAXONOMY_COLORS.get(ht.value, '#9AA0AC')};"
        f"border:1px solid {TAXONOMY_COLORS.get(ht.value, '#9AA0AC')}55'>{ht.value} ×{n}</span>"
        for ht, n in found
    )
    st.markdown(
        f"<div class='hh-tax-line'><span class='hh-strip-sub'>Hallucination types</span>{chips}</div>",
        unsafe_allow_html=True,
    )


def _claim_row_html(claim: Any, idx: int) -> str:
    text = safe_get(claim, "claim", "") or ""
    verdict = _verdict_of(claim)
    style = VERDICT_STYLES.get(verdict, VERDICT_STYLES["NEUTRAL"])
    score = float(safe_get(claim, "score", 0.0) or 0.0)
    evidence = safe_get(claim, "source_evidence", "") or ""

    tags = ""
    expl = ""
    for tag in safe_get(claim, "hallucination_tags", []) or []:
        t = safe_get(tag, "type", None)
        if t is None:
            continue
        tv = t.value if hasattr(t, "value") else str(t).upper()
        c = TAXONOMY_COLORS.get(tv, "#9AA0AC")
        tags += f"<span class='hh-tag-chip' style='color:{c};border:1px solid {c}55'>{tv}</span>"
        e = safe_get(tag, "explanation", "")
        if e:
            expl += f"<div class='hh-claim-why'>{esc(e)}</div>"

    if not safe_get(claim, "verified", True):
        tags += "<span class='hh-unchecked' title='The judge reply was unreadable'>unchecked</span>"
        ev = "<div class='hh-claim-why'>Not checked: the judge model's reply could not be read.</div>"
    elif evidence:
        ev = f"<blockquote class='hh-evidence-quote'>{esc(evidence)}</blockquote>"
    else:
        ev = "<div class='hh-claim-why'>No matching evidence in source.</div>"
    return (
        f"<details class='hh-claim-row'>"
        f"<summary><span class='hh-claim-n'>{idx + 1}</span>"
        f"<span class='hh-verdict-badge {style['cls']}'>{style['label']}</span>"
        f"<span class='hh-claim-t'>{esc(text)}</span>{tags}"
        f"<span class='hh-claim-s'>{score:.2f}</span></summary>"
        f"<div class='hh-claim-body'>{expl}{ev}</div>"
        f"</details>"
    )


def lang_check(report: Any) -> BengaliReport:
    expected = EXPECT_LANG.get(st.session_state.get("hh_expect_lang", "Auto"), "auto")
    return check_answer(
        safe_get(report, "answer", "") or "", expected, safe_get(report, "source", "") or ""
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
            + esc(", ".join(bn.acronyms[:5]))
        )
    if bn.passed:
        body = "<div class='hh-bn-ok'>No language issues.</div>"
        cls = "hh-bn-pass"
    else:
        body = "".join(f"<div class='hh-bn-flag'>{esc(f)}</div>" for f in bn.flags)
        cls = "hh-bn-fail"
    st.markdown(
        f"<div class='hh-bn {cls}'><div class='hh-bn-head'>"
        f"<span class='hh-bn-title'>বাংলা checks</span>{facts}</div>{body}</div>",
        unsafe_allow_html=True,
    )


def render_report(report: Any) -> None:
    _render_summary_strip(report)
    _render_unverified(report)
    _render_taxonomy_chips(report)
    bn = lang_check(report)
    if bn.relevant:
        _render_bengali_panel(bn)
    claims = safe_get(report, "claims", []) or []
    if not claims:
        notice("info", "No claims were extracted from the answer.")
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
    code = safe_get(detail, "code", "HH-INTERNAL-001")
    message = safe_get(detail, "message", "Unknown error.")
    suggestion = safe_get(detail, "suggestion", "")
    retry = bool(safe_get(detail, "retry_safe", False))
    return code, message, suggestion, retry


def render_error(detail: Any) -> None:
    code, message, suggestion, retry = _error_parts(detail)
    ctx = safe_get(detail, "context", {}) or {}
    tech = ""
    if ctx:
        lines = "".join(f"<div><b>{esc(k)}</b>: {esc(str(v)[:300])}</div>" for k, v in ctx.items())
        tech = f"<details class='hh-err-tech'><summary>Technical details</summary>{lines}</details>"
    retry_txt = "Safe to retry." if retry else ""
    st.markdown(
        "<div class='hh-err'>"
        f"<div class='hh-err-top'><span class='hh-err-icon'>!</span>"
        f"<span class='hh-err-msg'>{esc(message)}</span>"
        f"<span class='hh-err-code'>{esc(code)}</span></div>"
        f"<div class='hh-err-fix'>{esc(suggestion)} {retry_txt}</div>"
        f"{tech}</div>",
        unsafe_allow_html=True,
    )
