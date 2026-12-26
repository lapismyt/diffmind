# DiffMind documentation

This directory contains the detailed reference documentation for DiffMind. The
repository [README](../README.md) is the product overview and quick-start guide;
the pages below go deeper into each component and operational concern.

## Start here

| If you want to... | Read |
| --- | --- |
| Understand the whole system and its data flows | [Architecture](architecture.md) |
| Call the HTTP API or understand request/response contracts | [API reference](api.md) |
| Configure services, secrets, AI, SMTP or rate limits | [Configuration](configuration.md) |
| Understand tables, constraints, migrations and retention | [Database](database.md) |
| Understand queues, retries, digests and the scheduler | [Worker and scheduler](worker.md) |
| Understand the Rust rendering/diff service and SSRF policy | [Scraper](scraper.md) |
| Set up or use the Telegram bot | [Telegram bot](telegram-bot.md) |
| Understand the React UI, routes and E2E tests | [Frontend](frontend.md) |
| Run locally, in Docker Compose, or deploy to production | [Deployment](deployment.md) |
| Develop, test, migrate and verify changes | [Development](development.md) |
| Monitor, alert, back up, restore and troubleshoot | [Operations](operations.md) |
| Review the security model and production hardening | [Security](security.md) |

## Documentation map

- **[Architecture](architecture.md)** — components, request and background
  flows, concurrency model, reliability patterns and design trade-offs.
- **[API reference](api.md)** — conventions, authentication, error format,
  every public and internal endpoint, pagination and status codes.
- **[Configuration](configuration.md)** — every environment variable, defaults,
  service ownership, production validation rules and optional integrations.
- **[Database](database.md)** — PostgreSQL/pgvector schema, relationships,
  indexes, Alembic migration chain and data lifecycle.
- **[Worker and scheduler](worker.md)** — taskiq queues, task semantics, retry
  and backoff rules, notification digests, email outbox, embeddings and
  retention jobs.
- **[Scraper](scraper.md)** — `/check` contract, extraction and diff behaviour,
  limits, error codes and SSRF protection.
- **[Telegram bot](telegram-bot.md)** — account linking, commands, message
  behaviour and configuration.
- **[Frontend](frontend.md)** — screens, routes, API client/session handling,
  feature gating, accessibility and Playwright tests.
- **[Deployment](deployment.md)** — development and production Docker Compose
  stacks, ports, volumes, nginx/TLS, upgrades, backup and restore.
- **[Development](development.md)** — prerequisites, local workflow, checks,
  tests, migrations, CI jobs and repository layout.
- **[Operations](operations.md)** — health checks, metrics, alerts, logging,
  routine procedures and troubleshooting.
- **[Security](security.md)** — authentication/session model, 2FA, password
  policy, rate limits, scraper SSRF controls, headers, secrets and hardening
  recommendations.

## Conventions used in these docs

- Commands are run from the repository root unless a different working
  directory is shown.
- `localhost` URLs describe the development Compose stack or a local process.
  In production the same paths are served under `https://<host>/api/v1/...`.
- Values such as `replace-with-...` are placeholders. Never commit real
  `.env`, `.env.prod`, tokens, keys or certificates.
- The documentation describes the code in this repository at the time of
  writing. When behaviour, settings or deployment topology changes, update the
  related page and the root [README](../README.md) together.
