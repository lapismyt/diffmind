---
name: Backend Change
description: Implement and verify Python backend changes in DiffMind (API, worker/scheduler, tg bot, shared core), including tests, settings sync and migrations when models change
---

# Backend Change Workflow

Use this for any change under `services/diffmind_api/`,
`services/diffmind_worker/`, `services/diffmind_tg_bot/`,
`packages/diffmind_core/`, or `tests/`.

## 1. Read the local rules

- Read `AGENTS.md`, `services/AGENTS.md` and, if models/clients are touched,
  `packages/diffmind_core/AGENTS.md`.
- If DB models change, also read `migrations/AGENTS.md` (and load the
  `db-migration` skill).
- If tests change, read `tests/AGENTS.md`.
- Run `git status --short`; preserve unrelated user changes.

## 2. Locate and understand

- Use CodeGraph if `.codegraph/` exists; otherwise targeted search/read.
- Read the implementation *and* its tests. Find all callers when changing a
  helper, settings object, DB model or API response.
- Trace the runtime path for your change:

| Area | Files to inspect |
| --- | --- |
| API | `services/diffmind_api/src/diffmind_api/main.py`, relevant `routers/*.py`, `security.py`, `sessions.py`, `rate_limit.py` |
| Worker | `services/diffmind_worker/src/diffmind_worker/tasks.py`, `scheduler.py`, `lock.py`, `broker.py`, `retention.py`, `notification_policy.py` |
| Core | `packages/diffmind_core/src/diffmind_core/db/models.py`, `llm.py`, `embeddings.py` |
| Bot | `services/diffmind_tg_bot/src/diffmind_tg_bot/bot.py` plus the internal API router `routers/internal.py` |
| Tests | `tests/conftest.py` and the matching `tests/test_*.py` domain file |

## 3. Implement the change surface

- **Models/schema**: update `diffmind_core/db/models.py`; create an Alembic
  migration in `migrations/versions/`; add any new table to the `TRUNCATE`
  statement in `tests/conftest.py::clean_state`; cover API/worker behavior.
- **Settings**: update the service `settings.py` field(s) and validators; update
  `.env.example` (and `.env.prod.example` when production-relevant),
  `deploy/docker-compose.dev.yml` (and prod compose if needed), and the README
  environment table. Keep API/worker settings in sync for shared env vars.
- **API contract**: update Pydantic request/response models and tests; if the
  frontend consumes it, update `frontend/src/types.ts` and callers. Keep error
  shape readable and consistent with `main.py` validation handling.
- **Auth/session/security**: apply `.opencode/rules/security.md`; preserve
  session rotation/family revocation, cookie flags, token hashing/expiry,
  enumeration-safe responses, rate limits, ownership checks and internal-token
  protection. Add regression tests.
- **Worker/outbox**: preserve transaction boundaries, Redis lock semantics,
  idempotency, retry/backoff caps, quiet-hours/mute rules and metrics. Do not
  move side effects into a transaction where the existing outbox defers them.
- **Bot**: call internal endpoints with `X-Internal-Token`; keep message
  escaping/chunking; test API-side effects.
- **Dependencies**: avoid adding any unless strictly necessary; if required,
  justify it and run `uv export --frozen --no-emit-workspace -o /tmp/diffmind-requirements.txt && uvx pip-audit -r /tmp/diffmind-requirements.txt`
  (or `--audit` via the verify script).

## 4. Verify

From the repo root:

```bash
# Fast static checks (always run for backend changes)
uv run ruff check packages services migrations tests
uv run ruff format --check packages services migrations tests
uv run ty check packages services migrations tests
```

Integration tests need PostgreSQL and Redis (RabbitMQ is not needed for pytest;
the scraper/LLM/embeddings/SMTP calls are faked in-process):

```bash
docker compose --env-file .env.example -f deploy/docker-compose.dev.yml up -d postgres redis
export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
export RABBITMQ_URL=amqp://diffmind:diffmind@localhost:5672//
export REDIS_URL=redis://localhost:6379/0
uv run alembic upgrade head
# Run pytest from a neutral cwd so the local .env does not override test
# defaults (see tests/AGENTS.md); verify.sh does this automatically.
REPO_ROOT="$PWD"
mkdir -p /tmp/opencode/diffmind-test-cwd
(cd /tmp/opencode/diffmind-test-cwd && uv run --project "$REPO_ROOT" pytest "$REPO_ROOT/tests" -q)
# or targeted, e.g.:
(cd /tmp/opencode/diffmind-test-cwd && uv run --project "$REPO_ROOT" pytest "$REPO_ROOT/tests/test_api.py" -q)
```

If models/migrations changed, run the round trip:

```bash
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic upgrade head
```

Or use `./.opencode/scripts/verify.sh --backend` (add `--require-tests` when
you want missing infrastructure to fail, and `--audit` for dependency audits).
If infrastructure cannot be started, report tests/migrations as SKIPPED with
the reason; never claim they passed.

## 5. Finish

For non-trivial or security-sensitive changes, run the `reviewer` (and
`security-reviewer` if applicable). Report summary + exact check evidence +
skipped checks/risks. Do not commit or push unless asked.
