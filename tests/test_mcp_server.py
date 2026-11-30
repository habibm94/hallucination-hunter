"""Tests for the MCP server: tool logic, path safety, and a real stdio round-trip."""

from __future__ import annotations

import sys

import pytest

mcp = pytest.importorskip("mcp")

import hallucination_hunter.mcp_server as srv  # noqa: E402
from hallucination_hunter.errors import AuthError, make_error  # noqa: E402
from hallucination_hunter.models import (  # noqa: E402
    AuditReport,
    AuditStatus,
    ClaimResult,
    Verdict,
)


def _fake_report(source: str, question: str, answer: str) -> AuditReport:
    bad = "1901" in answer
    return AuditReport(
        source=source,
        question=question,
        answer=answer,
        claims=[
            ClaimResult(
                claim=answer,
                verdict=Verdict.CONTRADICT if bad else Verdict.ENTAIL,
                score=0.1 if bad else 0.95,
                source_evidence=source[:40],
            )
        ],
        faithfulness_score=0.1 if bad else 0.95,
        status=AuditStatus.FAIL if bad else AuditStatus.PASS,
    )


class _FakeHunter:
    def audit(self, source, question, answer, progress_callback=None):
        if "AUTHFAIL" in answer:
            raise AuthError(make_error("HH-AUTH-001"))
        return _fake_report(source, question, answer)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("HH_MCP_ROOT", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setattr(srv, "_hunter", lambda p, m: _FakeHunter())
    return tmp_path


# ---------------------------------------------------------------- paths


class TestSafePath:
    def test_relative_inside_root(self, env):
        (env / "a.csv").write_text("x")
        assert srv.safe_path("a.csv") == (env / "a.csv").resolve()

    @pytest.mark.parametrize(
        "bad", ["../secret.csv", "/etc/passwd", "sub/../../x.csv", "", "a\x00.csv"]
    )
    def test_rejects_escape(self, env, bad):
        with pytest.raises(srv.ToolInputError):
            srv.safe_path(bad)

    def test_rejects_extension(self, env):
        (env / ".env").write_text("KEY=1")
        with pytest.raises(srv.ToolInputError, match="Only"):
            srv.safe_path(".env")

    def test_rejects_symlink_escape(self, env, tmp_path_factory):
        outside = tmp_path_factory.mktemp("outside") / "s.csv"
        outside.write_text("x")
        try:
            (env / "link.csv").symlink_to(outside)
        except OSError:
            pytest.skip("symlinks not supported")
        with pytest.raises(srv.ToolInputError, match="outside"):
            srv.safe_path("link.csv")


# ---------------------------------------------------------------- tools


class TestTools:
    def test_audit_answer(self, env):
        out = srv.audit_answer("Tower 1889.", "When?", "It was 1901.")
        assert out["status"] == "FAIL" and out["summary"]["contradicted"] == 1
        assert "language_checks" not in out

    def test_audit_answer_bengali_checks(self, env):
        out = srv.audit_answer("টাওয়ার ১৮৮৯ সালে।", "কবে?", "এই tower ১৮৮৯ সালে।", "bn")
        assert out["language_checks"]["passed"] is False

    def test_missing_key_is_clear(self, env, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        with pytest.raises(srv.ToolCallError, match="OPENAI_API_KEY"):
            srv.audit_answer("s", "q", "a", provider="openai")

    def test_unknown_provider(self, env):
        with pytest.raises(srv.ToolCallError, match="Unknown provider"):
            srv.audit_answer("s", "q", "a", provider="nope")

    def test_audit_batch_context_in_file(self, env):
        (env / "b.csv").write_text(
            "Context,Prompt,Response,Response B\n"
            "Tower 1889.,When?,It was 1889.,It was 1901.\n"
            "Ctx,,no prompt,\n",
            encoding="utf-8",
        )
        out = srv.audit_batch("b.csv")
        assert out["summary"]["audited"] == 1 and out["summary"]["pass"] == 1
        assert out["rows"][0]["B"]["status"] == "FAIL"
        assert "Prompt is empty" in out["rows"][1]["skipped"]

    def test_audit_batch_shared_context(self, env):
        (env / "b.csv").write_text("Prompt,Response\nWhen?,It was 1889.\n")
        out = srv.audit_batch("b.csv", layout="shared_context", shared_context="Tower 1889.")
        assert out["rows"][0]["A"]["status"] == "PASS"

    def test_audit_batch_stops_on_auth(self, env):
        (env / "b.csv").write_text("Context,Prompt,Response\ns,q,AUTHFAIL\ns,q,ok\n")
        out = srv.audit_batch("b.csv")
        assert out["summary"]["stopped_early"] is True
        assert "API key was rejected" in out["rows"][1]["skipped"]

    def test_audit_batch_bad_layout(self, env):
        (env / "b.csv").write_text("a,b\n")
        with pytest.raises(srv.ToolCallError, match=r"\[HH-INPUT\] layout"):
            srv.audit_batch("b.csv", layout="x")

    def test_audit_pdf(self, env):
        from tests.test_ingest import _make_pdf

        (env / "d.pdf").write_bytes(_make_pdf(["Tower 1889", "Other page"]))
        out = srv.audit_pdf("d.pdf", "When?", "It was 1889.", 1, 1)
        assert out["status"] == "PASS" and out["context"]["pages"] == "1-1"

    def test_check_bengali_needs_no_key(self, env, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY")
        out = srv.check_bengali("তাহার বাড়ি থেকে", "bn")
        assert out["register"] == "mixed" and out["passed"] is False

    def test_list_providers_never_leaks_keys(self, env):
        out = srv.list_providers()
        assert out["providers"]["gemini"]["key_configured"] is True
        assert "test-key" not in str(out)


# ---------------------------------------------------------------- protocol


def test_stdio_round_trip(tmp_path):
    """Start the real server over stdio and call tools through an MCP client."""
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-W", "ignore", "-m", "hallucination_hunter.mcp_server"],
        env={"HH_MCP_ROOT": str(tmp_path), "PYTHONIOENCODING": "utf-8"},
    )

    def is_error(res) -> bool:  # field name differs between mcp 1.x and 2.x
        return bool(getattr(res, "is_error", getattr(res, "isError", False)))

    async def run():
        with anyio.fail_after(60):
            return await _session()

    async def _session():
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            ok = await session.call_tool(
                "check_bengali", {"text": "এই policy ভালো", "expected_language": "bn"}
            )
            # no API key in env + path traversal: the path error must win
            bad = await session.call_tool("audit_batch", {"table_path": "../../secret.csv"})
            return tools, ok, bad

    tools, ok, bad = anyio.run(run)
    assert {"audit_answer", "audit_pdf", "audit_batch", "check_bengali", "list_providers"} <= tools
    assert not is_error(ok) and "Code-switching" in ok.content[0].text
    assert is_error(bad) and "outside the allowed folder" in bad.content[0].text


def test_inputs_validated_before_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("HH_MCP_ROOT", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    with pytest.raises(srv.ToolCallError, match="outside the allowed folder"):
        srv.audit_batch("../x.csv")
    with pytest.raises(srv.ToolCallError, match="File not found"):
        srv.audit_pdf("missing.pdf", "q", "a")


def test_audit_batch_returns_analytics(env):
    (env / "b.csv").write_text(
        "Context,Prompt,Response,Response B,Category,Expected\n"
        "Tower 1889.,When?,It was 1889.,It was 1901.,landmarks,PASS\n"
        "Tower 1889.,When?,It was 1901.,,landmarks,FAIL\n",
        encoding="utf-8",
    )
    out = srv.audit_batch("b.csv")
    assert out["analytics"]["judge"]["accuracy"] == 1.0
    assert out["analytics"]["ab"]["pairs"] == 1
    assert out["rows"][0]["rag_quadrant"] and any("passed" in f for f in out["findings"])
