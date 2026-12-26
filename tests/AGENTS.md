# Integration Tests (`tests/`)

These are integration tests, not unit tests with mocks. They exercise the real
FastAPI app, SQLAlchemy async engine, PostgreSQL (pgvector image), Redis locks
and worker task functions against local fake HTTP/SMTP servers.

## Environment and isolation

- `tests/conftest.py` sets `DATABASE_URL`, `RABBITMQ_URL`, `REDIS_URL`,
  `JWT_SECRET` and `INTERNAL_TOKEN` **before** importing any `diffmind` module
  because settings singletons instantiate at import time. Keep this ordering.
- The autouse `clean_state` fixture truncates all application tables and flushes
  Redis before and after each test. If you add a table/model, add it to the
  `TRUNCATE` statement in `conftest.py`.
- `pytest.ini` options in `pyproject.toml` set `asyncio_mode = "auto"` and
  session-scoped loops; async tests can be written as `async def test_...`
  (existing tests also use `@pytest.mark.asyncio`). Fixtures and tests run
  against a live PostgreSQL and Redis:

  ```bash
  docker compose --env-file .env.example -f deploy/docker-compose.dev.yml up -d postgres redis
  export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
  export REDIS_URL=redis://localhost:6379/0
  uv run alembic upgrade head
  uv run pytest -q
  ```

- **Local `.env` caveat:** the API/worker settings load `.env` from the current
  working directory, so a developer `.env` with optional features enabled (for
  example `EMAIL_VERIFICATION_ENABLED=true`) overrides test defaults and causes
  failures that do not happen in CI. `./.opencode/scripts/verify.sh` runs pytest
  from `/tmp/opencode/diffmind-test-cwd` via `uv run --project <repo>` so
  `.env` is not loaded; for manual runs either do the same or explicitly set
  the affected env vars (at least `EMAIL_VERIFICATION_ENABLED=false`,
  `PASSWORD_RESET_ENABLED=false`, `METRICS_ENABLED=false`) in the shell.

- If infrastructure is unavailable, do not silently skip and claim success;
  report that tests could not run and why (or start the services if appropriate
  and say so).

## Fixtures and patterns

- `fake_services` — in-process `ThreadingHTTPServer` implementing `/check` for
  the scraper (content, selector, ignore patterns, previous content, diff,
  failures/delays), `/v1/chat/completions` for LLM summaries/Q&A and
  `/v1/embeddings`; records calls. Use it instead of mocking clients.
- `fake_smtp` — in-process SMTP server recording messages; use for email
  verification/password reset/outbox tests.
- API tests use `httpx.AsyncClient` with `ASGITransport(app=app)` (see
  `tests/test_api.py`); worker tests call task functions directly via
  `task.original_func(...)` and inspect DB state with `async_session_maker`.
- Prefer asserting observable behavior (HTTP status/body, DB rows, outbox
  state, external HTTP payloads, notification behavior) over private helpers.
  Register unique users with helper functions; pass `monkeypatch` on settings
  objects to toggle features (LLM, SMTP, metrics, rate limits) per test.
- Test files are grouped by domain: `test_api.py`, `test_auth_sessions.py`,
  `test_security_account.py`, `test_totp.py`, `test_organization.py`,
  `test_tags.py`, `test_change_pagination.py`, `test_worker.py`,
  `test_notifications.py`, `test_embeddings.py`, `test_retention_baseline.py`,
  `test_limits_observability.py`. Add tests to the closest domain file and keep
  deterministic timing (avoid brittle sleeps where possible).

## E2E (Playwright)

`frontend/e2e/` tests the full application in a browser. They require the full
Compose stack with the `mail` profile and email/reset flags enabled; use
`./.opencode/scripts/e2e.sh` from the repo root (isolated project/volumes) or
follow the README. Use `frontend/e2e/helpers.ts` and accessible selectors, and
do not touch the user's `.env` or local data.
