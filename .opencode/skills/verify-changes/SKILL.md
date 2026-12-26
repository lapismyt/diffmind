---
name: Verify Changes
description: Select and run the right DiffMind checks for the current changes, handle missing infrastructure honestly, and report exact verification evidence
---

# Verify Changes Workflow

Use this whenever you are about to claim work is done or asked to verify the
working tree. Read `AGENTS.md` and `.opencode/rules/engineering.md` first.

## 1. Inspect the change set

```bash
git status --short
git diff --stat
```

Include untracked files: they are not in `git diff`, so inspect them directly.
Identify touched areas:

| Changed paths | Checks |
| --- | --- |
| `packages/`, `services/diffmind_api|worker|tg_bot/`, `migrations/`, `tests/`, root Python config | ruff lint, ruff format check, `ty`, backend integration tests (PostgreSQL + Redis needed), migration round trip if migrations/models changed |
| `services/scraper/` | `cargo fmt --check`, `cargo clippy --all-targets --locked -- -D warnings`, `cargo test --locked` |
| `frontend/` | `npm run build` (tsc + vite); audit/Playwright when relevant |
| `deploy/`, `.env.example` | `docker compose --env-file .env.example -f deploy/docker-compose.dev.yml config -q` |
| `.opencode/`, `AGENTS.md`, docs | script syntax (`bash -n`), config/schema validation, agent/skill loading check |

## 2. Run verification

Preferred entry point:

```bash
./.opencode/scripts/verify.sh              # auto-detect from git changes
./.opencode/scripts/verify.sh --all        # all static checks + tests if infra is up
./.opencode/scripts/verify.sh --backend
./.opencode/scripts/verify.sh --rust
./.opencode/scripts/verify.sh --frontend
./.opencode/scripts/verify.sh --all --require-tests   # fail if PG/Redis unavailable
./.opencode/scripts/verify.sh --audit      # include dependency audits
```

Individual commands are listed in `AGENTS.md`. For backend tests/migrations:

```bash
docker compose --env-file .env.example -f deploy/docker-compose.dev.yml up -d postgres redis
export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
export REDIS_URL=redis://localhost:6379/0
uv run alembic upgrade head
uv run pytest -q
```

Important local `.env` nuance: pydantic-settings loads `.env` from the current
working directory, so a developer `.env` (e.g. `EMAIL_VERIFICATION_ENABLED=true`)
can make tests fail even though CI is green. `verify.sh` runs pytest from
`/tmp/opencode/diffmind-test-cwd` with `uv run --project <repo>`; do the same
(or override the relevant env vars) for deterministic manual runs.

If tests or migrations are relevant but infrastructure is missing, either start
the services (and report that you did) or mark those checks SKIPPED with the
exact reason. Do not present SKIPPED as PASS. Do not weaken or skip tests to
get green.

E2E only when relevant or requested:

```bash
./.opencode/scripts/e2e.sh [playwright args]
```

This builds and tears down an isolated Compose project (`diffmind-e2e`) with
Mailpit; never modify the user's `.env` or use `down -v` on the default stack.

## 3. Report evidence

In your final response include:
- exact commands run and PASS/FAIL/SKIP per check (plus failure excerpt when
  relevant; include exit codes for failures);
- anything not run and why;
- any untracked/generated files you intentionally left or created;
- if using `verifier`, include its verdict and significant gaps.

Only say "all checks passed" when every executed check actually passed and the
remaining checks are not applicable or are explicitly reported as skipped.
