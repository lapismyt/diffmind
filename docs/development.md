# Development

This page describes how to set up, change, test and verify DiffMind locally.
Commands run from the repository root unless a different directory is shown.
The root `AGENTS.md` and nested `AGENTS.md` files contain the same workflow
rules for contributors and coding agents.

See also: [Deployment](deployment.md), [Database](database.md),
[Frontend](frontend.md), [Configuration](configuration.md).

## Prerequisites

- **Python 3.15** managed with **uv** (workspace root `pyproject.toml`,
  `uv.lock`; CI uses uv 0.13.13). Never use a bare system `python` for project
  commands when `uv run ...` is available.
- **Node.js 22+** with npm for the frontend (Dockerfile uses Node 24).
- **Rust stable** (edition 2024) for `services/scraper`, plus Chromium/Chrome
  if you run the scraper outside Docker (`CHROME_PATH`).
- **Docker** with Compose v2 for PostgreSQL/pgvector, Redis, RabbitMQ and the
  full stack.
- Optional: `cargo-audit` (`cargo install cargo-audit --locked`), `uvx`
  (installed with uv) for `pip-audit`.

## Bootstrap

```bash
uv sync --frozen --all-packages
(cd frontend && npm ci)
```

Do not edit dependency versions or lockfiles (`pyproject.toml` dependencies,
`uv.lock`, `package.json`/`package-lock.json`, `Cargo.toml`/`Cargo.lock`)
unless the task requires it; if it does, run the matching audit.

## Local infrastructure

The development Compose stack is described in [Deployment](deployment.md#development-stack).
For backend work you can start only the infrastructure:

```bash
docker compose --env-file .env.example -f deploy/docker-compose.dev.yml up -d postgres redis rabbitmq
```

Environment for local processes (Compose overrides these to service names):

```bash
export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
export RABBITMQ_URL=amqp://diffmind:diffmind@localhost:5672//
export REDIS_URL=redis://localhost:6379/0
export SCRAPER_URL=http://localhost:8001
```

Settings objects are constructed at import time from environment / `.env` in
the current working directory. Use `.env.example` as a template; never read,
print or modify a real `.env` for documentation or tests.

## Backend (API, worker, scheduler, bot, core)

Package map:

| Path | Contents |
| --- | --- |
| `packages/diffmind_core` | Shared SQLAlchemy models/base/mixins, logging, LLM/embeddings clients and prompts |
| `services/diffmind_api` | FastAPI app (`diffmind_api.main:app`), settings, security, sessions, TOTP, rate limits, email outbox, routers |
| `services/diffmind_worker` | taskiq broker (`diffmind_worker.broker:broker`), tasks, scheduler (`python -m diffmind_worker.scheduler`), locks, notification policy, retention, metrics |
| `services/diffmind_tg_bot` | aiogram bot (`python -m diffmind_tg_bot`) |
| `migrations` | Alembic environment and versions |

Common commands:

```bash
uv run ruff check packages services migrations tests
uv run ruff format --check packages services migrations tests
uv run ty check packages services migrations tests
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic upgrade head
```

Run the API, scraper, worker, scheduler, bot and frontend individually as shown
in the root [README](../README.md#local-development-without-docker) (or use the
Compose stack). For the frontend dev server, `vite.config.ts` proxies `/api/v1`
to `http://localhost:8000` and rewrites the prefix.

### Migrations

Models live in `packages/diffmind_core/src/diffmind_core/db/models.py`;
`migrations/env.py` imports them for metadata and reads `DATABASE_URL`.
Create a migration with:

```bash
uv run alembic revision -m "<short summary>"
# edit migrations/versions/YYYYMMDD_<rev>_<slug>.py with real upgrade() and downgrade()
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic upgrade head
```

Rules: one head, real reversible `downgrade()`, do not edit applied migrations
in place, and keep `models.py` and migrations in sync. Data-safety notes for
existing rows matter: prior migrations backfill existing users as verified and
backfill `refresh_sessions.family_id` from `id`. See
[Database — migration chain](database.md#migration-chain).

### Dependency audits

```bash
uv export --frozen --no-emit-workspace -o /tmp/diffmind-requirements.txt \
  && uvx pip-audit -r /tmp/diffmind-requirements.txt
cargo audit --file services/scraper/Cargo.lock
(cd frontend && npm audit --audit-level=high)
```

## Rust scraper

```bash
cd services/scraper
cargo fmt --check
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked
```

Clippy runs with strict lints configured in `services/scraper/Cargo.toml`
(pedantic/complexity/style/perf `warn` and CI `-D warnings`). When changing
scraping, extraction, diff or SSRF code, keep the unit tests in `main.rs`,
`extract.rs` and `diff.rs` and do not weaken address blocking unless the task
is explicitly about it. See [Scraper](scraper.md).

## Frontend

```bash
cd frontend
npm ci
npm run build        # tsc -b && vite build
npm run dev          # dev server on :5173
```

Keep access tokens out of `localStorage`/`sessionStorage` (memory only plus
`httpOnly` refresh cookie), use the existing typed `api<T>()` client and
`useFeatures()` fail-closed pattern, and update `src/types.ts` and callers when
API contracts change. Styling is plain CSS in `src/styles.css` with existing
classes and accessible markup. See [Frontend](frontend.md).

### Playwright E2E

E2E requires the full Compose stack with Mailpit and verification/reset
enabled. The isolated script in `.opencode/scripts/e2e.sh` uses project
`diffmind-e2e`, `.env.example`, the `mail` profile, raised rate limits, and its
own volumes, then runs `npm run e2e`:

```bash
./.opencode/scripts/e2e.sh                      # all specs
./.opencode/scripts/e2e.sh e2e/ux.spec.ts       # one spec
```

Or against an already running stack with the right env settings:

```bash
cd frontend
npm ci
npx playwright install chromium
E2E_BASE_URL=http://localhost:8080 MAILPIT_URL=http://localhost:8025 npm run e2e
```

Specs and helpers are listed in [Frontend — end-to-end tests](frontend.md#end-to-end-tests).
Playwright uses accessible roles/labels and the shared Mailpit helpers; add
specs/helpers for user-visible flow changes and keep tests deterministic.

## Tests

Backend tests in `tests/` are integration tests, not unit mocks:

- Real PostgreSQL (pgvector) and SQLAlchemy async engine, real Redis for rate
  limits and locks; RabbitMQ is not required because task functions are called
  directly and the scheduler's claim logic is exercised in tests.
- `tests/conftest.py` sets required env vars **before** importing application
  modules, because settings are built at import time. It truncates all tables
  and flushes Redis around every test (autouse `clean_state`).
- Fixtures include `fake_services` (local HTTP server emulating the scraper,
  OpenAI-compatible LLM and embeddings) and `fake_smtp` (in-process SMTP
  server). Do not replace real PostgreSQL/Redis with mocks; new tables must be
  added to the `TRUNCATE` list in `conftest.py`.
- Settings read `.env` from the current directory, so a developer's `.env` can
  override test defaults. Run pytest from a neutral directory (as
  `verify.sh`/CI do) or from the repo root when your `.env` does not enable
  extra features.

```bash
docker compose --env-file .env.example -f deploy/docker-compose.dev.yml up -d postgres redis
export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
export RABBITMQ_URL=amqp://diffmind:diffmind@localhost:5672//
export REDIS_URL=redis://localhost:6379/0
uv run alembic upgrade head

# neutral cwd avoids a developer's .env overriding test defaults
REPO_ROOT="$PWD"
mkdir -p /tmp/opencode/diffmind-test-cwd
(cd /tmp/opencode/diffmind-test-cwd && uv run --project "$REPO_ROOT" pytest "$REPO_ROOT/tests" -q)

# or a targeted file from the repo root
uv run pytest tests/test_api.py -q
```

Test modules: `test_api.py`, `test_auth_sessions.py`,
`test_change_pagination.py`, `test_embeddings.py`, `test_limits_observability.py`,
`test_notifications.py`, `test_organization.py`, `test_retention_baseline.py`,
`test_security_account.py`, `test_settings.py`, `test_tags.py`, `test_totp.py`,
`test_worker.py`.

## CI and automation

`.github/workflows/ci.yml` is the source of truth for required checks:

| Job | Checks |
| --- | --- |
| `backend` | uv sync `--frozen --all-packages`; `ruff check`; `ruff format --check`; `ty check`; `pip-audit` via exported requirements; Alembic `upgrade head` / `downgrade -1` / `upgrade head`; `pytest -q`; dev Compose `config -q` with `.env.example` |
| `scraper` | `cargo fmt --check`; `cargo clippy --all-targets --locked -- -D warnings`; `cargo test --locked`; `cargo audit` |
| `frontend` | `npm ci`; `npm audit --audit-level=high`; `npm run build` |
| `e2e` | Playwright Chromium install; Compose stack with Mailpit and E2E env; `npm run e2e`; uploads report/test results; tears stack down |
| `security` | Trivy image scans (HIGH/CRITICAL, `ignore-unfixed`) for API, scraper and frontend images |

CI triggers on pushes to `main` and pull requests, with `contents: read`
permissions. Dependabot (`.github/dependabot.yml`) opens weekly updates for uv
(root), Cargo (`services/scraper`), npm (`frontend`), Docker, Docker Compose
(`deploy`) and GitHub Actions, grouped where configured.

## Project-local agent workflow (`.opencode/`)

The repository includes a project-local OpenCode configuration and rules:

- Root `AGENTS.md` and nested `AGENTS.md` in `services/`, `packages/diffmind_core/`,
  `services/scraper/`, `frontend/`, `migrations/`, `tests/` describe area rules
  and the change-surface checklist (for example: model change → migration +
  round trip; setting change → docs/compose/env examples; API change → types,
  tests and README).
- `.opencode/rules/engineering.md` and `security.md` are always-on rules.
- Read-only subagents: `reviewer`, `verifier`, `security-reviewer`.
- Skills: `backend-change`, `db-migration`, `frontend-change`,
  `rust-scraper-change`, `security-review`, `verify-changes`.
- Commands: `/verify`, `/review`, `/security-review`, `/migrate`, `/e2e`.
- `.opencode/scripts/verify.sh` is a change-aware check runner (detects changed
  files from git including untracked files, or accepts `--all`, `--backend`,
  `--rust`, `--frontend`, `--compose`, `--e2e`, `--audit`, `--skip-tests`,
  `--require-tests`). It prints PASS/FAIL/SKIP per check and exits non-zero if
  any executed check fails; missing PostgreSQL/Redis is SKIP unless
  `--require-tests` is passed.
- `.opencode/scripts/e2e.sh` runs the isolated Playwright stack described above.

## Repository layout

```
packages/diffmind_core/       Shared SQLAlchemy models, logging, LLM & embeddings clients
services/diffmind_api/        FastAPI app, routers, auth/sessions/2FA, settings
services/diffmind_worker/     taskiq broker/tasks, scheduler, locks, digests, retention, metrics
services/diffmind_tg_bot/     aiogram bot (internal API client)
services/scraper/             Rust axum scraper (headless Chromium, SSRF, extraction, diff)
frontend/                     React + TypeScript UI, Playwright specs in frontend/e2e
migrations/                   Alembic environment and version files
tests/                        Python integration tests (real PG/Redis, fake HTTP/SMTP)
deploy/                       Compose dev/prod, nginx configs, observability, backup.sh
docs/                         This documentation set
.github/                      CI workflow and Dependabot config
.opencode/                    Project-local agent rules, skills, commands and scripts
```

## Documentation maintenance

When behavior, endpoints, environment variables, schema or deployment topology
change, update the matching page under `docs/` and the root
[README](../README.md). Start from the docs index
[docs/README.md](README.md), keep relative links valid, and never paste real
secrets or `.env` values; use `.env.example` / `.env.prod.example` placeholders.
