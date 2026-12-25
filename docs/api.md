# API reference

Browser API calls use a Next.js same-origin App Router proxy for the existing Django `/api/...` paths. It forwards session and CSRF cookies, relays `Set-Cookie`, and normalizes paths to Django's trailing-slash routes. Direct local backend requests use `http://localhost:8000`. Unsafe cookie-authenticated requests require the `X-CSRFToken` header.

## Authentication

| Method and path | Access | Purpose |
|---|---|---|
| `GET /api/auth/csrf/` | Public | Set/read a CSRF token. |
| `POST /api/auth/login/` | CSRF protected | Establish a Django session using email and password. |
| `POST /api/auth/logout/` | Authenticated + CSRF | End the session. |
| `GET /api/auth/me/` | Authenticated | Return identity and server-authorized memberships. |
| `GET /api/workspaces/` | Authenticated | Return only the current user's memberships. |

A missing, logged-out or expired session receives `403` with `{"detail": "Authentication credentials were not provided."}` (DRF session authentication sends no `WWW-Authenticate` challenge, so it does not use `401`). The UI treats a `401`/`403` on a workspace request as a possible expiry: it re-checks `/api/auth/me/` and returns to the sign-in form if the session is gone. A workspace the user is not a member of returns `404`. Invalid credentials return `400` without setting a session cookie.

Create a local synthetic account using `setup_demo`; credentials are never supplied by the application.

For example, set `DEMO_USER_EMAIL` and `DEMO_USER_PASSWORD` in the local `.env` file before running `setup_demo`. The Gemini/OpenAI provider keys are consumed only by Django and the Celery worker; the browser receives no provider key.

## Documents

| Method and path | Access | Purpose |
|---|---|---|
| `GET /api/workspaces/{slug}/documents/` | Workspace member | List documents, active/latest versions and up to 20 recent version records. |
| `POST /api/workspaces/{slug}/documents/` | Workspace member + CSRF | Multipart upload with `file` and optional `title`; returns `202` and queued job/version IDs. |
| `GET /api/documents/{document_id}/` | Workspace member | Read a workspace-scoped document and its version history. |
| `POST /api/documents/{document_id}/versions/` | Workspace member + CSRF | Upload a new version without changing the active version immediately. |
| `POST /api/documents/{document_id}/retry/` | Workspace member + CSRF | Retry a failed or queued ingestion job, or one that has been processing for 10 minutes or more (its worker was killed). Otherwise 409. |
| `POST /api/documents/{document_id}/reprocess/` | Workspace member + CSRF | Create a new version from the active file and queue a fresh index. |
| `DELETE /api/documents/{document_id}/` | Workspace member + CSRF | Delete document rows and stored version files. |

Accepted types are PDF, TXT and Markdown (`.md`/`.markdown`), non-empty, at most 10 MiB. MIME, extension, PDF header and UTF-8 text encoding are checked at upload. Parsing verifies actual document content asynchronously. Scanned PDFs without extractable text fail with a safe code. Uploaded file bodies are never returned by a public media endpoint.

## Conversations and traces

| Method and path | Access | Purpose |
|---|---|---|
| `GET /api/workspaces/{slug}/conversations/` | Workspace member, own conversations | List up to 100 recent conversations. |
| `POST /api/workspaces/{slug}/conversations/` | Workspace member + CSRF | Create an empty conversation. |
| `GET /api/conversations/{conversation_id}/` | Creator and current workspace member | Read saved user/assistant message history and citations. |
| `POST /api/conversations/{conversation_id}/ask/` | Creator and current workspace member + CSRF | Ask a 3–2,000 character question; returns saved messages and request ID. |
| `GET /api/workspaces/{slug}/traces/` | Workspace member | Read up to 100 recent metadata-only request traces. |

Provider/configuration failures return a safe error code and HTTP `502`/`503`; raw provider responses and exceptions are not returned. An answer can include only chunk IDs from the actual authorized retrieval result. No evidence, insufficient evidence, or no valid citations result in an abstention.

The UI uses these same endpoints through the Next.js same-origin proxy. Workspace slugs and document IDs are identifiers, not authorization: each request resolves membership and filters data server-side.

## Health

`GET /healthz`, `GET /readyz` and the frontend `/api/health` remain available from M0.
