# Architecture

## Design principles

1. **Provider-agnostic core.** Only `providers/` imports LLM SDKs. Adding a
   vendor is one small file; retry, back-off and error mapping are inherited
   from `LLMProvider`.
2. **Pure domain models.** `models.py` has no I/O and depends only on Pydantic.
3. **No silent failures.** A claim the judge could not check is marked
   `verified=False` and surfaced in every report. Relevance and taxonomy are
   informational and non-fatal; their failure never fails an audit.
4. **Untrusted input stays data.** Every judge prompt wraps user text in
   data tags (`prompts.fence`) and tells the model to ignore instructions
   inside them.
5. **One implementation per job.** The UI, MCP server and CLI share one
   batch runner (`batch.py`) and one ingestion module (`ingest.py`).
6. **Failure isolation in the UI.** Every report section and batch tab runs
   inside `components.guard`: if one part fails it shows a one-line error
   and the rest of the page still renders. Streamlit's own rerun/stop
   signals derive from `BaseException`, so the guard never swallows them.
7. **Do work only when asked.** Downloads are built lazily (only on click,
   without rerunning the page); analytics are pure and fast (milliseconds
   for 50 rows).
8. **Session-private caches.** Parsed PDFs and Google Sheets are memoised in
   `st.session_state` (`components.session_cache`), never in `st.cache_data`,
   which a hosted app would share across all visitors.
9. **Test-first, offline.** Every module, the Streamlit UI (AppTest) and the
   MCP protocol (real stdio client) are tested with a fake provider.

## Module map

```
   app.py (Streamlit)          mcp_server.py (MCP tools)        cli.py
        │ ui/* (audit, guide, about)   │                          │
        └──────────────┬───────────────┴──────────────┬───────────┘
                       │                              │
                  ingest.py  ──────────────▶  batch.py (run_batch)
           (PDF, XLSX, CSV, Sheets,                   │
            validation, limits)                       ▼
                                          pipeline.py  HallucinationHunter
                                                      │
              ┌───────────────┬───────────────┬──────┴────────┬───────────────┐
              ▼               ▼               ▼               ▼               ▼
        extraction.py  verification.py   taxonomy.py    relevance.py     metrics.py
        (claims)       (per claim)       (types)        (triad 2-3)      (scores)
              └───────────────┴───────┬───────┴───────────────┘
                                      ▼
                         prompts.py (injection guard)
                                      ▼
                 providers/  base.py (retry, back-off, error mapping)
                 gemini · openai (+ OpenAI-compatible: grok, groq) · anthropic

   analytics.py  batch statistics (pure functions over BatchResult): Wilson CIs,
                 distribution, type Pareto, RAG failure attribution, per-category,
                 A/B sign test + bootstrap CI, judge-vs-human kappa, insights
   exports.py    JSON / Excel / HTML(-> PDF) reports for single, A/B and batch
   bengali.py    rule-based language checks (no LLM), used by UI, MCP
   models.py   AuditReport, ClaimResult, ... (no I/O)
   errors.py   typed errors with stable HH-* codes
```

## Data flow of one audit

1. `HallucinationHunter.audit(source, question, answer)` validates input lengths.
2. **Extraction**: one call splits the answer into atomic claims, in the
   answer's own language.
3. **Verification**: one call per claim (ENTAIL / CONTRADICT / NEUTRAL with a
   verbatim evidence quote). Calls run in a thread pool
   (`HH_MAX_WORKERS`, default 4). **Relevance** is scored in the same pool.
4. **Taxonomy**: one call per non-ENTAIL claim, also in parallel.
5. **Metrics**: faithfulness = mean claim score; status from thresholds
   (PASS ≥ 0.85, WARNING ≥ 0.50).

LLM calls per audit: `1 + claims + failed claims + 1`.

## Adding a provider

1. Create `providers/<name>.py`. Subclass `LLMProvider` (or
   `OpenAICompatibleProvider` and just set `base_url`).
2. Implement `name` and `_send(prompt) -> str`; optionally `_error_kind(exc)`
   to map SDK exceptions to `"auth"` / `"rate"`.
3. Register it in `providers/__init__.py` (`_REGISTRY`, `PROVIDER_MODELS`,
   `PROVIDER_DEFAULT_MODELS`) and its key in `pipeline.PROVIDER_ENV_KEYS`.

## Limits

| Limit | Value | Where |
|-------|-------|-------|
| Source / question / answer | 10,000 / 1,000 / 5,000 chars | `errors.py` |
| PDF | 10 MB, 200 pages | `ingest.py` |
| Batch file | 5 MB, 50 rows | `ingest.py` |
| Parallel judge calls | 4 (env `HH_MAX_WORKERS`) | `pipeline.py` |

## Analytics definitions

| Metric | Definition |
|--------|------------|
| Pass / fail rate CI | 95 % Wilson score interval |
| p10 | 10th percentile of faithfulness (linear interpolation) |
| RAG quadrant | context relevance ≥ 0.5 = retrieval OK; faithfulness ≥ 0.85 = generation OK |
| A/B significance | exact two-sided sign test on non-tied pairs; mean B − A with a seeded percentile bootstrap (2,000 resamples) |
| Judge agreement | positive class = hallucination; judge "flags" a row when status is WARNING or FAIL; Cohen's kappa labelled with Landis & Koch bands |

## Known limits

- Batch runs are synchronous inside a Streamlit session; there is no
  in-app cancel (the browser's Stop button ends the run).
- Bengali register detection uses high-precision word lists; it can miss
  rare forms but should rarely flag correct text.

## Security model

- **Keys.** Web UI: typed per session into `st.session_state`, never written to
  disk. CLI / MCP: read from environment variables or `.env` (git-ignored).
  The MCP server never accepts a key as a tool argument and never returns one.
- **Data.** Audit inputs are sent to the chosen provider. Do not paste
  credentials or personal data unless that provider's data policy is acceptable.
- **Uploads.** Processed in memory, size-capped, spreadsheet formulas never
  evaluated, CSV exports guarded against formula injection.
- **Network.** The only URL the app fetches itself is a validated
  `https://docs.google.com/spreadsheets/...` export link.
- **MCP files.** Readable only inside `HH_MCP_ROOT`, only `.pdf/.xlsx/.csv`;
  traversal and symlink escapes are rejected.
- **Prompt injection.** See design principle 4.
