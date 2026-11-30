"""Tests for JSON / Excel / HTML exports and their safety properties."""

from __future__ import annotations

import io
import json
import zipfile

import pytest

from hallucination_hunter.batch import run_batch
from hallucination_hunter.exports import ExportMeta, to_excel, to_html, to_json
from hallucination_hunter.ingest import BatchLayout, load_table, parse_batch
from tests.test_ui import FakeHunter, fake_report

META = ExportMeta("gemini", "gemini-2.5-flash-lite")
EVIL = '=HYPERLINK("http://evil.example","x") <script>alert(1)</script> 1901'


@pytest.fixture
def single():
    return fake_report("আইফেল টাওয়ার ১৮৮৯ সালে নির্মিত।", "কবে?", EVIL)


@pytest.fixture
def batch():
    csv = (
        "Context,Prompt,Response,Response B,Category,Expected\n"
        "Tower 1889.,When?,Built in 1889.,Built in 1901.,landmarks,PASS\n"
        f'Tower 1889.,When?,"{EVIL.replace(chr(34), chr(34) * 2)}",,landmarks,FAIL\n'
        "Ctx,,no prompt,,history,PASS\n"
    ).encode()
    rows = parse_batch(load_table(csv, "b.csv"), BatchLayout.CONTEXT_IN_FILE)
    return run_batch(FakeHunter(), rows)


def results(single, batch):
    return {"single": single, "ab": (single, fake_report("s", "q", "fine")), "batch": batch}


class TestJson:
    def test_all_kinds(self, single, batch):
        for kind, res in results(single, batch).items():
            d = json.loads(to_json(res, META))
            assert d["type"] == kind and d["model"] == "gemini-2.5-flash-lite"

    def test_batch_has_analytics_and_rows(self, batch):
        d = json.loads(to_json(batch, META))
        assert d["analytics"]["judge"]["labelled"] == 2
        assert d["rows"][0]["category"] == "landmarks" and d["rows"][0]["B"]["status"] == "FAIL"
        assert "skipped" in d["rows"][2]

    def test_unicode_kept_readable(self, single):
        assert "আইফেল".encode() in to_json(single)


class TestExcel:
    def _sheets(self, data: bytes) -> dict[str, str]:
        z = zipfile.ZipFile(io.BytesIO(data))
        return {
            n: z.read(n).decode("utf-8") for n in z.namelist() if n.startswith("xl/worksheets/")
        }

    def test_sheets_per_kind(self, single, batch):
        from openpyxl import load_workbook

        names = {
            k: load_workbook(io.BytesIO(to_excel(r, META))).sheetnames
            for k, r in results(single, batch).items()
        }
        assert names["single"] == ["Summary", "Claims"] and names["ab"] == ["Summary", "Claims"]
        assert names["batch"][:4] == ["Summary", "Rows", "Claims", "Hallucination types"]
        assert "Categories" in names["batch"]

    def test_no_formula_can_execute(self, single, batch):
        for res in (single, batch):
            for xml in self._sheets(to_excel(res, META)).values():
                assert "<f>" not in xml  # no formula cells at all
            assert any("HYPERLINK" in x for x in self._sheets(to_excel(res, META)).values())

    def test_batch_summary_has_ci_and_judge(self, batch):
        from openpyxl import load_workbook

        ws = load_workbook(io.BytesIO(to_excel(batch, META)))["Summary"]
        labels = [c.value for c in ws["A"]]
        assert "Pass rate" in labels and "Cohen's kappa" in labels and "A/B comparison" in labels


class TestHtml:
    def test_all_kinds_render(self, single, batch):
        for res in results(single, batch).values():
            page = to_html(res, META).decode("utf-8")
            assert page.startswith("<!DOCTYPE html>") and "Save as PDF" in page

    def test_everything_escaped(self, single, batch):
        for res in (single, batch):
            page = to_html(res, META).decode("utf-8")
            assert "<script>" not in page and "&lt;script&gt;" in page

    def test_no_scripts_or_external_requests_except_fonts(self, batch):
        page = to_html(batch, META).decode("utf-8")
        assert "<script" not in page.lower() and "src=" not in page
        assert page.count("http") == page.count("fonts.googleapis.com") + page.count("http://evil")

    def test_batch_sections(self, batch):
        page = to_html(batch, META).decode("utf-8")
        for part in (
            "Score distribution",
            "RAG failure attribution",
            "A/B comparison",
            "Judge vs human labels",
            "By category",
            "All rows",
            "Key findings",
            "<svg",
        ):
            assert part in page, part

    def test_bengali_preserved(self, single):
        assert "আইফেল টাওয়ার ১৮৮৯" in to_html(single).decode("utf-8")


def test_cli_writes_format_from_extension(tmp_path, monkeypatch):
    import hallucination_hunter.cli as cli

    class H(FakeHunter):
        provider_name, model_name = "fake", "fake-1"

    monkeypatch.setattr(cli, "HallucinationHunter", H)
    f = tmp_path / "in.json"
    f.write_text(json.dumps([{"source": "s", "question": "q", "answer": "a"}]), encoding="utf-8")
    for ext, magic in ((".xlsx", b"PK"), (".html", b"<!DOCTYPE"), (".json", b"{")):
        out = tmp_path / f"r{ext}"
        assert cli.main(["--input", str(f), "--output", str(out)]) == 0
        assert out.read_bytes().startswith(magic)
