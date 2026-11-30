"""End-to-end UI flows: navigation, mode switching, demo batch, failure isolation.

These guard the promise that adding features never crashes the page:
every path a user can click through is exercised headlessly.
"""

from __future__ import annotations

import pytest

from hallucination_hunter.ingest import BatchLayout
from tests.test_ui import APP, FakeHunter, _html, _ready, st_testing


@pytest.fixture
def app(monkeypatch):
    import ui.audit

    monkeypatch.setattr(ui.audit, "HallucinationHunter", FakeHunter)
    at = st_testing.AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    return at


def _ok(at):
    assert not at.exception, at.exception
    return at


# ---------------------------------------------------------------- navigation


def test_guide_link_and_back(app):
    _ok(app.button(key="hh_open_guide").click().run())
    assert app.session_state["hh_nav_page"].endswith("Guide")
    tabs = [t.label for t in app.tabs]
    assert tabs == [
        "Quick start",
        "Single & A/B",
        "Batch files",
        "Reading results",
        "বাংলা",
        "MCP & CLI",
    ]
    assert "hh-steps" in _html(app)
    _ok(app.button(key="hh_guide_go").click().run())
    assert app.session_state["hh_nav_page"].endswith("Audit")


def test_every_page_renders(app):
    for page in app.radio(key="hh_nav_page").options:
        _ok(app.radio(key="hh_nav_page").set_value(page).run())


# ---------------------------------------------------------------- mode switching


def test_switching_modes_with_results_on_screen(app):
    _ready(app)
    app.button(key="hh_ex_en").click().run()
    _ok(app.button(key="hh_run_button").click().run())
    for mode in ("Batch", "A/B Comparison", "Single", "Batch"):
        _ok(app.radio(key="hh_mode").set_value(mode).run())
    _ok(app.button(key="hh_clear_button").click().run())
    assert "Audit Report" not in _html(app)


def test_cost_hint_shown(app):
    _ready(app)
    assert "about 5–12 model calls" in _html(app)
    _ok(app.radio(key="hh_mode").set_value("A/B Comparison").run())
    assert "2 answer(s) to check" in _html(app)


# ---------------------------------------------------------------- demo batch


def test_demo_batch_end_to_end(app):
    _ready(app)
    app.radio(key="hh_mode").set_value("Batch").run()
    _ok(app.radio(key="hh_batch_src").set_value("Demo file (10 rows)").run())
    assert "10 row(s) ready" in _html(app) and "20 answer(s) to check" in _html(app)
    _ok(app.button(key="hh_run_button").click().run())
    tabs = [t.label for t in app.tabs]
    assert tabs == ["Overview", "Failures", "Categories", "A/B", "Judge vs human", "Rows"]
    _ok(app.selectbox(key="hh_batch_pick").set_value(5).run())


def test_demo_source_then_shared_layout_does_not_crash(app):
    app.radio(key="hh_mode").set_value("Batch").run()
    app.radio(key="hh_batch_src").set_value("Demo file (10 rows)").run()
    _ok(app.radio(key="hh_batch_layout").set_value(BatchLayout.SHARED_CONTEXT).run())
    html = _html(app)
    assert (
        "read as &#x27;Context inside the file&#x27;" in html
        or "read as 'Context inside the file'" in html
    )
    assert "10 row(s) ready" in html


# ---------------------------------------------------------------- isolation and speed


def test_a_broken_section_does_not_break_the_page(app, monkeypatch):
    import ui.audit

    def boom(*a, **k):
        raise RuntimeError("simulated bug")

    monkeypatch.setattr(ui.audit, "render_report", boom)
    _ready(app)
    app.button(key="hh_ex_en").click().run()
    _ok(app.button(key="hh_run_button").click().run())
    html = _html(app)
    assert "could not be shown (RuntimeError)" in html
    assert len(app.get("download_button")) == 3  # the rest still renders


def test_exports_are_not_built_until_clicked(app, monkeypatch):
    import hallucination_hunter.exports as ex

    calls = []
    for k in list(ex.EXPORTERS):
        orig = ex.EXPORTERS[k]
        monkeypatch.setitem(
            ex.EXPORTERS, k, lambda r, m, _o=orig, _k=k: calls.append(_k) or _o(r, m)
        )
    _ready(app)
    app.radio(key="hh_mode").set_value("Batch").run()
    app.radio(key="hh_batch_src").set_value("Demo file (10 rows)").run()
    _ok(app.button(key="hh_run_button").click().run())
    _ok(app.selectbox(key="hh_batch_pick").set_value(3).run())
    assert calls == []


def test_guide_shows_formatting_not_raw_tags(app):
    app.button(key="hh_open_guide").click().run()
    html = _html(app)
    assert "&lt;i&gt;" not in html and "<i>Batch</i>" in html
