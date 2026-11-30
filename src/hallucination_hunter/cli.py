"""Command-line interface for Hallucination Hunter.

Usage::

    hallucination-hunter --source "Paris is in France." \\
                         --question "Where is Paris?" \\
                         --answer "Paris is in Germany."
    hallucination-hunter --input examples/golden_dataset.json --output report.xlsx

``--output`` writes .json, .xlsx or .html (open in a browser, print to PDF).
``--input`` takes a JSON array of objects with ``source``, ``question`` and
``answer`` keys. Provider and model default to ``LLM_PROVIDER`` and
``<PROVIDER>_MODEL`` from the environment (or ``.env``), then built-ins.
Exit code: 0 on success, 1 on usage / input errors, 2 if any audit FAILs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from importlib.metadata import PackageNotFoundError, version

from hallucination_hunter.analytics import analyze
from hallucination_hunter.batch import run_batch
from hallucination_hunter.errors import HallucinationHunterError
from hallucination_hunter.exports import EXPORTERS, ExportMeta
from hallucination_hunter.ingest import BatchRow
from hallucination_hunter.models import AuditReport, AuditStatus, Verdict
from hallucination_hunter.pipeline import HallucinationHunter
from hallucination_hunter.providers import SUPPORTED_PROVIDERS

_SYMBOLS: dict[str, str] = {
    Verdict.ENTAIL.value: "✓",
    Verdict.CONTRADICT.value: "✗",
    Verdict.NEUTRAL.value: "~",
}
_BAR = "─" * 60


def _version() -> str:
    try:
        return version("hallucination-hunter")
    except PackageNotFoundError:  # running from a source checkout
        return "dev"


def _print_report(report: AuditReport) -> None:
    print(f"\n{_BAR}")
    print(f"  Status        {report.status.value}")
    print(f"  Faithfulness  {report.faithfulness_score:.3f}")
    if report.answer_relevance_score is not None:
        print(
            f"  Relevance     answer {report.answer_relevance_score:.2f}  "
            f"context {report.context_relevance_score or 0:.2f}"
        )
    print(
        f"  Claims        {report.supported_claims} supported  "
        f"{report.contradicted_claims} contradicted  {report.ungrounded_claims} ungrounded"
    )
    if report.unverified_claims:
        print(f"  Warning       {report.unverified_claims} claim(s) could not be checked")
    print(_BAR)
    for claim in report.claims:
        print(
            f"  [{_SYMBOLS.get(claim.verdict.value, '?')}] {claim.verdict.value:<12} {claim.claim}"
        )
        if claim.source_evidence:
            ev = claim.source_evidence
            print(f"       Evidence: {(ev[:77] + '…') if len(ev) > 80 else ev!r}")
    print(f"{_BAR}\n")


def _load_rows(path: str) -> list[BatchRow]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError("The input file must be a JSON array.")
    rows = []
    for i, ex in enumerate(data, 1):
        missing = [k for k in ("source", "question", "answer") if not str(ex.get(k, "")).strip()]
        rows.append(
            BatchRow(
                i,
                str(ex.get("source", "")),
                str(ex.get("question", "")),
                str(ex.get("answer", "")),
                problems=[f"missing {', '.join(missing)}"] if missing else [],
            )
        )
    return rows


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="hallucination-hunter",
        description="Automated hallucination detection for LLM outputs.",
    )
    p.add_argument("--input", metavar="FILE", help="JSON batch file to audit.")
    p.add_argument("--source", metavar="TEXT", help="Source document (single mode).")
    p.add_argument("--question", metavar="TEXT", help="Question asked of the LLM.")
    p.add_argument("--answer", metavar="TEXT", help="LLM answer to audit.")
    p.add_argument(
        "--provider",
        default=os.getenv("LLM_PROVIDER", "gemini"),
        choices=SUPPORTED_PROVIDERS,
        metavar="NAME",
        help=f"One of: {', '.join(SUPPORTED_PROVIDERS)}.",
    )
    p.add_argument("--model", default=None, metavar="ID", help="Model id (default per provider).")
    p.add_argument(
        "--output", metavar="FILE", help="Save the report: .json, .xlsx or .html (print to PDF)."
    )
    p.add_argument(
        "--api-key",
        default=None,
        metavar="KEY",
        help="Prefer the provider's env var; keys on the command line end up in shell history.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {_version()}")
    return p


def _save(path: str, result: object, meta: ExportMeta) -> None:
    """Write a report; the format follows the extension (.json, .xlsx, .html)."""
    ext = os.path.splitext(path)[1].lower().lstrip(".") or "json"
    if ext not in EXPORTERS:
        print(
            f"Unknown report type .{ext}; use .json, .xlsx or .html. Saving JSON.", file=sys.stderr
        )
        ext = "json"
    with open(path, "wb") as fh:
        fh.write(EXPORTERS[ext](result, meta))
    print(f"Saved to {path}")


def _run_batch_file(hunter: HallucinationHunter, path: str, output: str | None) -> int:
    try:
        rows = _load_rows(path)
    except (OSError, ValueError) as exc:
        print(f"Error: could not read {path}: {exc}", file=sys.stderr)
        return 1
    result = run_batch(hunter, rows, lambda d, t, label: print(f"  [{d}/{t}] {label}", flush=True))
    s = result.summary()
    print(
        f"\nBatch complete: {s['audited']}/{s['rows']} audited · PASS {s['pass']} · "
        f"WARNING {s['warning']} · FAIL {s['fail']} · errors {s['errors']} · skipped {s['skipped']}"
    )
    for r in result.rows:
        if r.error:
            print(f"  Row {r.row}: [{r.error.code}] {r.error.message}", file=sys.stderr)
    a = analyze(result)
    if a.audited:
        print(
            f"Pass rate {a.pass_rate.rate:.0%} (95% CI {a.pass_rate.ci_low:.0%}-{a.pass_rate.ci_high:.0%}) · "
            f"mean {a.mean:.2f} · p10 {a.p10:.2f}"
        )
    if output:
        _save(output, result, _meta(hunter))
    return 2 if s["fail"] else 0


def _meta(hunter: HallucinationHunter) -> ExportMeta:
    return ExportMeta(getattr(hunter, "provider_name", ""), getattr(hunter, "model_name", ""))


def _run_single(hunter: HallucinationHunter, args: argparse.Namespace) -> int:
    try:
        report = hunter.audit(
            source=args.source,
            question=args.question,
            answer=args.answer,
            progress_callback=lambda msg: print(f"  → {msg}", flush=True),
        )
    except HallucinationHunterError as exc:
        d = exc.detail
        print(f"Error: [{d.code}] {d.message}\n  {d.suggestion}", file=sys.stderr)
        return 1
    _print_report(report)
    if args.output:
        _save(args.output, report, _meta(hunter))
    return 2 if report.status is AuditStatus.FAIL else 0


def main(argv: list[str] | None = None) -> int:
    """Entry point registered as the ``hallucination-hunter`` script.

    ``.env`` is loaded when :mod:`hallucination_hunter.pipeline` is imported.
    """
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.input and not (args.source and args.question and args.answer):
        parser.print_help()
        return 1
    try:
        hunter = HallucinationHunter(api_key=args.api_key, provider=args.provider, model=args.model)
    except HallucinationHunterError as exc:
        print(f"Error: [{exc.detail.code}] {exc.detail.message}", file=sys.stderr)
        return 1
    print(f"\nHallucination Hunter {_version()}  ·  {args.provider} / {hunter.model_name}\n")
    if args.input:
        return _run_batch_file(hunter, args.input, args.output)
    return _run_single(hunter, args)


if __name__ == "__main__":
    sys.exit(main())
