# Security and privacy

This is a local portfolio demo, not a production security certification. M1 implements the following controls:

- **Authentication:** Django session cookies, HttpOnly session cookie, SameSite=Lax, and CSRF tokens for login, logout and authenticated mutations. The frontend uses a same-origin Next.js proxy route (`frontend/app/api/[...path]/route.ts`), so the session cookie stays first-party and API credentials are not placed in local storage. The proxy forwards the browser's `Origin`, so Django checks it against `DJANGO_CSRF_TRUSTED_ORIGINS` in addition to the CSRF token. Session and CSRF cookies are marked `Secure` whenever `DJANGO_DEBUG` is false (override with `DJANGO_SECURE_COOKIES=true|false`).
- **Workspace authorization:** workspace resolution requires a `WorkspaceMembership`; document, version, conversation, retrieval and trace access is scoped in server-side querysets. The model does not accept a caller-supplied workspace ID as proof of access.
- **Upload limits:** only PDF/TXT/Markdown, max 10 MiB, non-empty, extension/MIME checks, PDF magic header, and UTF-8 text validation. Parsing is bounded to 250 PDF pages; unsupported scanned PDFs fail without OCR.
- **Storage:** uploads are saved under random version UUIDs in the local private Compose volume. No public media route is configured. Delete removes stored versions after the database transaction commits.
- **Ingestion consistency:** stable version/job identifiers, unique version/chunk constraints, bounded retries for transient provider/network errors, and transactional chunk replacement plus version activation. A failed replacement does not activate over the previous version.
- **Retrieval and prompt boundary:** cosine retrieval is filtered by workspace and active version. Retrieved text is labeled untrusted evidence and cannot grant tools or change system policy. Citation references are checked against the evidence actually retrieved.
- **Provider boundary:** API key is environment-only; calls have finite timeouts and bounded retries; provider errors are mapped to safe codes. Provider HTTP payloads contain synthetic questions/documents in this project. Do not configure real user data or secrets as source material.
- **Secret handling:** `.env`, other `.env.*` files and common local credential files are ignored by Git; `.env.example` contains blank key fields and local-only placeholder credentials. Provider keys are passed only to backend and worker containers and are not exposed to Next.js browser code. Ignore rules do not remove files already tracked, so check the staging area before a public release.
- **Trace minimization:** traces store IDs, scores, models, timings, usage if reported, and safe error codes, but not raw prompts or document excerpts. Conversation messages intentionally persist user questions, model answers, and their citations.
- **Synthetic scope:** checked-in fixtures are fictional. There are no payment mutations, refunds, account actions, arbitrary SQL, or confidential third-party material.

## Remaining security work

Before any non-local deployment, add a production identity/secrets strategy, request and upload rate limits, malware/content scanning, external private object storage, HTTPS/HSTS settings, operational backup/retention policy, provider data-processing review, and independent security testing. The default cosine threshold has not been calibrated for production use. The app has no OCR for scanned PDFs and no per-workspace administrator interface for membership management.

## Publication audit (2026-11-27)

Performed before the first public commit. Secret values were never printed.

- **Credential scan:** every file that Git would publish was searched for each non-placeholder value in the local `.env` (provider key, demo account, database URL) and for Google/OpenAI/GitHub/AWS key shapes, bearer tokens, private-key blocks and session/CSRF cookie values. No credential was found outside `.env`. The only match was the placeholder `DATABASE_URL`, identical in `.env.example`.
- **Publish set:** simulated with `git add` in a scratch copy: 116 files. `.env`, `.env.*` (except `.env.example`), `local-only/`, `node_modules/`, `.next/`, virtual environments, caches, SQLite files, media and logs are ignored.
- **Browser exposure:** the frontend reads only `BACKEND_INTERNAL_URL`; Gemini/OpenAI keys are passed only to the `backend` and `worker` services. No `NEXT_PUBLIC_*` variables exist.
- **Data:** fixtures and evaluation data are fictional; test accounts use the reserved `example.test` domain. The PDF fixture has no author metadata. No confidential third-party material is included; private working notes are kept in the ignored `local-only/` folder.
- **Line endings:** `.gitattributes` marks PDFs and other binaries as binary so Git cannot corrupt fixtures on Windows checkouts.
- **Git history:** no repository existed at audit time, so there was no history to inspect. Rerun a secret scan and check `git status` before every push.
