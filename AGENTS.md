# DiffMind Agent Guide

DiffMind is a web page change tracker with Telegram notifications, change
history, optional AI summaries and semantic Q&A. It is a microservice monorepo:
FastAPI API, taskiq worker/scheduler, aiogram bot, Rust scraper, React frontend,
PostgreSQL/pgvector, Redis, RabbitMQ and Docker Compose deployment.

This file is the root instruction set for all agents working in this repository.
Nested `AGENTS.md` files add area-specific rules and are loaded when you explore
those areas. Read `README.md` for the full product and deployment documentation.

## Non-negotiable rules

- **Respect existing work.** The working tree is often dirty. Run
  `git status --short` before editing and never revert, overwrite, or reformat
  unrelated modifications or untracked files. Do not include the user's
  pre-existing changes in your summary as if you made them.
- **No destructive or publishing commands without an explicit request.** Never
  run `git reset --hard`, `git clean`, `git checkout -- .`, force-push, or
  `git push`. Do not commit unless the user asks.
- **Never expose secrets.** Do not read real `.env` / `.env.prod` files or print
  tokens, passwords, cookies, API keys, or encryption keys in code, tests, logs
  or answers. Use `.env.example` / `.env.prod.example` for configuration changes.
- **Do not change dependencies or lockfiles** (`pyproject.toml` dependencies,
  `uv.lock`, `package.json`/`package-lock.json`, `Cargo.toml`/`Cargo.lock`) unless
  the task requires it; if it does, run the relevant audit check.
- **No silent lint/type suppression.** Fix the cause. A `# noqa`, `#[allow]`, or
  similar needs a specific reason and must stay scoped to one line/file.
- **Evidence before "done".** Run the checks that cover your change and report
  the exact commands and results. If something could not be run, say so and
  explain why. Never claim tests passed without running them.
- **Stay in character of the codebase.** Small, cohesive diffs; match nearby
  naming, patterns, error shapes, logging and UI styles. No drive-by refactors.

## Project map

| Path | Responsibility |
| --- | --- |
| `packages/diffmind_core/` | Shared SQLAlchemy models, DB base/mixins, logging, LLM client/prompts, embeddings client |
| `services/diffmind_api/` | FastAPI app, settings, auth/session/TOTP/rate-limit/email logic, routers |
| `services/diffmind_worker/` | taskiq broker/tasks, scheduler, Redis locks, retention, notification policy, metrics |
| `services/diffmind_tg_bot/` | aiogram bot calling the API over internal endpoints |
| `services/scraper/` | Rust axum service: headless Chromium rendering, SSRF protection, extraction, diff |
| `frontend/` | React 19 + TypeScript + Vite + TanStack Query UI; Playwright E2E in `frontend/e2e/` |
| `migrations/` | Alembic migrations; metadata comes from `diffmind_core.db.models` |
| `tests/` | Python integration tests against real PostgreSQL and Redis with fake scraper/LLM/SMTP servers |
| `deploy/` | Docker Compose (dev/prod), nginx, observability, backup script |
| `.github/workflows/ci.yml` | Source of truth for required CI checks |
| `.opencode/` | Agent config, rules, subagents, skills, commands and verification scripts |

## Tooling and environment

- Python **3.15** workspace managed by **uv** (`uv run ...`, never bare `python`
  for project tasks when a uv command exists).
- Node **22+** with npm for the frontend.
- Rust stable, edition 2024 for the scraper.
- Docker Compose v2 for PostgreSQL (pgvector), Redis, RabbitMQ and the full stack.
- CodeGraph: if a `.codegraph/` directory exists at the repo root, prefer
  `codegraph_explore` / `codegraph explore "<query>"` before broad grep/read
  loops. If it does not exist, use normal search/read tools; indexing is the
  user's decision.

## Commands

Run backend, migration and root commands from the repository root unless noted.

### Bootstrap

```bash
uv sync --frozen --all-packages
(cd frontend && npm ci)
```

### Local infrastructure

```bash
# Start only what tests need (PostgreSQL + Redis):
docker compose --env-file .env.example -f deploy/docker-compose.dev.yml up -d postgres redis

export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
export RABBITMQ_URL=amqp://diffmind:diffmind@localhost:5672//
export REDIS_URL=redis://localhost:6379/0
```

Use `--env-file .env` only if the user's `.env` is already set up; do not edit
`.env`. The dev Compose stack has defaults for local development.

### Backend (Python: API, worker, bot, core)

```bash
uv run ruff check packages services migrations tests
uv run ruff format --check packages services migrations tests
uv run ty check packages services migrations tests

# Migration check (needs PostgreSQL):
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic upgrade head

# Integration tests (need PostgreSQL and Redis, DB at head):
# Run from a neutral cwd so the developer's .env does not override test defaults
# (pydantic-settings reads .env from cwd). verify.sh does this automatically.
REPO_ROOT="$PWD"
mkdir -p /tmp/opencode/diffmind-test-cwd
(cd /tmp/opencode/diffmind-test-cwd && uv run --project "$REPO_ROOT" pytest "$REPO_ROOT/tests" -q)
# Targeted example from repo root when your .env does not enable optional features:
uv run pytest tests/test_api.py -q
```

### Rust scraper

```bash
cd services/scraper
cargo fmt --check
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked
# Audit (from repo root; requires cargo-audit):
cargo audit --file services/scraper/Cargo.lock
```

### Frontend

```bash
cd frontend
npm run build          # tsc -b && vite build
npm audit --audit-level=high

# Playwright E2E against the full Compose stack with Mailpit (slow, isolated
# project + volumes; do not run unless the task needs E2E or the user asks):
# run from the repo root:
./.opencode/scripts/e2e.sh
```

### Verification entrypoint

```bash
./.opencode/scripts/verify.sh                 # auto-detect changed areas
./.opencode/scripts/verify.sh --all           # backend + rust + frontend static checks + tests when infra is up
./.opencode/scripts/verify.sh --backend       # ruff + format + ty + tests/migrations when infra is up
./.opencode/scripts/verify.sh --rust
./.opencode/scripts/verify.sh --frontend
./.opencode/scripts/verify.sh --all --require-tests   # fail if PostgreSQL/Redis are unreachable
./.opencode/scripts/verify.sh --audit         # also run dependency audits
./.opencode/scripts/verify.sh --e2e           # full Playwright run (builds/starts/removes isolated Compose stack)
```

The script prints a PASS/FAIL/SKIP line per check and exits non-zero if any
executed check fails. Missing test infrastructure is reported as SKIP unless
`--require-tests` is passed.

### Compose validation

```bash
docker compose --env-file .env.example -f deploy/docker-compose.dev.yml config -q
```

Production Compose requires a real `.env.prod` with secrets; validate it only
when the task touches production deployment configuration.

## Agent workflow

1. **Orient.** Read this file, the nearest nested `AGENTS.md` for the area, and
   `git status --short`. Use CodeGraph when indexed, otherwise targeted
   search/read. Read the relevant code *and* existing tests before editing.
2. **Plan.** For anything spanning more than one file or changing behavior,
   identify the full change surface using the checklist below. For complex or
   ambiguous tasks, delegate investigation to the `plan`/`explore` agents and
   write down a short plan before modifying files.
3. **Implement.** Make the smallest cohesive change that satisfies the request.
   Preserve existing APIs/behavior unless the task asks to change them. Add or
   update tests in the same change whenever behavior changes or a bug is fixed.
4. **Verify.** Run the targeted verification script/flags for the touched areas.
   If an integration test needs PostgreSQL/Redis, start them (or report the
   skip clearly). Fix failures caused by your change. Do not "fix" tests by
   weakening assertions or deleting coverage.
5. **Report.** Summarize what changed and why, list files, show exact check
   commands and results (PASS/FAIL/SKIP), and state residual risks or follow-ups.
   If you used an independent reviewer/verifier, include its significant findings
   and how they were addressed.

## Change-surface checklist

| If you change... | Also do... |
| --- | --- |
| `packages/diffmind_core/.../db/models.py` | Add an Alembic migration in `migrations/versions/` (see `migrations/AGENTS.md`), verify downgrade/upgrade round trip, check API + worker behavior and tests |
| A setting in `services/*/settings.py` | Update `.env.example`, `.env.prod.example` (if prod-relevant), `deploy/docker-compose.dev.yml` and prod compose if the service needs it, and the README environment table; keep API/worker settings in sync where both read it |
| API routes/models/errors in `services/diffmind_api/` | Update `frontend/src/types.ts` and callers when the contract changes; update `tests/test_*.py`; update README API overview for user-visible endpoints |
| Worker tasks/scheduler/broker/outbox (`services/diffmind_worker/`) | Preserve idempotency, transaction boundaries, Redis locking, retry/backoff semantics and metrics; add tests in `tests/test_worker.py` or the matching domain test file |
| Bot behavior (`services/diffmind_tg_bot/`) | Keep internal API calls authenticated with `X-Internal-Token`; test API-side effects in `tests/`; update bot command docs/README if user-facing |
| Auth/session/TOTP/password/email/rate-limit code | Read `.opencode/rules/security.md` and the `security-review` skill; preserve all auth invariants and add regression tests |
| Scraper (`services/scraper/`) | Follow `services/scraper/AGENTS.md`; do not weaken SSRF/URL validation; run fmt/clippy/tests; update Rust unit tests |
| Frontend (`frontend/src/`) | Follow `frontend/AGENTS.md`; run `npm run build`; add/adjust E2E only when a user flow changes; keep sessions out of localStorage |
| Migrations (`migrations/`) | Follow `migrations/AGENTS.md`; single head, real `downgrade()`, round-trip on PostgreSQL |
| Tests (`tests/`, `frontend/e2e/`) | Follow `tests/AGENTS.md`; keep tests deterministic and isolated; update the `TRUNCATE` list in `tests/conftest.py` when adding tables |
| User-visible behavior, env vars, deployment, or API | Update `README.md` (and `deploy/` docs/comments where applicable) |
| Agent workflow/config itself | Update this file, `.opencode/README.md`, and validate the OpenCode config/scripts |

## Testing rules (summary)

- Backend tests are **integration** tests: real PostgreSQL, SQLAlchemy async
  engine, Redis and Ray/RabbitMQ-free task functions. `tests/conftest.py` sets
  required env vars **before** importing `diffmind` modules (settings objects are
  built at import time) and truncates tables + flushes Redis around every test.
- Use the existing fixtures: `fake_services` (HTTP fake for scraper, LLM and
  embeddings), `fake_smtp` (in-process SMTP server). Do not replace real
  database/Redis integration with mocks.
- New tables must be added to the `TRUNCATE` statement in
  `tests/conftest.py::clean_state`.
- Playwright E2E specs live in `frontend/e2e/` and require the full Compose
  stack with the `mail` profile and email/reset env flags; use the existing
  helpers in `frontend/e2e/helpers.ts` and accessible selectors.

## Agent roles, skills and commands

Project config lives in `.opencode/opencode.jsonc` (permissions + loaded rules).
Always-on project rules are in `.opencode/rules/engineering.md` and
`.opencode/rules/security.md`.

Subagents (`.opencode/agents/`):

- `reviewer` — read-only review of current changes for bugs, regressions,
  missing tests; reports findings with file:line.
- `verifier` — read-only independent verification; runs checks and reports
  exact command evidence without editing.
- `security-reviewer` — read-only security review for auth, sessions, TOTP,
  rate limits, outbox, internal API, SSRF, secrets and logging.

Skills (`.opencode/skills/`, load when relevant or mention `@<skill-id>`):

- `backend-change` — Python API/worker/bot/core implementation workflow.
- `db-migration` — Alembic migration creation and round-trip verification.
- `frontend-change` — React/TypeScript UI changes and Playwright coverage.
- `rust-scraper-change` — Rust scraper changes, SSRF invariants and checks.
- `security-review` — security checklist and review workflow.
- `verify-changes` — change-aware verification and evidence reporting.

Commands (`.opencode/commands/`):

- `/verify [args]` — run verification (via `verifier` subagent).
- `/review [scope]` — review current changes (via `reviewer` subagent).
- `/security-review [scope]` — security review current changes.
- `/migrate [message]` — create/update and verify an Alembic migration.
- `/e2e [spec]` — run Playwright E2E against an isolated Compose stack.

For nontrivial changes, use the `reviewer` before finishing and `verifier` when
you need independent evidence. Use `security-reviewer` whenever auth, session,
input validation, internal endpoints, rate limiting, outbox, or scraper URL
handling is touched.

## Nested guides

- `packages/diffmind_core/AGENTS.md` — shared models and clients
- `services/AGENTS.md` — Python backend services
- `services/scraper/AGENTS.md` — Rust scraper
- `frontend/AGENTS.md` — frontend UI
- `migrations/AGENTS.md` — Alembic migrations
- `tests/AGENTS.md` — integration tests
