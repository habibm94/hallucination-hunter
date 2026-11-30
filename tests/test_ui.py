"""Headless UI tests with Streamlit's AppTest. No network, no real API key.

The pipeline is replaced by a fake that marks any answer containing "1901"
as a contradiction, so every UI path (single, A/B, batch, errors, examples,
Bengali panel) can be driven end to end.
"""

from __future__ import annotations

from pathlib import Path

import pytest

st_testing = pytest.importorskip("streamlit.testing.v1")

from hallucination_hunter.batch import run_batch  # noqa: E402
from hallucination_hunter.errors import AuthError, make_error  # noqa: E402
from hallucination_hunter.ingest import BatchLayout, load_table, parse_batch  # noqa: E402
from hallucination_hunter.models import (  # noqa: E402
    AuditReport,
    AuditStatus,
    ClaimResult,
    HallucinationTag,
    HallucinationType,
    Verdict,
)

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def fake_report(source: str, question: str, answer: str) -> AuditReport:
    bad = "1901" in answer or "৪৫" in answer
    claim = ClaimResult(
        claim=answer[:80],
        verdict=Verdict.CONTRADICT if bad else Verdict.ENTAIL,
        score=0.0 if bad else 1.0,
        source_evidence=source[:60],
        hallucination_tags=[
            HallucinationTag(type=HallucinationType.TEMPORAL, explanation="wrong year")
        ]
        if bad
        else [],
    )
    unverified = ClaimResult(claim="extra", verdict=Verdict.NEUTRAL, score=0.5, verified=False)
    claims = [claim, unverified] if "UNVERIFIED" in answer else [claim]
    score = sum(c.score for c in claims) / len(claims)
    return AuditReport(
        source=source,
        question=question,
        answer=answer,
        claims=claims,
        faithfulness_score=score,
        answer_relevance_score=0.8,
        context_relevance_score=0.9,
        status=AuditStatus.FAIL if bad else AuditStatus.PASS,
    )


class FakeHunter:
    model_name = "fake"

    def __init__(self, **kwargs):
        pass

    def audit(self, source, question, answer, progress_callback=None):
        if "AUTHFAIL" in answer:
            raise AuthError(make_error("HH-AUTH-001", context={"provider": "fake"}))
        return fake_report(source, question, answer)

    def audit_pair(self, source, question, answer_a, answer_b, progress_callback=None):
        return self.audit(source, question, answer_a), self.audit(source, question, answer_b)


@pytest.fixture
def app(monkeypatch):
    import ui.audit

    monkeypatch.setattr(ui.audit, "HallucinationHunter", FakeHunter)
    at = st_testing.AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    return at


def _ready(at):
    prov = at.selectbox(key="hh_provider_select")
    prov.set_value(prov.value or prov.options[0]).run()
    at.text_input(key=f"hh_apikey_input_{at.selectbox(key='hh_provider_select').value}").input(
        "k"
    ).run()
    return at


def _html(at) -> str:
    return " ".join(m.value for m in at.markdown)


def test_run_disabled_until_key_entered(app):
    assert app.button(key="hh_run_button").disabled
    assert "Section A needs" in _html(app)
    _ready(app)
    assert not app.button(key="hh_run_button").disabled


def test_single_example_report(app):
    _ready(app)
    app.button(key="hh_ex_en").click().run()
    assert app.text_area(key="hh_input_answer").value.startswith(
        "The Eiffel Tower was completed in 1901"
    )
    app.button(key="hh_run_button").click().run()
    html = _html(app)
    assert not app.exception
    for part in ("hh-strip", "CONTRADICTED", "TEMPORAL", "answer relevance", "0.80"):
        assert part in html, part


def test_bengali_example_shows_language_panel(app):
    _ready(app)
    app.button(key="hh_ex_bn").click().run()
    app.button(key="hh_run_button").click().run()
    html = _html(app)
    assert "বাংলা checks" in html and "Code-switching" in html


def test_unverified_claims_warned(app):
    _ready(app)
    app.text_area(key="hh_input_source").input("The tower was built in 1889.").run()
    app.text_area(key="hh_input_question").input("When?").run()
    app.text_area(key="hh_input_answer").input("Built in 1889. UNVERIFIED").run()
    app.button(key="hh_run_button").click().run()
    html = _html(app)
    assert "could not be checked" in html and "hh-unchecked" in html


def test_auth_error_is_compact_card(app):
    _ready(app)
    app.text_area(key="hh_input_source").input("The tower was built in 1889.").run()
    app.text_area(key="hh_input_question").input("When?").run()
    app.text_area(key="hh_input_answer").input("AUTHFAIL").run()
    app.button(key="hh_run_button").click().run()
    html = _html(app)
    assert "hh-err" in html and "HH-AUTH-001" in html and "Traceback" not in html


def test_ab_mode_declares_winner(app):
    _ready(app)
    app.radio(key="hh_mode").set_value("A/B Comparison").run()
    app.text_area(key="hh_input_source").input("The tower was built in 1889.").run()
    app.text_area(key="hh_input_question").input("When?").run()
    app.text_area(key="hh_input_answer_a").input("Built in 1889.").run()
    app.text_area(key="hh_input_answer_b").input("Built in 1901.").run()
    app.button(key="hh_run_button").click().run()
    assert "Answer A wins" in _html(app)


def test_batch_mode_without_file_is_blocked(app):
    _ready(app)
    app.radio(key="hh_mode").set_value("Batch").run()
    assert app.button(key="hh_run_button").disabled
    html = _html(app)
    assert "hh-format" in html and "Load a batch file" in html


def test_batch_report_renders(app):
    csv = (
        b"Context,Prompt,Response,Response B\n"
        b"Tower 1889.,When?,Built in 1889.,Built in 1901.\n"
        b"Ctx,,no prompt,\n"
        b"Tower 1889.,When?,AUTHFAIL,\n"
        b"Tower 1889.,When?,never reached,\n"
    )
    rows = parse_batch(load_table(csv, "b.csv"), BatchLayout.CONTEXT_IN_FILE)
    app.session_state["last_batch"] = run_batch(FakeHunter(), rows)
    app.run()
    assert not app.exception, app.exception
    html = _html(app)
    assert "Batch Report" in html and "stopped early" in html
    df = app.dataframe[0].value
    assert list(df["Status"]) == ["PASS", "SKIPPED", "ERROR", "SKIPPED"]
    assert df.loc[0, "Winner"] == "A" and df.loc[1, "Score"] == ""
    app.selectbox(key="hh_batch_pick").set_value(3).run()
    assert "Prompt is empty" in _html(app)


def test_batch_table_is_arrow_serialisable():
    """Streamlit sends tables to the browser as Arrow; mixed number/blank cells used to fail."""
    pa = pytest.importorskip("pyarrow")
    from ui.batch_view import batch_table

    rows = parse_batch(
        load_table(
            b"Context,Prompt,Response,Response B\ns,q,ok,1901\ns,q,AUTHFAIL,\ns,q,x,\n", "b.csv"
        ),
        BatchLayout.CONTEXT_IN_FILE,
    )
    df = batch_table(run_batch(FakeHunter(), rows))
    pa.Table.from_pandas(df)  # raises ArrowInvalid on mixed-type columns
    assert list(df["Score"]) == ["1.00", "", ""] and list(df["Score B"]) == ["0.00", "", ""]


class TestStylesheet:
    """Guards for CSS bugs that broke the UI before."""

    CSS = (Path(__file__).resolve().parents[1] / "ui" / "styles.css").read_text(encoding="utf-8")

    def test_icons_keep_their_icon_font(self):
        # Without this, icons render as words like "upload" / "visibility".
        assert '[data-testid="stIconMaterial"]' in self.CSS
        assert '"Material Symbols Rounded" !important' in self.CSS

    def test_sidebar_toggle_not_hidden(self):
        import re

        hidden = re.search(r'stSidebarCollapseButton"\]\s*\{\s*display:\s*none', self.CSS)
        assert hidden is None, "users (esp. on phones) must be able to close the sidebar"

    def test_button_rules_reach_buttons_with_tooltips(self):
        assert ".stButton > button" not in self.CSS  # misses tooltip-wrapped buttons

    def test_has_phone_layout(self):
        assert "@media (max-width: 640px)" in self.CSS


def test_sidebar_collapses_on_phones():
    src = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    assert 'initial_sidebar_state="auto"' in src


def _downloads(at) -> list[str]:
    return [d.proto.label for d in at.get("download_button")]


def test_single_report_has_three_downloads(app):
    _ready(app)
    app.button(key="hh_ex_en").click().run()
    app.button(key="hh_run_button").click().run()
    labels = _downloads(app)
    assert any("JSON" in x for x in labels) and any("Excel" in x for x in labels)
    assert any("PDF" in x for x in labels)


def test_batch_analytics_tabs_and_downloads(app):
    csv = (
        b"Context,Prompt,Response,Response B,Category,Expected\n"
        b"Tower 1889.,When?,Built in 1889.,Built in 1901.,landmarks,PASS\n"
        b"Tower 1889.,When?,Built in 1901.,Built in 1889.,history,FAIL\n"
        b"Tower 1889.,Height?,330 m.,Built in 1901.,history,PASS\n"
    )
    rows = parse_batch(load_table(csv, "b.csv"), BatchLayout.CONTEXT_IN_FILE)
    app.session_state["last_batch"] = run_batch(FakeHunter(), rows)
    app.run()
    assert not app.exception, app.exception
    tabs = [t.label for t in app.tabs]
    assert tabs == ["Overview", "Failures", "Categories", "A/B", "Judge vs human", "Rows"]
    html = _html(app)
    assert "Key findings" in html and "answers passed" in html
    assert len(_downloads(app)) == 3
