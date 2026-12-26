# Python Backend Services

Applies to `services/diffmind_api`, `services/diffmind_worker` and
`services/diffmind_tg_bot`. Shared models and clients live in
`packages/diffmind_core` (see its `AGENTS.md`). The Rust scraper is documented
separately in `services/scraper/AGENTS.md`.

## Architecture reminders

- **API** (`diffmind_api`): FastAPI app in `main.py`; routers in `routers/`;
  auth/session/TOTP/password/email/rate-limit helpers are top-level modules.
  Settings are imported as a module-level `settings` singleton.
- **Worker/scheduler** (`diffmind_worker`): taskiq tasks in `tasks.py`, broker in
  `broker.py`, periodic claiming in `scheduler.py`, retention in `retention.py`,
  distributed locks in `lock.py`, notification rules in `notification_policy.py`.
  Settings are also instantiated at import time.
- **Bot** (`diffmind_tg_bot`): aiogram handlers in `bot.py`; reads/writes go
  through API internal endpoints using `X-Internal-Token` and `httpx`.
- **Settings** use `pydantic-settings` with `env_file=".env"` and `extra="ignore"`.
  Tests configure env vars before importing modules because settings are created
  at import time.

## Conventions

- Python 3.15, fully type-annotated async code. SQLAlchemy 2 async style with
  `async_session_maker` / `AsyncSession`; use `session.begin()` or explicit
  commit/rollback consistent with nearby code. Accept existing `# noqa` style
  only with a concrete reason; `ruff` selects a broad ruleset (see
  `pyproject.toml`) and `ty` runs with `all = "error"` (except documented
  overrides in `pyproject.toml`).
- Persist timestamps as timezone-aware UTC (`datetime.now(UTC)`); convert to the
  user's IANA timezone only for presentation/notification scheduling. Validate
  timezones via the existing helpers.
- Cross-service constants/domain types belong in `diffmind_core`, not copied
  between API and worker. Never import `diffmind_api` or `diffmind_worker` from
  `diffmind_core`.
- Retryable work uses the existing transactional outbox and/or Redis lock
  patterns. Keep operations idempotent, preserve backoff/attempt caps, and do
  not publish/send inside a DB transaction when the existing flow defers it.
- Errors exposed through the API keep the existing shape and readable messages
  (see validation handler in `main.py`). Avoid swallowing exceptions broadly.
- Logging uses module loggers and structured context; never log secrets or full
  tokens/passwords (see `.opencode/rules/security.md`).
- New or changed settings must be added to the relevant service settings plus
  `.env.example`, `.env.prod.example`, Compose files and the README env table
  where applicable. Keep API and worker settings in sync when both consume the
  value.

## Common change checklists

- **New/changed DB column or table**: update
  `packages/diffmind_core/src/diffmind_core/db/models.py`, add a migration
  following `migrations/AGENTS.md`, run migration round-trip and tests, and add
  the table to `tests/conftest.py` `TRUNCATE` list if it is new.
- **API endpoint/schema change**: keep Pydantic/request/response types and
  ownership/auth checks consistent; update frontend types/callers if the
  contract changed; add tests to the matching `tests/test_*.py` file.
- **Worker task/outbox change**: preserve idempotency, locking, transaction
  ordering, retry/backoff and metrics; cover with `tests/test_worker.py` or the
  matching domain test (notifications, embeddings, retention, email).
- **Auth/session/2FA/rate-limit change**: apply `.opencode/rules/security.md`,
  load the `security-review` skill, and add regression tests.

## Testing and checks

Run from the repository root:

```bash
uv run ruff check packages services migrations tests
uv run ruff format --check packages services migrations tests
uv run ty check packages services migrations tests
uv run alembic upgrade head
uv run pytest -q
```

Integration tests need PostgreSQL and Redis (see root `AGENTS.md` and
`tests/AGENTS.md`). Avoid mocking SQLAlchemy/Redis in tests; use `fake_services`
for HTTP scraper/LLM/embeddings and `fake_smtp` for SMTP.

Load the `backend-change` skill for implementation steps. Note that a running
worker requires RabbitMQ, but unit/integration tests call task functions
directly and only need PostgreSQL + Redis.
