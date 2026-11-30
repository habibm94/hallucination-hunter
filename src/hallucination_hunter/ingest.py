"""File ingestion for Hallucination Hunter.

Turns user uploads into plain audit inputs:

* PDF  -> source context text (optionally a page range)
* XLSX / CSV / Google Sheet -> a list of batch rows

Every function here is pure (bytes/str in, data out) so it can be unit
tested without Streamlit. Nothing is written to disk.

Security notes
--------------
* Hard size caps on every upload (``MAX_PDF_BYTES``, ``MAX_TABLE_BYTES``).
* Row cap (``MAX_BATCH_ROWS``) bounds API spend and runtime.
* Spreadsheet formulas are never evaluated; we read cell values only.
* Google Sheet links are accepted only from ``docs.google.com`` and are
  rewritten to the official CSV export URL before fetching.
"""

from __future__ import annotations

import io
import re
import urllib.request
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from hallucination_hunter.errors import (
    MAX_ANSWER_CHARS,
    MAX_QUESTION_CHARS,
    MAX_SOURCE_CHARS,
)

MAX_PDF_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_PDF_PAGES = 200
MAX_TABLE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_BATCH_ROWS = 50
SHEET_FETCH_TIMEOUT_S = 15

_SHEET_URL_RE = re.compile(
    r"^https://docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{20,})(?:/[^?#]*)?(?:[?#].*)?$"
)
_GID_RE = re.compile(r"[?#&]gid=(\d+)")


class IngestError(ValueError):
    """User-facing ingestion problem. ``str(err)`` is safe to display."""


# ------------------------------------------------------------------ #
# PDF                                                                 #
# ------------------------------------------------------------------ #


@dataclass(frozen=True)
class PdfText:
    pages: list[str]

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def text(self, first: int = 1, last: int | None = None) -> str:
        """Joined text for a 1-based inclusive page range."""
        last = self.page_count if last is None else last
        first = max(1, first)
        last = min(self.page_count, last)
        chunk = self.pages[first - 1 : last]
        return "\n\n".join(p.strip() for p in chunk if p.strip())


def read_pdf(data: bytes) -> PdfText:
    """Extract text from a PDF. Raises :class:`IngestError` on bad input."""
    if not data:
        raise IngestError("The PDF is empty.")
    if len(data) > MAX_PDF_BYTES:
        raise IngestError(
            f"PDF is {len(data) / 1_048_576:.1f} MB. Limit is {MAX_PDF_BYTES // 1_048_576} MB."
        )
    if not data[:1024].lstrip().startswith(b"%PDF"):
        raise IngestError("This file is not a valid PDF.")

    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise IngestError("PDF support needs `pypdf`. Run: pip install pypdf") from exc

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise IngestError("This PDF is password-protected. Remove the password and retry.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise IngestError(f"PDF has {len(reader.pages)} pages. Limit is {MAX_PDF_PAGES}.")
        pages = [(p.extract_text() or "") for p in reader.pages]
    except IngestError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise IngestError("Could not read this PDF. It may be damaged.") from exc

    if not any(p.strip() for p in pages):
        raise IngestError(
            "No text found in this PDF. It is probably a scanned image; "
            "run OCR first or paste the text instead."
        )
    return PdfText(pages=pages)


# ------------------------------------------------------------------ #
# Tables (XLSX / CSV / Google Sheet)                                  #
# ------------------------------------------------------------------ #


class BatchLayout(str, Enum):
    """How columns map to audit fields."""

    CONTEXT_IN_FILE = "context_in_file"  # A=Context B=Prompt C=Resp D=RespB
    SHARED_CONTEXT = "shared_context"  # A=Prompt  B=Response C=RespB

    @property
    def columns(self) -> list[str]:
        if self is BatchLayout.CONTEXT_IN_FILE:
            return ["Context", "Prompt", "Response", "Response B (optional)"]
        return ["Prompt", "Response", "Response B (optional)"]


@dataclass
class BatchRow:
    row: int  # 1-based row number as the user sees it (header = 1)
    source: str
    question: str
    answer: str
    answer_b: str = ""
    problems: list[str] = field(default_factory=list)
    category: str = ""  # optional "Category" column: topic, model, prompt version...
    expected: str = ""  # optional "Expected" column: human label, "PASS" or "FAIL"

    @property
    def ok(self) -> bool:
        return not self.problems


def google_sheet_csv_url(url: str) -> str:
    """Rewrite a Google Sheets share link to its CSV export URL."""
    url = (url or "").strip()
    m = _SHEET_URL_RE.match(url)
    if not m:
        raise IngestError(
            "Not a Google Sheets link. It should start with "
            "https://docs.google.com/spreadsheets/d/..."
        )
    gid = _GID_RE.search(url)
    out = f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv"
    if gid:
        out += f"&gid={gid.group(1)}"
    return out


def fetch_google_sheet(url: str) -> bytes:
    """Download a shared Google Sheet as CSV bytes."""
    export = google_sheet_csv_url(url)
    req = urllib.request.Request(export, headers={"User-Agent": "hallucination-hunter"})
    try:
        with urllib.request.urlopen(req, timeout=SHEET_FETCH_TIMEOUT_S) as resp:  # nosec B310 - URL is built from a validated https://docs.google.com link
            ctype = resp.headers.get("Content-Type", "")
            data = resp.read(MAX_TABLE_BYTES + 1)
    except Exception as exc:
        raise IngestError(
            "Could not open the sheet. Set sharing to 'Anyone with the link can view' and retry."
        ) from exc
    if len(data) > MAX_TABLE_BYTES:
        raise IngestError(f"Sheet is larger than {MAX_TABLE_BYTES // 1_048_576} MB.")
    if "text/html" in ctype.lower():
        raise IngestError("The sheet is private. Set sharing to 'Anyone with the link can view'.")
    return data


def load_table(data: bytes, filename: str) -> list[list[str]]:
    """Read an .xlsx or .csv into a list of string rows (header included)."""
    if not data:
        raise IngestError("The file is empty.")
    if len(data) > MAX_TABLE_BYTES:
        raise IngestError(
            f"File is {len(data) / 1_048_576:.1f} MB. Limit is {MAX_TABLE_BYTES // 1_048_576} MB."
        )
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        return _load_xlsx(data)
    if name.endswith(".csv"):
        return _load_csv(data)
    raise IngestError("Unsupported file type. Use .xlsx, .csv, or a Google Sheet link.")


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _load_xlsx(data: bytes) -> list[list[str]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover
        raise IngestError("Excel support needs `openpyxl`. Run: pip install openpyxl") from exc
    try:
        # data_only=True -> cached values, formulas are never evaluated.
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise IngestError("Could not read this Excel file. Save it as .xlsx and retry.") from exc
    try:
        ws = wb.worksheets[0]
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append([_cell(v) for v in r])
            if len(rows) > MAX_BATCH_ROWS + 50:  # header + slack for blank rows
                break
        return rows
    finally:
        wb.close()


def _load_csv(data: bytes) -> list[list[str]]:
    import csv

    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - cp1252 decodes almost anything
        raise IngestError("Could not decode the CSV. Save it as UTF-8.")
    try:
        return [[_cell(c) for c in r] for r in csv.reader(io.StringIO(text))]
    except csv.Error as exc:
        raise IngestError("The CSV is malformed.") from exc


def parse_batch(
    rows: list[list[str]],
    layout: BatchLayout,
    shared_context: str = "",
    has_header: bool = True,
) -> list[BatchRow]:
    """Map raw rows to :class:`BatchRow` objects and validate each one."""
    if layout is BatchLayout.SHARED_CONTEXT and not shared_context.strip():
        raise IngestError(
            "Shared-context layout needs a context. Paste text or upload a PDF above."
        )

    start = 1 if has_header else 0
    cat_col, exp_col = _optional_columns(rows[0] if has_header and rows else [], layout)
    body = [r for r in rows[start:] if any(c.strip() for c in r)]
    if not body:
        raise IngestError("No data rows found under the header.")
    if len(body) > MAX_BATCH_ROWS:
        raise IngestError(f"{len(body)} rows found. Limit is {MAX_BATCH_ROWS} per batch.")

    out: list[BatchRow] = []
    line = start  # count original line numbers, skipping blanks correctly
    for raw in rows[start:]:
        line += 1
        if not any(c.strip() for c in raw):
            continue
        width = max(4, (cat_col or 0) + 1, (exp_col or 0) + 1)
        cells = list(raw) + [""] * width
        if layout is BatchLayout.CONTEXT_IN_FILE:
            src, q, a, b = cells[0], cells[1], cells[2], cells[3]
        else:
            src, q, a, b = shared_context, cells[0], cells[1], cells[2]
        row = BatchRow(line, src, q, a, b)
        if cat_col is not None:
            row.category = cells[cat_col].strip()[:60]
        if exp_col is not None:
            row.expected = _parse_expected_label(cells[exp_col], row)
        out.append(_validate(row, layout))
    return out


_EXPECTED_ALIASES = {  # nosec B105 - label spellings, not secrets
    "PASS": "PASS",
    "OK": "PASS",
    "GOOD": "PASS",
    "FAITHFUL": "PASS",
    "1": "PASS",
    "FAIL": "FAIL",
    "BAD": "FAIL",
    "HALLUCINATED": "FAIL",
    "HALLUCINATION": "FAIL",
    "0": "FAIL",
}


def _optional_columns(header: list[str], layout: BatchLayout) -> tuple[int | None, int | None]:
    """Find optional columns by header name, after the layout's fixed columns."""
    first_free = 4 if layout is BatchLayout.CONTEXT_IN_FILE else 3
    cat = exp = None
    for i, name in enumerate(header):
        key = name.strip().lower()
        if i < first_free:
            continue
        if key in ("category", "group", "tag", "model", "segment") and cat is None:
            cat = i
        elif key in ("expected", "expected label", "label", "human label", "gold") and exp is None:
            exp = i
    return cat, exp


def _parse_expected_label(value: str, row: BatchRow) -> str:
    v = value.strip().upper()
    if not v:
        return ""
    if v in _EXPECTED_ALIASES:
        return _EXPECTED_ALIASES[v]
    row.problems.append(f"Expected must be PASS or FAIL, got {value.strip()[:20]!r}")
    return ""


def _validate(row: BatchRow, layout: BatchLayout) -> BatchRow:
    col = (lambda i: "ABCD"[i]) if layout is BatchLayout.CONTEXT_IN_FILE else (lambda i: "-ABC"[i])
    checks = [
        (0, "Context", row.source, MAX_SOURCE_CHARS),
        (1, "Prompt", row.question, MAX_QUESTION_CHARS),
        (2, "Response", row.answer, MAX_ANSWER_CHARS),
    ]
    for idx, label, value, limit in checks:
        where = f"col {col(idx)}" if col(idx) != "-" else "shared context"
        if not value.strip():
            row.problems.append(f"{label} is empty ({where})")
        elif len(value) > limit:
            row.problems.append(f"{label} too long: {len(value):,}/{limit:,} ({where})")
    if row.answer_b and len(row.answer_b) > MAX_ANSWER_CHARS:
        row.problems.append(f"Response B too long: {len(row.answer_b):,}/{MAX_ANSWER_CHARS:,}")
    return row


def template_csv(layout: BatchLayout) -> bytes:
    """A small example file users can download and fill in."""
    import csv

    buf = io.StringIO()
    w = csv.writer(buf)
    if layout is BatchLayout.CONTEXT_IN_FILE:
        w.writerow(["Context", "Prompt", "Response", "Response B", "Category", "Expected"])
        w.writerow(
            [
                "The Eiffel Tower was completed in 1889 and is 330 m tall.",
                "When was the Eiffel Tower completed?",
                "It was completed in 1889.",
                "It was completed in 1901.",
                "landmarks",
                "PASS",
            ]
        )
    else:
        w.writerow(["Prompt", "Response", "Response B", "Category", "Expected"])
        w.writerow(
            [
                "What is the refund window?",
                "Refunds are accepted within 30 days.",
                "",
                "billing",
                "PASS",
            ]
        )
    return buf.getvalue().encode("utf-8-sig")
