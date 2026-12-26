# Alembic Migrations

Migrations live in `migrations/versions/` and are configured by `alembic.ini`
(`file_template = %(year)d%(month).2d%(day).2d_%(rev)s_%(slug)s`). Metadata is
imported from `diffmind_core.db.models`; `migrations/env.py` uses the async
engine and overrides `sqlalchemy.url` from `DATABASE_URL`.

## Rules

- Every ORM model/schema change in `packages/diffmind_core/src/diffmind_core/db/models.py`
  must have a matching migration. Check that `uv run alembic heads` reports a
  single head before creating a new revision.
- Generate with autogenerate from the repo root (PostgreSQL running and at the
  previous head):

  ```bash
  uv run alembic upgrade head
  uv run alembic revision --autogenerate -m "concise description"
  ```

  Use lowercase, descriptive messages (existing files use e.g.
  `add_page_folders`, `two_factor_auth`). Review the generated file carefully:
  autogenerate can miss defaults, server defaults, constraint/index renames or
  data backfills.
- Keep revision chains linear (`down_revision` points to the previous single
  head; never branch/splice without a migration plan). Do not edit already
  applied/released migrations unless the user explicitly asks; add a new fix-up
  migration instead.
- Always implement a real `downgrade()`, not `pass` for destructive schema
  changes. For adding non-null columns safely: add nullable, backfill existing
  rows, then alter to non-null (see
  `20261228_f4c6e8a0b2d4_refresh_session_families.py`). Preserve data in
  downgrade where feasible and drop dependent indexes/constraints in reverse
  order.
- Keep imports and types consistent with existing migrations (`from collections.abc import Sequence`,
  `import sqlalchemy as sa`, `from alembic import op`); `ty` and `ruff` lint
  migration files too. Raw SQL via `op.execute` is fine for static backfills;
  never build SQL from untrusted input.
- New tables must also be added to the `TRUNCATE` list in
  `tests/conftest.py::clean_state` so integration tests stay isolated.
- After editing models/migrations, verify the round trip against PostgreSQL:

  ```bash
  export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
  uv run alembic upgrade head
  uv run alembic downgrade -1
  uv run alembic upgrade head
  uv run pytest -q
  ```

  The migration round trip is part of CI and `.opencode/scripts/verify.sh`
  (when the changed-files detector or `--all` includes migrations).
- If PostgreSQL is not running, start it with the dev Compose file (see root
  `AGENTS.md`) or explicitly report the migration checks as NOT RUN.

Load the `db-migration` skill for the step-by-step workflow.
