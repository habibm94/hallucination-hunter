"""Guide page: short, task-based tutorials. Each tab answers "how do I ...?"."""

from __future__ import annotations

import streamlit as st

PAGE_AUDIT = "\U0001f3af Audit"
PAGE_GUIDE = "\U0001f4d6 Guide"
PAGE_ABOUT = "ℹ️ About"


def go_to(page: str) -> None:
    """Button callback: switch the sidebar page before the next render."""
    st.session_state["hh_nav_page"] = page


def _steps(items: list[tuple[str, str]]) -> None:
    # Titles and bodies are fixed text written in this file (no user input),
    # so their small HTML tags (<i>, <code>, links) are rendered as-is.
    html = "".join(
        f"<li><span class='hh-step-n'>{i}</span><div><b>{title}</b>"
        f"<div class='hh-step-d'>{body}</div></div></li>"
        for i, (title, body) in enumerate(items, 1)
    )
    st.markdown(f"<ol class='hh-steps'>{html}</ol>", unsafe_allow_html=True)


def _tip(text: str) -> None:
    st.markdown(f"<div class='hh-tip'>{text}</div>", unsafe_allow_html=True)


def _quick_start() -> None:
    _steps(
        [
            (
                "Get a free API key",
                "Open <a href='https://aistudio.google.com/app/apikey' target='_blank' rel='noopener'>Google AI "
                "Studio</a>, sign in and create a key. Gemini has a free tier. OpenAI, Anthropic, Grok and Groq "
                "keys work too.",
            ),
            (
                "Paste it in section A",
                "Choose the provider, keep the suggested model, paste the key. The key stays in this browser "
                "session only and is never saved.",
            ),
            (
                "Click <i>Try an example</i>",
                "Section B fills with a short document, a question and an AI answer that contains two mistakes.",
            ),
            (
                "Click <i>Run Audit</i>",
                "After a short wait you get the score, every claim with its verdict, and the exact "
                "quote from the document behind each verdict.",
            ),
        ]
    )
    _tip(
        "Free keys have rate limits. If you hit one, wait a minute and run again; nothing is lost."
    )


def _single_ab() -> None:
    st.markdown("<div class='hh-sub'>Check one answer</div>", unsafe_allow_html=True)
    _steps(
        [
            (
                "Add the source",
                "Paste the document the AI was supposed to use, or upload a PDF and pick pages.",
            ),
            (
                "Add the question and the answer",
                "Paste them exactly as asked and as the AI replied.",
            ),
            (
                "Run, then read top to bottom",
                "The score strip first, then the claims. Wrong claims are listed first; click one to see the "
                "quote from your document.",
            ),
        ]
    )
    st.markdown("<div class='hh-sub'>Compare two answers (A/B)</div>", unsafe_allow_html=True)
    _steps(
        [
            (
                "Choose <i>A/B Comparison</i>",
                "Use it to compare two models, two prompts, or before and after a fix.",
            ),
            ("Paste both answers", "Same source and question for both, so the comparison is fair."),
            (
                "Read the winner line",
                "Then compare the two claim lists side by side to see why one scored higher.",
            ),
        ]
    )
    _tip(
        "One A/B pair is an anecdote. To show that B is really better, run a batch with a second-answer "
        "column: the A/B tab then gives a significance test."
    )


def _batch() -> None:
    _steps(
        [
            (
                "Choose <i>Batch</i> and a layout",
                "<b>Context inside the file</b> when every row has its own document. <b>One shared context</b> "
                "when all questions are about the same document or PDF.",
            ),
            (
                "Prepare the spreadsheet",
                "Click <i>Template</i> for a ready example. Row 1 is the header. Up to 50 rows, first sheet only."
                "<table class='hh-mini-table'><tr><th>A</th><th>B</th><th>C</th><th>D</th></tr>"
                "<tr><td>Context</td><td>Prompt</td><td>Response</td><td>Response B (optional)</td></tr></table>",
            ),
            (
                "Add optional columns for deeper analysis",
                "<code>Category</code> (topic, model, prompt version) to compare groups. <code>Expected</code> with "
                "your own PASS / FAIL label to measure how far you can trust the AI judge.",
            ),
            (
                "Load it",
                "Upload .xlsx / .csv, paste a Google Sheets link shared as <i>Anyone with the link</i>, "
                "or pick <i>Demo file</i> to try it with sample data.",
            ),
            (
                "Check the preview, then run",
                "Rows with problems are listed with their row number and skipped. The hint next to the Run "
                "button estimates how many model calls the batch will use.",
            ),
        ]
    )
    _tip("Start with 5 to 10 rows to check your file and your quota, then run the full set.")


def _results() -> None:
    _steps(
        [
            (
                "Overview: start with the key findings",
                "Plain-language conclusions, then the score distribution. The pass rate comes with a range "
                "(95% confidence interval): with few rows the true rate could be anywhere in that range.",
            ),
            (
                "Failures: decide what to fix",
                "<b>Generation</b> problems mean the document had the answer but the model drifted: fix the "
                "prompt or the model. <b>Retrieval</b> problems mean the document did not have the answer: fix "
                "search or add documents. The type chart shows which kind of mistake to tackle first.",
            ),
            (
                "Categories",
                "Find the weakest topic, model or prompt version (needs a Category column).",
            ),
            ("A/B", "A p-value below 0.05 means the difference is unlikely to be chance."),
            (
                "Judge vs human",
                "Kappa above 0.6 means the AI judge agrees with your labels well beyond chance. Below that, "
                "review the disagreement rows before trusting the scores.",
            ),
            ("Rows", "Every row, and the full claim-by-claim report for the one you pick."),
        ]
    )
    st.markdown("<div class='hh-sub'>Downloads</div>", unsafe_allow_html=True)
    st.markdown(
        "<table class='hh-mini-table'>"
        "<tr><th>Button</th><th>Best for</th></tr>"
        "<tr><td>JSON</td><td>Scripts, pipelines, keeping a full record</td></tr>"
        "<tr><td>Excel</td><td>Sorting, filtering and sharing with a team</td></tr>"
        "<tr><td>Report (PDF)</td><td>Reading and sending to anyone: open it, press Ctrl+P, Save as PDF</td></tr>"
        "</table>",
        unsafe_allow_html=True,
    )
    _tip(
        "Reports contain the documents and answers you audited. Share them only where that is fine."
    )


def _bengali() -> None:
    _steps(
        [
            (
                "Set <i>Expected answer language</i>",
                "<b>Auto</b> expects Bengali when the source is Bengali. <b>Bengali only</b> flags any English "
                "words except acronyms like AI or PDF.",
            ),
            (
                "Run as usual",
                "Claims stay in Bengali; Bengali and English digits count as the same number.",
            ),
            (
                "Read the বাংলা checks panel",
                "It flags English words mixed in, সাধু and চলিত forms mixed together, and mixed digit styles. "
                "These checks are free: they use no API calls.",
            ),
        ]
    )
    _tip("Click <i>Try a বাংলা example</i> in section B to see every check fire on one answer.")


def _tools() -> None:
    st.markdown(
        "<div class='hh-sub'>Inside Claude Desktop, Cursor and other AI tools (MCP)</div>",
        unsafe_allow_html=True,
    )
    _steps(
        [
            (
                "Install the project",
                "<code>pip install -r requirements.txt</code> then <code>pip install -e .</code>",
            ),
            (
                "Add the server to your AI tool",
                "Use the config block in the README: the command <code>hallucination-hunter-mcp</code>, your API "
                "key, and the one folder the tool may read.",
            ),
            (
                "Ask in plain words",
                '"Check this answer against pages 2 to 4 of report.pdf" or '
                '"Run eval.xlsx and tell me which rows failed and why."',
            ),
        ]
    )
    st.markdown(
        "<div class='hh-sub'>Command line, for automation and CI</div>", unsafe_allow_html=True
    )
    st.code(
        "hallucination-hunter --input cases.json --output report.xlsx\n"
        "# exit code 2 when any answer fails, so a pipeline can stop on hallucinations",
        language="bash",
    )


def guide_ui() -> None:
    st.markdown(
        "<div class='hh-page-head'><h1 class='hh-page-title'>Guide</h1>"
        "<p class='hh-page-sub'>Short walkthroughs for each task. Pick one, follow the steps.</p></div>",
        unsafe_allow_html=True,
    )
    tabs = {
        "Quick start": _quick_start,
        "Single & A/B": _single_ab,
        "Batch files": _batch,
        "Reading results": _results,
        "বাংলা": _bengali,
        "MCP & CLI": _tools,
    }
    for tab, fn in zip(st.tabs(list(tabs)), tabs.values(), strict=True):
        with tab:
            fn()
    st.button(
        "Start auditing →", type="primary", key="hh_guide_go", on_click=go_to, args=(PAGE_AUDIT,)
    )
