---
name: DB Migration
description: Create, review and verify Alembic database migrations for DiffMind model changes with a safe downgrade and PostgreSQL round trip
---

# Database Migration Workflow

Use whenever `packages/diffmind_core/src/diffmind_core/db/models.py` changes or
a new/changed migration is needed. Read `migrations/AGENTS.md` first.

## 1. Preconditions

- Read `AGENTS.md`, `packages/diffmind_core/AGENTS.md` and
  `migrations/AGENTS.md`.
- Inspect `git status --short` and the model diff; make sure the model change is
  intentional and updates all related code/tests.
- Start PostgreSQL if needed (do not edit the user's `.env`):

```bash
docker compose --env-file .env.example -f deploy/docker-compose.dev.yml up -d postgres
export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
uv run alembic heads    # must show exactly one head before adding a revision
uv run alembic upgrade head
```

## 2. Generate

From the repository root:

```bash
uv run alembic revision --autogenerate -m "concise_lowercase_message"
```

- The filename is generated as `YYYYMMDD_<revision>_<slug>.py` by `alembic.ini`.
- Keep the revision chain linear: `down_revision` must point to the previous
  single head. Never branch or splice history to avoid a new migration.
- Do not edit already applied/released migrations; add a fix-up migration instead.

## 3. Review and edit the migration

Always open the generated file and check:
- `revision` / `down_revision` chain and filename are correct.
- Imports follow existing style (sorted, `from collections.abc import Sequence`,
  `import sqlalchemy as sa`, `from alembic import op`).
- Column types/nullability/defaults and indexes match the model (`env.py` enables
  `compare_type` and `compare_server_default`).
- Adding a non-null column: add nullable → backfill existing rows → alter to
  non-null (see `migrations/versions/20261228_f4c6e8a0b2d4_refresh_session_families.py`).
- Data backfills use `op.execute(...)` with static/parameter-safe SQL; never
  interpolate untrusted input.
- `downgrade()` is real and drops/restores indexes, constraints, columns and
  tables in reverse dependency order. Do not leave `pass` for destructive changes.
- Keep migrations idempotent where practical and avoid locking large tables
  unnecessarily; preserve existing data.

If a new table was added, add it to the `TRUNCATE` list in
`tests/conftest.py::clean_state`.

## 4. Verify

```bash
uv run ruff check migrations tests
uv run ruff format --check migrations tests
uv run ty check migrations tests
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic upgrade head
# pytest from a neutral cwd so the local .env cannot override test defaults:
REPO_ROOT="$PWD"
mkdir -p /tmp/opencode/diffmind-test-cwd
(cd /tmp/opencode/diffmind-test-cwd && uv run --project "$REPO_ROOT" pytest "$REPO_ROOT/tests" -q)
```

Or `./.opencode/scripts/verify.sh --backend` (with PostgreSQL/Redis running).
Record exact command results. If PostgreSQL is unreachable, report the migration
checks as SKIPPED/BLOCKED with the reason; do not claim the round trip passed.

## 5. Finish

Report: migration file path, revision ID/down_revision, what changed in the
schema and data, commands/results, and any manual follow-ups (e.g. production
backup/lock considerations). For complex data migrations, ask `reviewer` to
inspect the migration.
