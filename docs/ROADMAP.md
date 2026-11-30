# Roadmap

## Shipped

- **Core pipeline.** Claim extraction, per-claim verification with verbatim
  evidence, hallucination taxonomy (INTRINSIC, EXTRINSIC, ENTITY, TEMPORAL,
  NUMERIC, CITATION, LOGICAL).
- **Full RAG Triad.** Faithfulness, answer relevance and context relevance.
- **Five providers.** Gemini (current `google-genai` SDK), OpenAI, Anthropic,
  Grok, Groq, with one shared retry / back-off / error-mapping policy.
- **Parallel verification.** Claims are checked concurrently
  (`HH_MAX_WORKERS`, default 4).
- **Reliability.** Unreadable judge output is flagged as *unverified*
  instead of silently lowering the score.
- **Prompt-injection guard.** Data-tagged prompts; tags inside user text are
  neutralised.
- **Streamlit dashboard.** Single, A/B and batch modes; bring-your-own-key;
  compact reports and error cards; one-click examples.
- **File ingestion.** PDF context with page ranges; Excel / CSV / Google
  Sheet batches in two column layouts with per-row validation; CSV export.
- **Bengali support.** Language-preserving extraction, cross-lingual
  grounding, Bengali/ASCII numeral equivalence, rule-based checks for
  code-switching, Sadhu/Cholito register drift and mixed numerals.
- **MCP server.** `audit_answer`, `audit_pdf`, `audit_batch`,
  `check_bengali`, `list_providers`, sandboxed to one folder.
- **Batch analytics.** Key findings in plain words, pass / fail rates with
  95 % confidence intervals, score distribution, hallucination type Pareto,
  RAG failure attribution, per-category breakdown, A/B significance testing,
  and judge-vs-human agreement (Cohen's kappa).
- **Reports.** JSON, Excel and an HTML report that prints to PDF, for
  single, A/B and batch results, from the app and the CLI.
- **CLI.** Single and JSON-batch audits; exit code 2 on any FAIL, so it
  works as a CI gate.
- **Guided workflow.** In-app Guide page, one-click demo batch, model-call
  estimate before running, failure-isolated report sections, lazy downloads.
- **Tests.** Offline suite covering core, providers, ingestion, Bengali,
  MCP (incl. a real stdio round-trip), CLI and headless UI tests.

## Planned

- **CI quality gate.** GitHub Action running the golden dataset on every PR.
- **Dataset connectors.** Hugging Face datasets; Langfuse traces; write
  scores back to Google Sheets.
- **In-app human review.** Mark each claim right or wrong in the UI
  (row-level agreement via the Expected column is already shipped).
- **Bengali UI.** Full interface translation.
- **Caching.** Skip repeated (source, claim) pairs across a batch.
- **Batch cancel.** Background execution with a Stop button.

## Out of scope

- Local model inference: all inference is delegated to provider APIs.
- Fine-tuning: this tool evaluates models, it does not train them.
