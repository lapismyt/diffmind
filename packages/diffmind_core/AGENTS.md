# diffmind_core (Shared Package)

`diffmind_core` is imported by the API, worker and scheduler. Keep it free of
service-specific dependencies and never import `diffmind_api`,
`diffmind_worker` or `diffmind_tg_bot` here.

## Contents

- `db/models.py` — all SQLAlchemy ORM models; imported by `migrations/env.py`
  and registered on `diffmind_core.db.base.metadata`. Any model change requires
  an Alembic migration in root `migrations/versions/` (read
  `migrations/AGENTS.md`).
- `db/base.py`, `db/mixins.py` — declarative base and shared mixins.
- `llm.py` — OpenAI-compatible chat client and prompt helpers.
- `embeddings.py` — OpenAI-compatible embeddings client, text building and
  batching helpers.
- `logging.py` — structured logging and request-id context.

## Conventions and guards

- Keep clients dependency-light (`httpx`) and configuration passed in via
  explicit config objects/constructor arguments rather than importing service
  settings singletons.
- Timeouts, proxy handling (`trust_env`/proxy URL), error types and retryable
  failure classification are part of the API. Degrade gracefully when optional
  LLM/embedding features are not configured; do not log API keys or request
  bodies containing secrets.
- The `ty` override for `models.py` only silences SQLAlchemy `mapped_column`
  assignment noise; keep annotations accurate and do not add broad ignores.
- When adding a model/table, update `tests/conftest.py` `TRUNCATE` list if the
  table is truncated between tests, and ensure API/worker tests cover it.
- Run backend static checks (`ruff`, `ty`) and `pytest -q` from the repo root
  after changes; model changes additionally require the migration round-trip.
