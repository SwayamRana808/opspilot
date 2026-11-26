# OpsPilot implementation plan and execution record

## Controlling references

The local build prompt, product brief and project overview informed implementation but are intentionally excluded from the public repository by `.gitignore`. This plan captures the implementation decisions and status needed by contributors.

## Product and safety scope

OpsPilot is a portfolio demo, not a financial system. It does not initiate payments, payouts, refunds or account changes. All checked-in procedures/questions are fictional. No confidential third-party data or code is used. The Data Assistant, typed payment tools, MCP, LangGraph, microservices and live customer data are outside M1.

## Repository structure

```text
opspilot/
├── .github/workflows/ci.yml   # backend tests on PostgreSQL/pgvector; frontend test/lint/typecheck/build
├── backend/
│   ├── apps/
│   │   ├── accounts/          # session login, logout, CSRF, identity
│   │   ├── assistant/         # conversations, messages, traces, ask API
│   │   ├── documents/         # upload, versions/jobs/chunks, parser, Celery task
│   │   ├── evaluations/       # offline retrieval benchmark and command
│   │   ├── llm/               # provider protocol, Gemini/OpenAI adapters, schema
│   │   ├── retrieval/         # active-version/workspace search and citations
│   │   └── workspaces/        # custom user, workspace, membership, demo setup
│   ├── config/                # Django settings/URLs/Celery
│   ├── synthetic_data/
│   │   ├── documents/         # four fictional procedure fixtures
│   │   ├── evals/             # 30-case DocQA dataset
│   │   └── northstar_payments_policy_smoke.pdf  # five-page live smoke fixture
│   ├── results/generated/     # actual evaluation report (checked in)
│   ├── requirements*.txt
│   └── manage.py
├── docs/                      # local setup, plan, architecture, API, security, evaluation
├── frontend/
│   ├── app/                   # App Router page, /api proxy route, health route
│   ├── lib/                   # same-origin Django proxy
│   └── tests/                 # proxy unit tests (Node test runner)
├── local-only/                # ignored by Git: manual checks, debug scripts, private notes
├── docker-compose.yml         # Postgres/pgvector, Redis, API, worker, frontend
├── .env.example
├── .gitattributes
└── README.md
```

## Architecture and technology decisions

- **Modular monolith:** one Django backend remains authoritative for API, authorization, persistence and orchestration. Celery is a worker process running the same backend code. No feature-specific microservices were introduced.
- **Django/DRF:** keeps the custom email-based user, workspace membership checks, serializers and ORM in the required backend stack.
- **PostgreSQL/pgvector:** stores relational domain state and 1,536-dimensional cosine vectors in the same database. The vector extension migration is applied before chunk use. No approximate index was added before a corpus requires measurement.
- **Celery/Redis:** ingestion is asynchronous. Jobs have stable version IDs, bounded transient retries, idempotent chunk replacement, and a transactional active-version switch.
- **Next.js/Tailwind:** the interactive library/chat UI is served on the existing Next.js app. A same-origin Next.js App Router proxy forwards `/api/*` requests to Django, including session cookies and CSRF headers; API fetches are non-cacheable to prevent stale authentication redirects. No CORS service was added.
- **Direct provider boundary:** `httpx` adapters call the Gemini native REST API or OpenAI API behind independent generation and embedding `Protocol` interfaces. Pydantic validates structured output; tests inject providers. API keys/models remain environment configuration. LangChain/LlamaIndex are not used.
- **Upload safety:** M1 accepts PDF/TXT/Markdown, caps uploads at 10 MiB and PDFs at 250 pages, and validates extension, MIME, PDF signature/parseability and UTF-8 text. Files are kept in a private local Docker volume; OCR and object storage are deferred.
- **Retrieval:** exact PostgreSQL cosine search filters both workspace ID and active document version. The default distance threshold of `0.45` is provisional and not calibrated. Unknown or ungrounded answers abstain; citation IDs must match returned evidence.
- **Evaluation:** two distinct chunking approaches are compared offline with a deterministic signed token-hash vectorizer. Its metrics are real for that baseline, not production embedding/generation scores. Expected passage labels still need independent human review.
- **Observability:** traces keep request/model/prompt configuration, chunk IDs/distances, timings, provider-reported token usage and safe error codes. They omit raw prompts and source excerpts.

See [architecture](architecture.md), [API](api.md), [security](security.md), and [evaluation](evaluation.md) for detailed decisions and contracts.

## M0 — Foundation

**Status: complete before this M1 implementation.** The custom user, workspace/membership, permission-scoped workspace endpoint, health/readiness endpoints, Docker services, Celery/Redis, CI and README are preserved. The M0 PostgreSQL test run previously passed 17 tests. M1 added apps and migrations without replacing the M0 workspace model or health endpoints.

## M1 — Working DocQA vertical slice

Implemented:

1. Session login/logout with CSRF and workspace selection.
2. Workspace-scoped PDF/TXT/Markdown upload, versioning, private local storage, history, retry, reprocess and delete APIs.
3. Asynchronous parse/chunk/embed/index task with bounded retry, idempotency and safe active-version activation.
4. Direct provider adapter, pgvector dense retrieval, workspace/active-version filters, structured grounded answer, citation validation and abstention.
5. Tailwind document library, processing status, conversation history, knowledge chat, expandable citations, error/empty states and recent metadata-only traces.
6. Synthetic procedures, 30 labeled cases, deterministic retrieval comparison, tests and API/security/architecture/evaluation documentation.

Deferred or incomplete within M1: independent human review of the expected passage labels; systematic live retrieval/generation quality scoring; calibrated evidence threshold; OCR; provider streaming; production identity/rate limits/object storage. A small live Gemini provider and end-to-end DocQA smoke validation has passed, but it does not establish general quality or performance. No performance or model-quality claim is made for deferred items.

## Verification record

Commands/checks run for the current implementation:

| Check | Actual result |
|---|---|
| Python compilation | `python -m compileall -q backend` passed. |
| Django checks | `manage.py check` passed with no issues. |
| Migration drift | `manage.py makemigrations --check --dry-run` reported no changes. |
| PostgreSQL schema | `migrate --noinput` reported no migrations to apply; `migrate --check` passed. `documents.0001`, `documents.0002`, and `assistant.0001` are applied. |
| PostgreSQL vector extension | `vector` extension version `0.8.1`. |
| Full backend suite | Earlier M1 baseline: **44 passed in 12.36 seconds** against PostgreSQL/pgvector. After Gemini provider integration: **51 passed in 11.315 seconds**. The latter includes M0/M1 behavior and provider changes. |
| Local evaluation/provider unit subset | 8 passed in 0.91 seconds. |
| Frontend lint | `npm run lint` passed. |
| Frontend type-check | `npm run typecheck` passed. |
| Frontend production build | Passed in the Node 22 container with `NODE_ENV=production`; root and not-found routes are static, health route is dynamic. |
| Compose services | All five report healthy: database, Redis, backend, worker and frontend. |
| HTTP health/proxy | Backend `/healthz` and `/readyz`: 200; frontend `/`, `/api/health`, and same-origin `/backend/healthz`: 200. |
| Redis/Celery | Redis returned `PONG`; Celery inspect ping returned `pong`, one worker online. |
| Upload storage | Running non-root backend successfully wrote/read/deleted a disposable file in the named media volume. |
| Synthetic retrieval run | 30 cases/four sources. Fixed chunker: Recall@5 `0.93`, MRR@5 `0.628`, 3 partial/missed-evidence cases. Structure-aware: Recall@5 `0.96`, MRR@5 `0.738`, 2 partial/missed-evidence cases. Both had 0/5 threshold positives for unanswerable cases in this lexical-only baseline. See the actual report at `backend/results/generated/docqa-retrieval-v1.json`. |
| Generation-quality evaluation | No systematic quality scoring; labels are not independently reviewed. A small live Gemini generation and end-to-end citation/abstention smoke run is documented below and in `docs/evaluation.md`. |

During verification, the first PostgreSQL run had three test-fixture/task-direct-call failures; those were corrected and the final 44-test run passed. The host uses Node 22.11.0, below the documented local build floor; the production build passed in the supported Node 22 container. No feature milestone after M1 has started.

## Gemini provider integration verification (2026-11-26)

- Implemented independently selected Gemini generation and embedding providers; retained OpenAI adapters.
- Current default configuration is `gemini-3.5-flash-lite` generation and `gemini-embedding-001` embeddings. Gemini embedding requests use 1,536 dimensions and normalize the resulting vectors for cosine retrieval.
- Full PostgreSQL/pgvector suite on the current implementation: **51 passed in 11.315 seconds**. Focused provider suite: **11 passed**. Django system checks, migrations check, Python compilation, `/healthz` and `/readyz` passed. All five Compose services reported healthy.
- Runtime configuration inspection did not expose secret values. Backend and worker both reported the Gemini key configured and both provider selections were Gemini; frontend had neither Gemini key variable configured.
- Live synthetic smoke: Gemini generation HTTP 200 (5,109.2 ms provider latency; 94 input and 59 output tokens), valid Pydantic answer; embedding HTTP 200 (1,096.1 ms), 1,536 dimensions and L2 norm `1.000000000`; PostgreSQL stored/retrieved the vector at cosine distance `0.000000000`, then dropped the temporary table.
- Mocked provider error suite: **11 passed**, covering auth rejection, 429 retry, timeout and malformed responses. An actual generation call first returned 400 because Gemini rejected the Pydantic `additionalProperties` schema keyword; the adapter now omits it on the wire while retaining local Pydantic validation.
- That provider smoke stage did not include PDF ingestion. A separate full synthetic DocQA smoke was later run as recorded below. See [provider smoke notes](evaluation.md#gemini-provider-smoke-verification-2026-11-26).

## First end-to-end Northstar DocQA verification (2026-11-26)

- Generated `backend/synthetic_data/northstar_payments_policy_smoke.pdf`: five fictional pages. Expected settlement, retry, reconciliation and escalation facts are on pages 1, 2, 3 and 4 respectively; page 5 is intentionally unrelated. The expected answers are listed in [evaluation.md](evaluation.md#first-end-to-end-northstar-docqa-validation-2026-11-26).
- Used the application's CSRF/login/workspace/document/conversation/ask HTTP routes with a synthetic authenticated owner. Upload returned HTTP 202. Celery jobs for both uploaded sources succeeded on attempt 1. The PDF version reached `ready`, active; extraction produced five page-tagged chunks. A separate unrelated facilities Markdown source added three more chunks.
- PostgreSQL stored eight live Gemini embeddings in `vector(1536)`; `vector_dims` returned 1,536 for all eight. Model/provider metadata was `gemini-embedding-001` / `gemini` on both indexed versions.
- With top-k 5 and existing cosine-distance threshold 0.45 unchanged, all three answerable queries ranked their expected page first. Gemini generated three Pydantic-validated answers; all citations matched retrieved chunk IDs, document ID and expected page. Each trace included unrelated chunks among its top five, demonstrating ranking over a corpus larger than top-k.
- Three absent questions returned HTTP 200 abstentions with no citations and no generation call; all retrieved distances exceeded 0.45. Separate attempts intermittently failed before retrieval with safe HTTP 502 `invalid_provider_response`; a sanitized immediate direct embedding retry returned HTTP 200 with 1,536 finite values. The exact failed payload was not captured, so root cause remains unknown.
- Workspace isolation passed: the second synthetic user received HTTP 404 for the document, primary-workspace document listing and another user's conversation ask. No provider call occurred for denied attempts.
- Full per-query retrieved IDs, pages, distances/similarities, generated answers, token counts, abstentions and failures are recorded in [evaluation.md](evaluation.md#first-end-to-end-northstar-docqa-validation-2026-11-26). No M2 work was started.
