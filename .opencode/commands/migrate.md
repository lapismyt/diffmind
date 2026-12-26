---
description: Create or update an Alembic migration and verify the PostgreSQL round trip
---

Load the `db-migration` skill and follow `migrations/AGENTS.md`.

Inspect the current model changes (`git diff` / `git status --short`), check
`uv run alembic heads`, create or update the migration, review it for data
safety and a real `downgrade()`, and verify the upgrade/downgrade/upgrade round
trip against PostgreSQL (start PostgreSQL from the dev Compose file if needed
and report that). Update tests/`TRUNCATE` list if a new table was added. Report
the migration file, revision chain and exact commands/results.

Migration message/context: $ARGUMENTS
