"""Hallucination Hunter as an MCP (Model Context Protocol) server.

Lets any MCP client (Claude Desktop, Claude Code, Cursor, ...) audit LLM
answers for hallucinations as a tool call.

Run::

    hallucination-hunter-mcp            # stdio transport

Tools
-----
* ``audit_answer``   - audit one answer against a pasted source.
* ``audit_pdf``      - audit one answer against a PDF (optional page range).
* ``audit_batch``    - audit an .xlsx / .csv file (same layouts as the UI).
* ``check_bengali``  - rule-based Bengali checks; no API key, no cost.
* ``list_providers`` - providers, models, and which keys are configured.

Configuration (environment variables)
-------------------------------------
* ``LLM_PROVIDER``     default provider (``gemini`` if unset)
* ``<PROVIDER>_MODEL`` default model per provider, e.g. ``GEMINI_MODEL``
* ``GEMINI_API_KEY`` / ``OPENAI_API_KEY`` / ``ANTHROPIC_API_KEY`` /
  ``XAI_API_KEY`` / ``GROQ_API_KEY``
* ``HH_MCP_ROOT``      the only folder file tools may read
  (default: the directory the server starts in)

Security
--------
* API keys come from the environment only; tool arguments never carry
  keys, and no tool ever returns a key.
* File tools are confined to ``HH_MCP_ROOT`` (path traversal and symlink
  escapes are rejected) and to the extensions .pdf / .xlsx / .csv.
* The same size, page, and row limits as the web UI apply.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from hallucination_hunter.bengali import check_answer
from hallucination_hunter.errors import HallucinationHunterError
from hallucination_hunter.ingest import (
    MAX_BATCH_ROWS,
    BatchLayout,
    IngestError,
    load_table,
    parse_batch,
    read_pdf,
)
from hallucination_hunter.pipeline import HallucinationHunter, provider_env_key
from hallucination_hunter.providers import PROVIDER_MODELS, SUPPORTED_PROVIDERS

try:  # mcp >= 2.0
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

_DEFAULT_MODELS = {
    "gemini": "gemini-2.5-flash-lite",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-haiku-4-5",
    "grok": "grok-3-mini",
    "groq": "llama-3.3-70b-versatile",
}
_ALLOWED_EXT = {".pdf", ".xlsx", ".csv"}

server = _Server(
    "hallucination-hunter",
    instructions=(
        "Audit LLM answers for hallucinations against a source document. "
        "Each claim in the answer is checked as ENTAIL / CONTRADICT / NEUTRAL "
        "and the result includes a faithfulness score (PASS >= 0.85, FAIL < 0.50). "
        "Use check_bengali for free Bengali language checks. "
        "File paths must be inside the server's allowed folder."
    ),
)


class ToolInputError(ValueError):
    """Bad tool input. The message is safe to show the caller."""


# ------------------------------------------------------------------ #
# Helpers                                                              #
# ------------------------------------------------------------------ #

def _root() -> Path:
    return Path(os.getenv("HH_MCP_ROOT") or os.getcwd()).resolve()


def safe_path(path: str) -> Path:
    """Resolve ``path`` inside the allowed root, or raise ToolInputError."""
    if not path or "\x00" in path:
        raise ToolInputError("A file path is required.")
    root = _root()
    p = Path(path)
    p = (p if p.is_absolute() else root / p).resolve()  # resolves symlinks too
    if p != root and root not in p.parents:
        raise ToolInputError(f"Path is outside the allowed folder ({root}).")
    if p.suffix.lower() not in _ALLOWED_EXT:
        raise ToolInputError("Only .pdf, .xlsx and .csv files are allowed.")
    if not p.is_file():
        raise ToolInputError(f"File not found: {p.name}")
    return p


def _resolve(provider: str | None, model: str | None) -> tuple[str, str]:
    prov = (provider or os.getenv("LLM_PROVIDER") or "gemini").lower().strip()
    if prov not in SUPPORTED_PROVIDERS:
        raise ToolInputError(f"Unknown provider {prov!r}. Use one of: {', '.join(SUPPORTED_PROVIDERS)}.")
    mdl = model or os.getenv(f"{prov.upper()}_MODEL") or _DEFAULT_MODELS[prov]
    if not os.getenv(provider_env_key(prov)):
        raise ToolInputError(
            f"No API key for {prov}. Set {provider_env_key(prov)} in the MCP server's env."
        )
    return prov, mdl


@lru_cache(maxsize=8)
def _hunter(provider: str, model: str) -> HallucinationHunter:
    return HallucinationHunter(provider=provider, model=model)


def _error(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, HallucinationHunterError):
        d = exc.detail
        return {"error": {"code": d.code, "message": d.message,
                          "suggestion": d.suggestion, "retry_safe": d.retry_safe}}
    return {"error": {"code": "HH-INPUT", "message": str(exc), "suggestion": "", "retry_safe": False}}


def _report(report: Any, expected_language: str) -> dict[str, Any]:
    out = report.to_dict()
    bn = check_answer(report.answer, expected_language, report.source)
    if bn.relevant:
        out["language_checks"] = bn.to_dict()
    return out


def _run(fn, *args, **kwargs) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except (ToolInputError, IngestError, HallucinationHunterError) as exc:
        return _error(exc)


# ------------------------------------------------------------------ #
# Tools                                                                #
# ------------------------------------------------------------------ #

@server.tool()
def audit_answer(
    source: str,
    question: str,
    answer: str,
    expected_language: str = "auto",
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Audit one LLM answer against a source text.

    Args:
        source: Ground-truth context the answer must be grounded in.
        question: The question that was asked.
        answer: The LLM answer to audit.
        expected_language: "auto", "bn" (Bengali only) or "en".
        provider: gemini | openai | anthropic | grok | groq (default: LLM_PROVIDER).
        model: Model id (default: <PROVIDER>_MODEL or a built-in default).
    """
    def go() -> dict[str, Any]:
        prov, mdl = _resolve(provider, model)
        rep = _hunter(prov, mdl).audit(source=source, question=question, answer=answer)
        return _report(rep, expected_language)
    return _run(go)


@server.tool()
def audit_pdf(
    pdf_path: str,
    question: str,
    answer: str,
    first_page: int = 1,
    last_page: int | None = None,
    expected_language: str = "auto",
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Audit one LLM answer against a PDF (text-based, not scanned).

    Args:
        pdf_path: Path inside the allowed folder (relative paths are resolved there).
        question: The question that was asked.
        answer: The LLM answer to audit.
        first_page: First page to use as context (1-based).
        last_page: Last page (inclusive). Default: last page of the PDF.
        expected_language: "auto", "bn" or "en".
    """
    def go() -> dict[str, Any]:
        prov, mdl = _resolve(provider, model)
        pdf = read_pdf(safe_path(pdf_path).read_bytes())
        text = pdf.text(first_page, last_page)
        rep = _hunter(prov, mdl).audit(source=text, question=question, answer=answer)
        out = _report(rep, expected_language)
        out["context"] = {"pages": f"{first_page}-{last_page or pdf.page_count}",
                          "page_count": pdf.page_count, "chars": len(text)}
        return out
    return _run(go)


@server.tool()
def audit_batch(
    table_path: str,
    layout: str = "context_in_file",
    shared_context: str = "",
    context_pdf_path: str | None = None,
    expected_language: str = "auto",
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Audit every row of an .xlsx or .csv file. Row 1 is a header.

    Layouts:
      - "context_in_file": A=Context, B=Prompt, C=Response, D=Response B (optional)
      - "shared_context":  A=Prompt, B=Response, C=Response B (optional);
        context from `shared_context` text or `context_pdf_path`.

    Returns a summary plus one compact result per row (full claim detail is
    omitted to keep responses small; use audit_answer for a single row).
    Max 50 rows. Stops early if the API key is rejected.
    """
    def go() -> dict[str, Any]:
        try:
            lay = BatchLayout(layout)
        except ValueError:
            raise ToolInputError(
                "layout must be 'context_in_file' or 'shared_context'."
            ) from None
        prov, mdl = _resolve(provider, model)
        ctx = shared_context
        if context_pdf_path:
            ctx = read_pdf(safe_path(context_pdf_path).read_bytes()).text()
        path = safe_path(table_path)
        rows = parse_batch(load_table(path.read_bytes(), path.name), lay, ctx)
        hunter = _hunter(prov, mdl)

        results: list[dict[str, Any]] = []
        stopped = False
        for row in rows:
            item: dict[str, Any] = {"row": row.row}
            if not row.ok:
                item["skipped"] = "; ".join(row.problems)
                results.append(item)
                continue
            for side, ans in (("A", row.answer), ("B", row.answer_b)):
                if not ans or stopped:
                    continue
                try:
                    rep = hunter.audit(source=row.source, question=row.question, answer=ans)
                except HallucinationHunterError as exc:
                    item[side] = _error(exc)
                    if exc.detail.code.startswith("HH-AUTH"):
                        stopped = True
                    continue
                entry = {"status": rep.status.value,
                         "score": round(rep.faithfulness_score, 3),
                         "contradicted": rep.contradicted_claims,
                         "ungrounded": rep.ungrounded_claims,
                         "hallucination_types": [t.value for t, v in rep.hallucination_summary().items() if v]}
                bn = check_answer(ans, expected_language, row.source)
                if bn.relevant and not bn.passed:
                    entry["language_flags"] = bn.flags
                item[side] = entry
            if stopped and "A" not in item:
                item["skipped"] = "Batch stopped: API key rejected."
            results.append(item)

        scores = [r["A"]["score"] for r in results if isinstance(r.get("A"), dict) and "score" in r["A"]]
        statuses = [r["A"].get("status") for r in results if isinstance(r.get("A"), dict)]
        return {
            "summary": {
                "rows": len(results),
                "audited": len(scores),
                "avg_score": round(sum(scores) / len(scores), 3) if scores else None,
                "pass": statuses.count("PASS"),
                "warning": statuses.count("WARNING"),
                "fail": statuses.count("FAIL"),
                "stopped_early": stopped,
                "row_limit": MAX_BATCH_ROWS,
            },
            "rows": results,
        }
    return _run(go)


@server.tool()
def check_bengali(text: str, expected_language: str = "auto", source: str = "") -> dict[str, Any]:
    """Rule-based Bengali checks. No API key, no cost, instant.

    Detects language mix, code-switching (English words in a Bengali-only
    answer; acronyms like AI/PDF are allowed), Sadhu vs Cholito register
    drift, and mixed Bengali/ASCII numerals.

    Args:
        text: Text to check (usually an LLM answer).
        expected_language: "auto", "bn" or "en". With "auto", a Bengali
            `source` makes Bengali the expected language.
        source: Optional source text used by "auto".
    """
    return check_answer(text, expected_language, source or None).to_dict()


@server.tool()
def list_providers() -> dict[str, Any]:
    """Supported providers, their models, default model, and whether an API
    key is configured (true/false only; keys are never returned)."""
    return {
        "default_provider": (os.getenv("LLM_PROVIDER") or "gemini").lower(),
        "allowed_folder": str(_root()),
        "providers": {
            p: {
                "models": list(PROVIDER_MODELS.get(p, {})),
                "default_model": os.getenv(f"{p.upper()}_MODEL") or _DEFAULT_MODELS[p],
                "key_configured": bool(os.getenv(provider_env_key(p))),
            }
            for p in SUPPORTED_PROVIDERS
        },
    }


def main() -> None:
    """Entry point for ``hallucination-hunter-mcp`` (stdio transport)."""
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    server.run()


if __name__ == "__main__":
    main()
