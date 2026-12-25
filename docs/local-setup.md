# Local setup

OpsPilot runs entirely on your machine with Docker Compose. There is no hosted
demo and no cloud service to provision; the only external dependency is the
Gemini API, called with **your own** API key.

## Prerequisites

| Requirement | Notes |
|---|---|
| Git | To clone the repository. |
| Docker Desktop (Windows/macOS) or Docker Engine (Linux) | Includes Docker Compose v2 (`docker compose ...`). Verified with Compose v2.31. |
| Memory | Observed idle usage of the five containers is about 0.8 GB (the Next.js dev server is the largest at about 0.4 GB). Give Docker at least 4 GB. |
| Disk | Observed image sizes: frontend 0.73 GB, backend/worker 0.21 GB (shared layers), PostgreSQL/pgvector 0.44 GB, Redis 0.04 GB. Allow about 4 GB free for images, build cache and data. |
| Free ports | `3000` (frontend) and `8000` (backend API). PostgreSQL and Redis are not published to the host. |
| Gemini API key | Optional for starting the app; required for indexing documents and answering questions. Create one at <https://aistudio.google.com/apikey>. Free-tier availability and quotas vary by account and region. |

Node.js and Python are **not** required on the host: builds and tests run in containers.

## 1. Clone and configure

```bash
git clone https://github.com/SwayamRana808/opspilot.git
cd opspilot
cp .env.example .env            # PowerShell: Copy-Item .env.example .env
```

Edit `.env`:

| Variable | What to set |
|---|---|
| `GEMINI_API_KEY` | Your own Gemini API key. Leave empty to run without AI features. |
| `DEMO_USER_EMAIL` / `DEMO_USER_PASSWORD` | The local account `setup_demo` will create. The password must be at least 12 characters. |
| `DJANGO_SECRET_KEY` | Any long random string. The placeholder is accepted only while `DJANGO_DEBUG=true`. |
| `POSTGRES_PASSWORD` | Optional for local use. It is applied only when the database volume is first created. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Change only if you open the app at an address other than `http://localhost:3000` or `http://127.0.0.1:3000`. |

`LLM_PROVIDER` and `EMBEDDING_PROVIDER` default to `gemini`. The key is passed only
to the `backend` and `worker` containers; the browser and the Next.js container
never receive it. `.env` is ignored by Git. Never commit it.

## 2. Build and start

```bash
docker compose up --build -d
docker compose ps
```

All five services (`db`, `redis`, `backend`, `worker`, `frontend`) should report
`healthy` within about a minute. The frontend waits for the backend health check.
Database migrations run automatically every time the backend starts. To run them
manually:

```bash
docker compose exec backend python manage.py migrate
```

## 3. Create the demo account

```bash
docker compose exec backend python manage.py setup_demo
```

This creates the fictional **Northstar Payments** workspace and makes the
`DEMO_USER_EMAIL` account its owner. It is safe to run again: an existing account
is verified, never overwritten.

Optionally queue the four bundled fictional procedures for indexing (requires a
Gemini key to succeed):

```bash
docker compose exec backend python manage.py seed_synthetic_documents
```

## 4. Use the app

| URL | Purpose |
|---|---|
| <http://localhost:3000> | Web app. Sign in with the demo account. |
| <http://localhost:8000/healthz> | Backend liveness (`{"status": "ok"}`). |
| <http://localhost:8000/readyz> | Backend readiness, including the database. |

Upload a PDF, TXT or Markdown file (up to 10 MiB). The Celery worker extracts,
chunks and embeds it in the background; the library shows the status. Then ask a
question in the chat. Answers cite the source passage, or abstain when the
documents do not contain enough evidence.

## 5. Run the tests

Backend (Django/pytest against the Compose PostgreSQL + pgvector database; the
database service must be running):

```bash
docker compose run --rm --no-deps backend sh -c "python -m pip install --user --no-cache-dir -r requirements-test.lock.txt && python -m pytest -q"
```

The test runner creates and drops its own `test_` database; your local data is not
touched. All provider calls in the automated suite are mocked, so no Gemini key or
quota is used.

Frontend (inside the running container):

```bash
docker compose exec frontend npm test
docker compose exec frontend npm run lint
docker compose exec frontend npm run typecheck
```

With Node.js 22.13 or newer installed on the host, the same scripts can be run from
`frontend/` after `npm ci`. With an older version, `npm ci` warns `EBADENGINE` and the
page can answer with HTTP 500. The Docker image brings its own Node.js, so this does not
affect the Compose setup. `npm run build` creates a production build.

## 6. Logs

```bash
docker compose logs -f backend worker      # API and ingestion worker
docker compose logs --tail=100 frontend
docker compose exec worker celery -A config inspect ping
```

## 7. Stop the services

```bash
docker compose stop      # stop containers, keep everything
docker compose down      # remove containers and network, KEEP database and uploads
```

> **Warning:** `docker compose down -v` also deletes the named volumes
> `postgres_data` (all users, workspaces, documents, embeddings and conversations)
> and `uploaded_media` (uploaded files). Use it only when you deliberately want to
> start from an empty database.

After `docker compose down`, `docker compose up -d` brings everything back with
the same data.

## Changing configuration

Containers read `.env` when they are **created**. After editing `.env`, recreate the
affected services; `docker compose restart` does not pick up changes:

```bash
docker compose up -d backend worker
```

Changing the embedding provider, model or dimensions makes existing vectors
incompatible. Reprocess every document after such a change.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Upload shows **failed** with `provider_not_configured`; asking returns *"The assistant provider could not complete this request."* (HTTP 503) | `GEMINI_API_KEY` is empty or not loaded. Set it in `.env`, run `docker compose up -d backend worker`, then use **Retry** on the document. |
| HTTP 503 `provider_unavailable` | Gemini rate limit (HTTP 429), server error or network failure that persisted through three attempts. Wait, check your quota, and retry. |
| HTTP 502 `provider_error` | Gemini rejected the request: typically an invalid or revoked API key, or a model that is not available to your key or region. Check the key, or set `GEMINI_GENERATION_MODEL` / `GEMINI_EMBEDDING_MODEL` to models your account can use, then run `docker compose up -d backend worker`. |
| Intermittent HTTP 502 `invalid_provider_response` | Gemini returned a response the app could not validate. This has been observed intermittently on query embeddings (see [evaluation](evaluation.md)); retrying usually succeeds. |
| `setup_demo`: *"Set DEMO_USER_EMAIL and DEMO_USER_PASSWORD explicitly"* or *"must contain at least 12 characters"* | Fill both values in `.env` (password of 12 or more characters) and run `docker compose up -d backend` before retrying. |
| `setup_demo`: *"A user with this email already exists; refusing to change its password."* | The account exists with a different password. Use the original password or choose another email. |
| Sign-in shows *"Email or password is incorrect."* | Wrong credentials, or `setup_demo` was not run. |
| *"Your session has expired. Please sign in again."* | The Django session ended (signed out elsewhere or expired). Sign in again. |
| Sign-in or uploads fail with HTTP 403 *CSRF* when using a different host or port | Add that exact origin (for example `http://192.168.1.20:3000`) to `DJANGO_CSRF_TRUSTED_ORIGINS` and recreate `backend`. |
| Backend exits with `ImproperlyConfigured` about `DJANGO_SECRET_KEY` | `DJANGO_DEBUG=false` requires a non-placeholder secret key. |
| Sign-in does not persist with `DJANGO_DEBUG=false` over plain HTTP | Cookies are marked `Secure` when debug is off. Keep `DJANGO_DEBUG=true` for local HTTP, or serve over HTTPS. |
| Backend unhealthy; logs show PostgreSQL password authentication failed | `POSTGRES_PASSWORD` was changed after the database volume was created. Restore the original value (or, only if you accept losing local data, recreate the volume with `docker compose down -v`). |
| `port is already allocated` | Another process uses port 3000 or 8000. Stop it or change the host port in `docker-compose.yml`. |
| Frontend stays `starting` | It waits for a healthy backend. Check `docker compose logs backend`. |
