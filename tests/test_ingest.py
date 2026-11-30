"""Tests for file ingestion (PDF, XLSX, CSV, Google Sheet links)."""

from __future__ import annotations

import io

import pytest

from hallucination_hunter.ingest import (
    MAX_BATCH_ROWS,
    BatchLayout,
    IngestError,
    csv_safe,
    google_sheet_csv_url,
    load_table,
    parse_batch,
    read_pdf,
    template_csv,
)


def _make_pdf(pages: list[str]) -> bytes:
    """Build a minimal valid PDF with one text line per page (no deps)."""
    objs: list[bytes] = []
    n = len(pages)
    font_id = 3 + 2 * n
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {4 + 2 * i} 0 R >>".encode()
        )
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    )
    return out.getvalue()


# ---------------------------------------------------------------- PDF


class TestReadPdf:
    def test_extracts_all_pages(self):
        pdf = read_pdf(_make_pdf(["Alpha page", "Beta page", "Gamma page"]))
        assert pdf.page_count == 3
        assert "Alpha" in pdf.text() and "Gamma" in pdf.text()

    def test_page_range(self):
        pdf = read_pdf(_make_pdf(["Alpha", "Beta", "Gamma"]))
        txt = pdf.text(2, 2)
        assert "Beta" in txt and "Alpha" not in txt and "Gamma" not in txt

    def test_range_is_clamped(self):
        pdf = read_pdf(_make_pdf(["Alpha", "Beta"]))
        assert "Beta" in pdf.text(0, 99)

    @pytest.mark.parametrize("data", [b"", b"hello not a pdf", b"PK\x03\x04zip"])
    def test_rejects_non_pdf(self, data):
        with pytest.raises(IngestError):
            read_pdf(data)

    def test_rejects_oversize(self, monkeypatch):
        import hallucination_hunter.ingest as ing

        monkeypatch.setattr(ing, "MAX_PDF_BYTES", 10)
        with pytest.raises(IngestError, match="Limit"):
            ing.read_pdf(_make_pdf(["x"]))

    def test_textless_pdf(self):
        with pytest.raises(IngestError, match="No text"):
            read_pdf(_make_pdf([""]))


# ---------------------------------------------------------------- tables


def _xlsx(rows: list[list]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class TestLoadTable:
    def test_csv(self):
        rows = load_table(b"Context,Prompt,Response\nS,Q,A\n", "f.csv")
        assert rows == [["Context", "Prompt", "Response"], ["S", "Q", "A"]]

    def test_csv_bom_and_unicode(self):
        data = "Prompt,Response\nপ্রশ্ন,উত্তর\n".encode("utf-8-sig")
        assert load_table(data, "f.csv")[1] == ["প্রশ্ন", "উত্তর"]

    def test_xlsx(self):
        rows = load_table(_xlsx([["C", "P", "R"], ["s", "q", 42.0]]), "f.xlsx")
        assert rows[1] == ["s", "q", "42"]

    def test_xlsx_formula_not_evaluated(self):
        rows = load_table(_xlsx([["C", "P", "R"], ["s", "q", "=1+1"]]), "f.xlsx")
        # openpyxl stores no cached value for a never-opened file -> empty, never "2"
        assert rows[1][2] in ("", "=1+1")

    def test_bad_extension(self):
        with pytest.raises(IngestError, match="Unsupported"):
            load_table(b"x", "f.pdf")

    def test_corrupt_xlsx(self):
        with pytest.raises(IngestError):
            load_table(b"not a zip", "f.xlsx")


class TestParseBatch:
    def test_context_in_file(self):
        rows = [["Context", "Prompt", "Response", "Response B"], ["src", "q", "a", "b"]]
        out = parse_batch(rows, BatchLayout.CONTEXT_IN_FILE)
        assert len(out) == 1 and out[0].ok
        assert (out[0].source, out[0].question, out[0].answer, out[0].answer_b) == (
            "src",
            "q",
            "a",
            "b",
        )
        assert out[0].row == 2

    def test_shared_context(self):
        rows = [["Prompt", "Response"], ["q", "a"]]
        out = parse_batch(rows, BatchLayout.SHARED_CONTEXT, shared_context="ctx")
        assert out[0].source == "ctx" and out[0].question == "q" and out[0].answer_b == ""

    def test_shared_context_requires_context(self):
        with pytest.raises(IngestError, match="needs a context"):
            parse_batch([["P", "R"], ["q", "a"]], BatchLayout.SHARED_CONTEXT, "")

    def test_blank_rows_skipped_and_numbered(self):
        rows = [["C", "P", "R"], ["", "", ""], ["s", "q", "a"]]
        out = parse_batch(rows, BatchLayout.CONTEXT_IN_FILE)
        assert len(out) == 1 and out[0].row == 3

    def test_problems_reported_per_row(self):
        rows = [["C", "P", "R"], ["s", "", "a"]]
        out = parse_batch(rows, BatchLayout.CONTEXT_IN_FILE)
        assert not out[0].ok
        assert "Prompt is empty (col B)" in out[0].problems

    def test_too_long(self):
        rows = [["C", "P", "R"], ["s" * 20_000, "q", "a"]]
        out = parse_batch(rows, BatchLayout.CONTEXT_IN_FILE)
        assert any("too long" in p for p in out[0].problems)

    def test_row_cap(self):
        rows = [["C", "P", "R"]] + [["s", "q", "a"]] * (MAX_BATCH_ROWS + 1)
        with pytest.raises(IngestError, match="Limit"):
            parse_batch(rows, BatchLayout.CONTEXT_IN_FILE)

    def test_empty(self):
        with pytest.raises(IngestError, match="No data rows"):
            parse_batch([["C", "P", "R"]], BatchLayout.CONTEXT_IN_FILE)

    def test_template_round_trip(self):
        for layout in BatchLayout:
            ctx = "ctx" if layout is BatchLayout.SHARED_CONTEXT else ""
            out = parse_batch(load_table(template_csv(layout), "t.csv"), layout, ctx)
            assert out and out[0].ok


# ---------------------------------------------------------------- sheets & export


class TestGoogleSheet:
    def test_rewrites_share_link(self):
        url = (
            "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/edit#gid=777"
        )
        assert google_sheet_csv_url(url) == (
            "https://docs.google.com/spreadsheets/d/"
            "1AbCdEfGhIjKlMnOpQrStUvWxYz012345/export?format=csv&gid=777"
        )

    @pytest.mark.parametrize(
        "url",
        [
            "http://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345",
            "https://evil.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345",
            "https://docs.google.com.evil.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345",
            "file:///etc/passwd",
            "",
        ],
    )
    def test_rejects_other_hosts(self, url):
        with pytest.raises(IngestError):
            google_sheet_csv_url(url)


@pytest.mark.parametrize(
    "val,expected",
    [
        ("=HYPERLINK(1)", "'=HYPERLINK(1)"),
        ("+1", "'+1"),
        ("@x", "'@x"),
        ("normal", "normal"),
        (0.5, 0.5),
    ],
)
def test_csv_safe(val, expected):
    assert csv_safe(val) == expected
