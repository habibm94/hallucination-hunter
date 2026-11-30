# Hallucination Hunter

Automated faithfulness evaluation for LLM outputs, built on the RAG Triad.
source document + LLM answer  →  claim extraction  →  NLI verification  →  Faithfulness Score

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue)](https://python.org)
[![License MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-passing-brightgreen)](tests/)

---

## What it does

Hallucination Hunter detects when an LLM response contradicts, fabricates, or drifts from its source document. It breaks the answer into atomic claims, verifies each against the source via NLI, and returns a per-claim verdict with an aggregate Faithfulness Score.

### Faithfulness thresholds

| Score | Status | Meaning |
|-------|--------|---------|
| >= 0.85 | PASS | All or nearly all claims are grounded |
| 0.50 - 0.84 | WARNING | Some claims are ungrounded or contradicted |
| < 0.50 | FAIL | Majority of claims are hallucinated |

---

## Supported providers

| Provider | Models |
|----------|--------|
| Google Gemini | gemini-2.5-flash-lite, gemini-2.5-flash, gemini-2.5-pro |
| OpenAI | gpt-4o-mini, gpt-4o |
| Anthropic | claude-haiku-4-5, claude-sonnet-4-6 |
| Groq | llama-3.3-70b, llama-3.1-8b |

All providers are bring-your-own-key. Keys are stored in session memory only — never written to disk.

---

## Project structure

```
hallucination-hunter/
├── src/hallucination_hunter/
│   ├── pipeline.py          Orchestrator — wires extraction, verification, taxonomy, metrics
│   ├── extraction.py        Claim extraction via LLM
│   ├── verification.py      NLI verification — ENTAIL / CONTRADICT / NEUTRAL
│   ├── taxonomy.py          Hallucination type classifier (INTRINSIC, TEMPORAL, NUMERIC, ...)
│   ├── metrics.py           RAG Triad scoring and report assembly
│   ├── models.py            Domain types (Pydantic v2, no I/O)
│   ├── errors.py            Typed error system with stable codes
│   ├── ingest.py            PDF / Excel / CSV / Google Sheet ingestion and batch validation
│   ├── bengali.py           Rule-based Bengali checks (code-switching, register, numerals)
│   ├── mcp_server.py        MCP server exposing audits as agent tools
│   ├── cli.py               Command-line interface
│   └── providers/           LLM adapter layer (Gemini, OpenAI, Anthropic, Groq)
├── ui/
│   ├── audit.py             Streamlit audit page
│   └── styles.py            CSS design system
├── tests/                   Pytest suite — all tests run offline via mock provider
├── docs/
│   ├── ARCHITECTURE.md      System design and module map
│   └── ROADMAP.md           Shipped features and planned work
├── examples/
│   ├── golden_dataset.json  10 labelled validation cases
│   └── bengali_batch.csv    Bengali batch demo (clean, code-switch, cross-lingual, register drift)
├── app.py                   Streamlit entry point
├── .env.example             Environment variable template
├── pyproject.toml           Project metadata and tool config
└── requirements.txt         Runtime dependencies
```

---

## Quickstart

### Prerequisites

- Python 3.11+
- An API key from any supported provider. Gemini has a free tier — get one at [aistudio.google.com](https://aistudio.google.com/app/apikey).

### Install

```bash
git clone https://github.com/habibm94/hallucination-hunter.git
cd hallucination-hunter
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
```

### Configure

```bash
cp .env.example .env
# Add your API key to .env
```

### Run tests

```bash
pip install -r requirements-dev.txt
pytest
```

All tests use a mock provider and pass fully offline.

---

## CLI usage

```bash
# Single audit
hallucination-hunter \
  --source "The Eiffel Tower is in Paris. It was built in 1889." \
  --question "Where and when was the Eiffel Tower built?" \
  --answer "The Eiffel Tower was built in 1892 in London."

# Batch audit from file
hallucination-hunter --input examples/golden_dataset.json --output report.json
```

---

## Dashboard

```bash
streamlit run app.py
```

Paste your API key in the UI, choose a provider and model, and run audits interactively.

| Mode | What you give it | What you get |
|------|------------------|--------------|
| **Single** | context + question + answer | one compact report |
| **A/B Comparison** | context + question + two answers | side-by-side reports and a winner |
| **Batch** | an Excel / CSV file or a Google Sheet link | a summary table, per-row detail, CSV export |

### Context: paste or upload a PDF

Any mode can take its context as pasted text or a **PDF** (text-based, up to 10 MB / 200 pages). Pick a page range; the selected text must fit the 10,000-character context limit. Scanned PDFs have no text layer and are rejected with a clear message.

### Batch file format

Row 1 is the header and is skipped. Only the first sheet is read. Max **50 rows**, file ≤ **5 MB**.

**Layout 1: context inside the file**

| A | B | C | D (optional) |
|---|---|---|---|
| Context | Prompt | Response | Response B |

**Layout 2: one shared context** (pasted or from a PDF, applied to every row)

| A | B | C (optional) |
|---|---|---|
| Prompt | Response | Response B |

Fill the optional column to compare two answers per row. Invalid rows (empty or over-long cells) are listed with their row number and skipped; the rest still run. A **Template** button in the UI downloads a ready example for each layout.

**Google Sheets:** paste the share link. Sharing must be *Anyone with the link can view*; the tab in the link (`gid`) is used.

### Security notes

- API keys live in session memory only; uploads are processed in memory and never written to disk.
- Upload size, page and row limits bound cost and memory use.
- Spreadsheet formulas are never evaluated; only cell values are read.
- Only `https://docs.google.com/spreadsheets/...` links are fetched (no arbitrary URLs).
- Exported CSVs neutralise formula injection (`=`, `+`, `-`, `@` prefixes).
- An invalid API key stops a batch immediately instead of failing every row.

---

## Bengali (বাংলা) support

Built for Bengali RAG systems, where generic English-first evaluators break.

**In the LLM pipeline**
- Claims are extracted in the answer's own language and script; nothing is translated.
- Cross-lingual grounding: a Bengali source with an English answer (or the reverse) is compared by meaning.
- Bengali and ASCII digits are treated as equal (`১৮৮৯ = 1889`), so they never count as a NUMERIC error.
- Evidence is quoted verbatim from the source, in the source's language.

**Rule-based checks** (`bengali.py`, no API calls, no cost, deterministic)

| Check | Flags |
|-------|-------|
| Language | Expected Bengali, got English (or the reverse) |
| Code-switching | English words inside a Bengali-only answer. Acronyms like `AI`, `PDF` are allowed |
| Register drift | Sadhu (সাধু) forms such as `তাহার`, `করিয়াছে` mixed with Cholito (চলিত) forms such as `তার`, `করেছে` |
| Numerals | Bengali (০-৯) and English (0-9) digits mixed in one answer |

Set **Expected answer language** in the UI (Auto / Bengali only / English only). In *Auto*, a Bengali source expects a Bengali answer, while an English answer to a Bengali source is allowed as a cross-lingual case. Try `examples/bengali_batch.csv` in Batch mode.

```python
from hallucination_hunter.bengali import check_text
check_text("এই policy অনুযায়ী refund পাওয়া যায়।", expected="bn").flags
# ['Code-switching: 2 English word(s) in a Bengali-only answer (policy, refund).']
```

---

## MCP server

Hallucination Hunter runs as a [Model Context Protocol](https://modelcontextprotocol.io) server, so Claude Desktop, Claude Code, Cursor, or any MCP client can call it as a tool.

| Tool | What it does | Needs API key |
|------|--------------|:---:|
| `audit_answer` | Audit one answer against a source text | yes |
| `audit_pdf` | Audit one answer against a PDF (optional page range) | yes |
| `audit_batch` | Audit an `.xlsx` / `.csv` file, same layouts as the UI | yes |
| `check_bengali` | Rule-based Bengali checks | no |
| `list_providers` | Providers, models, and which keys are set (never the keys) | no |

**Install and test**

```bash
pip install -e ".[mcp]"
hallucination-hunter-mcp          # starts on stdio; Ctrl+C to stop
```

**Claude Desktop** — add to `claude_desktop_config.json` (Windows: `%APPDATA%\Claude\`, macOS: `~/Library/Application Support/Claude/`), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "hallucination-hunter": {
      "command": "hallucination-hunter-mcp",
      "env": {
        "LLM_PROVIDER": "gemini",
        "GEMINI_API_KEY": "your-key",
        "HH_MCP_ROOT": "D:\\path\\to\\your\\files"
      }
    }
  }
}
```

If `hallucination-hunter-mcp` is not on Claude Desktop's PATH, use the full path to the executable in your virtual environment (e.g. `.venv\Scripts\hallucination-hunter-mcp.exe`).

Then ask Claude things like *"Audit report.pdf pages 2-4 against this answer"* or *"Run audit_batch on eval.xlsx and summarise the failures"*.

**Security:** keys are read from the server's environment only and are never accepted as tool arguments or returned. File tools can read only `.pdf`, `.xlsx`, `.csv` files inside `HH_MCP_ROOT`; path traversal and symlink escapes are rejected. The UI's size, page and row limits apply.

---

## Python API

```python
from hallucination_hunter import HallucinationHunter

hunter = HallucinationHunter()  # reads GEMINI_API_KEY from .env

report = hunter.audit(
    source="The Eiffel Tower is in Paris. It was built in 1889.",
    question="Where is the Eiffel Tower?",
    answer="The Eiffel Tower is in Berlin.",
)

print(report.status.value)          # FAIL
print(report.faithfulness_score)    # 0.0
print(report.to_dict())             # full JSON-serialisable report
```

---

## Development

```bash
pytest --cov=src/hallucination_hunter   # tests with coverage
ruff check src/ tests/                  # lint
```

---

## License

MIT — see [LICENSE](LICENSE).
