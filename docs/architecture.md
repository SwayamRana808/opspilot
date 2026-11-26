# OpsPilot architecture

OpsPilot is a **modular monolith**. Next.js is the browser UI and a same-origin API proxy. One Django REST Framework application owns sessions, workspace authorization, document metadata, conversations, orchestration, and persistence. A Celery worker runs the same backend code for asynchronous ingestion. PostgreSQL is the system of record and vector store; Redis is the Celery broker.

```mermaid
flowchart LR
  Browser[Browser] --> Web[Next.js App Router]
  Web -->|same-origin /api proxy| API[Django + DRF]
  API --> DB[(PostgreSQL + pgvector)]
  API --> Broker[(Redis)]
  Broker --> Worker[Celery worker]
  Worker --> DB
  Worker --> Storage[(Private local media volume)]
  API --> Storage
  API --> Provider[Independent generation and embedding adapters]
  Worker --> Provider
```

## Django modules

| Module | Responsibility |
|---|---|
| `workspaces` | Custom user, workspace and membership foundation (M0). |
| `accounts` | Session login/logout, CSRF token and current-user endpoints. |
| `documents` | Upload validation, version/job/chunk persistence, parsing, chunking and Celery task. |
| `retrieval` | Workspace and active-version filtered dense retrieval, evidence threshold, citation validation. |
| `llm` | Generation/embedding protocols, direct OpenAI and Gemini HTTP adapters, runtime composition, Pydantic response schema. |
| `assistant` | Conversation/message persistence, DocQA orchestration and metadata-only request traces. |
| `evaluations` | Synthetic versioned retrieval benchmark and chunking comparison. |

These modules share the same backend codebase, database and Compose deployment. They are code boundaries, not independently deployed services. Data Assistant/payment models and tools remain out of scope; M2 has not started.

## M1 request flows

### Upload and indexing

`authenticated member -> workspace-scoped upload -> extension/MIME/size/signature/UTF-8 validation -> private media storage -> DocumentVersion + IngestionJob -> on-commit Celery enqueue -> bounded parse -> fixed-size chunks -> provider embeddings -> one database transaction replaces chunks and activates the version`

PDF parsing uses `pypdf` and retains one-based page numbers. Markdown section headings are retained as metadata. Image-only/scanned PDFs are rejected as unextractable; OCR is deferred. Uploads are limited to 10 MiB and 250 PDF pages. These are local application limits, not claims about large-file scale.

Each document version has its own file, digest, ingestion job, embedding provider/model/dimensions, chunking configuration and chunks. A new version does not replace the active version until all chunks are stored successfully. The old active version remains queryable if a replacement fails. Task retries reuse the stable job/version IDs and replace that version's chunk rows inside one transaction. No HNSW/IVFFlat index is installed; exact cosine search is simpler for this small synthetic corpus and can be measured before adding an ANN index.

### Question and answer

`session user -> workspace membership check -> query embedding -> PostgreSQL cosine-distance search (workspace + active version) -> threshold -> direct provider Responses API -> Pydantic structured answer -> citation IDs intersected with retrieved IDs -> saved messages + metadata trace`

The UI reaches Django through a same-origin Next.js App Router proxy at `/api/*`. The route forwards the browser's session and CSRF cookies plus the `X-CSRFToken` header to Django, then relays upstream status, response data, and `Set-Cookie` headers. It normalizes Django API paths to a trailing slash without changing page URLs. This keeps session cookies and CSRF on one browser origin without adding a CORS service. Session authentication remains CSRF protected. The server derives workspace scope from membership; IDs supplied by the browser never expand that scope.

### LLM and embedding providers

Generation and embedding are selected independently by `LLM_PROVIDER` and `EMBEDDING_PROVIDER` (`gemini` or `openai`). `CompositeProvider` composes adapters behind the existing application boundary; orchestration remains injectable for tests. Gemini uses the official native REST API: `models/{model}:generateContent` with JSON response schema and `models/{model}:embedContent` with retrieval task types. Requests use finite httpx timeouts and bounded retries for timeouts, transport errors, rate limits, and server errors; authentication/configuration failures are safe non-retryable errors. Pydantic validates generated output regardless of provider. Keys are read only by Django backend and worker processes, never Next.js. Diagnostics record both selections as `generation+embedding`.

Gemini embedding requests explicitly ask for 1,536 values to match `VectorField(dimensions=1536)`, and adapter validation rejects any mismatched or non-finite vector. The corpus embedding space must be homogeneous: changing embedding provider, model, task configuration, or dimensions requires re-embedding and re-indexing the entire document corpus before querying it. Never mix vectors from incompatible embedding spaces in one index. OpenAI adapters remain available as optional providers.

Configure `LLM_PROVIDER=gemini`, `EMBEDDING_PROVIDER=gemini`, `GEMINI_API_KEY`, `GEMINI_GENERATION_MODEL` (default `gemini-3.5-flash-lite`) and `GEMINI_EMBEDDING_MODEL` (default `gemini-embedding-001`) in the backend `.env`. Leave the key empty to disable live calls. OpenAI can be selected independently with its existing `OPENAI_API_KEY`, model and base URL settings. Provider endpoints and schema follow Google's [Gemini API generation documentation](https://ai.google.dev/gemini-api/docs) and [embedding documentation](https://ai.google.dev/gemini-api/docs/embeddings); model availability and free-tier quotas vary by account and region.

There is no LangChain, LlamaIndex, arbitrary SQL, or model-controlled tool execution.

Retrieval uses cosine distance and a configurable provisional threshold (`RAG_MAX_COSINE_DISTANCE`, default `0.45`). The default has not been calibrated against a live model or independently reviewed set. Answers with no evidence or no valid citation abstain. The model’s returned citation IDs are checked against the retrieved evidence before any answer is displayed.

## Data and privacy boundaries

- Original uploads live in the Compose `uploaded_media` volume and are not exposed by a public media URL.
- Document and conversation queries are filtered server-side by workspace membership; conversations are additionally scoped to their creating user.
- Trace rows retain model/config identifiers, chunk IDs, distances, timings, token counts when reported, and safe error codes. They do not retain prompts or source excerpts.
- Source excerpts are returned only in the authorized answer response and are persisted in the user's conversation as citation context.
- The configured generation adapter sends the question, a bounded recent conversation history, and retrieved source excerpts to the configured provider. Configure only a provider/account suitable for synthetic portfolio data.
- All checked-in procedure documents and evaluation cases are fictional. Never add confidential business material, customer records, or real payment information.

## Deferred or limited

- Data Assistant and typed payment tools: M2.
- Independent human review of the synthetic evaluation labels, systematic live-provider retrieval/generation scoring, and judge calibration: incomplete; see [evaluation notes](evaluation.md). A small live Gemini DocQA smoke run has been completed, but it is not a quality benchmark.
- Rate limiting, production object storage, malware scanning, OCR, streaming, enterprise identity, and deployment hardening: later security/product work.
