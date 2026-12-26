# Architecture

DiffMind is a web page change tracker split into small services around a shared
PostgreSQL database and RabbitMQ/Redis infrastructure. A React single-page app
lets users track pages, inspect diffs and ask questions about history; a
scheduler/worker pipeline performs checks in the background and delivers
Telegram or email notifications.

## Components

| Component | Location | Runtime | Responsibility |
| --- | --- | --- | --- |
| Web frontend | `frontend/` | Static React 19 + Vite build served by nginx | Sign-in, dashboard, page history, settings, AI Q&A |
| API | `services/diffmind_api/` | Python 3.15, FastAPI, Granian | Auth/sessions/2FA, users, pages, folders, tags, changes, AI endpoints, internal bot API, health and metrics |
| Worker | `services/diffmind_worker/` | Python, taskiq consumer (`taskiq-aio-pika`) | Page checks, snapshots/diffs, summaries, notifications, digests, emails, embeddings, retention |
| Scheduler | `services/diffmind_worker/` | Python process | Claims due rows in PostgreSQL and publishes tasks to RabbitMQ; owns the retention loop and backlog gauges |
| Telegram bot | `services/diffmind_tg_bot/` | Python, aiogram long polling | Deep-link account linking and read/toggle commands over the internal API |
| Scraper | `services/scraper/` | Rust, axum, headless Chromium (chromiumoxide) | Renders a URL, extracts normalized text, applies ignore regexes, hashes and diffs |
| Shared core | `packages/diffmind_core/` | Python package | SQLAlchemy models/base/logging, OpenAI-compatible LLM and embedding clients |
| Infrastructure | `deploy/` | Docker Compose, nginx, Prometheus/Grafana | Local and hardened production stacks, TLS edge, observability, backup script |
| Migrations | `migrations/` | Alembic | Versioned PostgreSQL/pgvector schema changes |

## High-level diagram

```text
Browser
  │
  ▼
nginx edge (dev: :8080, prod: :80 redirect + :443 TLS)
  ├── /            ──> frontend container (static React SPA)
  └── /api/v1/     ──> API (FastAPI, strips prefix)
                         ├── PostgreSQL (primary data, pgvector, outboxes)
                         ├── Redis (rate limits, distributed locks)
                         ├── RabbitMQ (publisher for manual checks? no — see below)
                         └── internal API <── Telegram bot (aiogram, long polling)

PostgreSQL due pages ──> scheduler ──> RabbitMQ [checks] ──> worker
                                                              ├──> Rust scraper ──> headless Chromium
                                                              ├──> PostgreSQL (snapshots, changes)
                                                              ├──> LLM API (optional summary)
                                                              ├──> RabbitMQ [notifications] ──> worker ──> Telegram
                                                              └──> RabbitMQ [embeddings] ──> worker ──> Embeddings API ──> pgvector

PostgreSQL pending notifications/digests/emails ──> scheduler ──> RabbitMQ [notifications|emails] ──> worker
```

Notes:

- The API never calls the scraper, LLM, SMTP or Telegram directly for background
  work. It writes rows to PostgreSQL (pages with `next_check_at`, `changes`,
  `notification_digests`, `email_messages`) and lets the scheduler dispatch
  them. It does call the LLM/embeddings API synchronously for the interactive
  `/changes/{id}/summarize` and `/pages/{id}/ask` endpoints.
- The API does **not** publish to RabbitMQ; manual check requests only set
  `next_check_at` to now, and the scheduler picks them up on its next loop.
- `GET /features` lets the frontend discover which optional integrations
  (Telegram, LLM, embeddings, password reset) are configured without exposing
  secrets.

## Service responsibilities

### API (`diffmind_api`)

- FastAPI application started by Granian (`diffmind_api.main:app`). It runs
  Alembic migrations before starting in Compose (`alembic upgrade head`).
- Uses an async SQLAlchemy engine/asyncpg session per request, Redis for atomic
  rate-limit counters, and JWT access tokens tied to database refresh sessions.
- Enforces ownership for every user-scoped row (pages, changes, tags, folders,
  sessions, internal Telegram lookups). Cross-user resource access is reported as
  not found.
- All routes are JSON-oriented: validation errors are normalized into a single
  human-readable `detail` string; non-JSON `Accept` gets `406`; non-JSON request
  bodies get `415`.
- Adds security headers on every response, assigns/propagates `X-Request-ID`
  and records Prometheus HTTP metrics (except `/metrics`).
- Provides `/health`, `/ready` and `/metrics`; the remaining routes are
  described in [API reference](api.md).

### Worker (`diffmind_worker` tasks)

The worker consumes four RabbitMQ queues: `checks`, `notifications`, `emails`
and `embeddings`; rejected messages go to the `taskiq.dead_letter` queue
(`taskiq.dead_letter`). Each task is idempotent under retries/replays:

- **`check_page`** (`checks`): takes a per-page Redis lock, reads the latest
  snapshot, calls `POST /check` on the scraper, and inside a PostgreSQL row-lock
  transaction writes a baseline snapshot or a new snapshot + change. Stale
  results (if another check already advanced the page) are discarded. Failures
  update `last_status='error'` and schedule exponential backoff capped at the
  page interval. See [Worker and scheduler](worker.md#check_pagepage_id--queue-checks).
- **`send_notification`** (`notifications`): sends an instant Telegram message
  for a single change, applying notification mode, per-page mute and quiet
  hours. Forbidden chats unlink the account; transient failures retry with
  backoff.
- **`send_digest`** (`notifications`): sends a daily/weekly HTML digest grouped
  by page, split into messages under Telegram limits.
- **`send_email`** (`emails`): sends a verification or password-reset email
  from the `email_messages` outbox and retries SMTP failures.
- **`embed_change`** (`embeddings`): embeds a change's summary/diff via an
  OpenAI-compatible endpoint and upserts a `change_embeddings` row.

### Scheduler (`diffmind_worker.scheduler`)

A single long-running loop (default every 5 s) that:

1. Claims due active pages with `SELECT ... FOR UPDATE SKIP LOCKED`, sets a
   short claim lease (`PAGE_LOCK_TTL_SECONDS`), and publishes `check_page`.
2. Claims pending instant notifications, pending digests, pending emails and
   pending embeddings (batch limits and next-attempt times) and publishes the
   matching tasks.
3. Creates due daily/weekly `notification_digests` rows lazily on the scheduler
   loop based on each user's local timezone/day/hour.
4. Updates backlog gauges for Prometheus.
5. Runs retention (at startup and every `RETENTION_INTERVAL_SECONDS`) to prune
   old/excess changes and unreferenced snapshots.

The scheduler only dispatches; the worker owns delivery and final status
updates. If the scheduler is down, API requests still work but no background
tasks are dispatched.

### Scraper (`diffmind_scraper`)

A stateless Rust axum service with `GET /health` and `POST /check`. It launches
a short-lived headless Chromium, validates URLs against an SSRF blocklist at
navigation, redirects, every intercepted subresource request and the final URL,
extracts normalized text from the body or a CSS selector, applies regex line
filters, truncates/hashes content and optionally computes a unified diff against
`previous_content`. Details: [Scraper](scraper.md).

### Telegram bot (`diffmind_tg_bot`)

An aiogram bot using long polling. It stores no domain data; it calls the API's
`/internal/telegram/*` endpoints with `X-Internal-Token`. If
`TELEGRAM_BOT_TOKEN` is empty, it logs an error and stays idle instead of
crashing.

### Frontend (`frontend`)

A React SPA with client-side routes. The access token lives only in memory;
the browser holds the refresh token in an `httpOnly` cookie. On startup and on
a `401`, the client calls `/auth/refresh` (concurrent refresh calls are
collapsed into one promise) and retries the original request once. Optional UI
cards/controls are gated by `/features`. Details: [Frontend](frontend.md).

## Key flows

### Registration and sign-in (with optional email verification/2FA)

```text
POST /auth/register
  ├─ validate input, optional breach check, Argon2 hash
  ├─ insert user; if EMAIL_VERIFICATION_ENABLED: insert pending email_messages row in same tx
  └─ 201 UserOut
        │
        ▼ scheduler sees pending email -> emails queue -> worker SMTP
POST /auth/login
  ├─ rate limit per IP + email; constant-time-ish unknown-user hash check
  ├─ unverified + verification enabled -> 403
  ├─ 2FA enabled -> 202 {challenge_token}; POST /auth/login/2fa with TOTP/recovery code -> tokens
  └─ otherwise create refresh session (hash stored), set refresh cookie, return access JWT
```

- Access JWTs are HS256, short-lived (`ACCESS_TOKEN_TTL_MINUTES`, default 15)
  and carry `sub` (user id), `sid` (refresh session id), `type=access`, `exp`.
- A request is authenticated only if the JWT is valid **and** the referenced
  `refresh_sessions` row is unrevoked and unexpired. Logout, password change,
  password reset, 2FA enable/disable and session revocation therefore
  invalidate access tokens immediately.
- Refresh tokens are opaque random strings; only their SHA-256 hashes are
  stored. Every refresh rotates the token. Replaying a revoked token outside
  `REFRESH_REUSE_GRACE_SECONDS` revokes every unrevoked session in that token
  family. Logout revokes the current session; password change/reset revoke all
  sessions.
- Email verification/reset tokens are stored only as SHA-256 hashes with
  expiry and resend cooldowns. The outbox (`email_messages`) is written in the
  same transaction as the user/token update and delivered asynchronously.

### Creating and checking a page

```text
POST /pages
  ├─ lock user row, enforce MAX_PAGES_PER_USER
  ├─ validate tags/folder ownership, insert page with next_check_at = now
  └─ 201 PageOut
        │
        ▼ scheduler (<= scheduler_interval_seconds)
claims due page, moves next_check_at forward as a lease, publishes check_page
        │
        ▼ worker check_page
Redis lock per page ──> read latest snapshot ──> POST scraper /check
       │                                              │
       │                                      failure: backoff, last_status=error
       ▼
PostgreSQL transaction with page row lock:
  - if latest snapshot changed since read -> discard stale result
  - update page status/title/next_check_at = now + interval
  - baseline_reset_pending or no previous snapshot -> store baseline only
  - content changed -> insert new snapshot + change (unique page/new snapshot)
        │
        ▼ (if LLM configured)
optional summary; summary failure does not lose the change; resets embedding state
        │
        ▼ scheduler next loop
notifications queue -> instant Telegram OR digest period OR email outbox flows
```

Changing a page's `selector` or `ignore_patterns` sets
`baseline_reset_pending=true` and schedules an immediate check. The next check
stores a fresh baseline and does not emit a change, avoiding false diffs caused
by different extraction settings.

### Notifications, digests and quiet hours

- Mode is per user: `instant`, `daily_digest` or `weekly_digest`
  (`users.notification_mode`), with digest hour/weekday, optional quiet-hours
  window and IANA timezone.
- Muting a page (`tracked_pages.notify_enabled=false`) immediately suppresses
  pending notifications/digest inclusion; unmuting affects only future changes
  (unmuting does not replay changes accumulated while muted).
- For instant mode, the scheduler claims pending, unmuted changes whose
  `notified_at` is null and `notification_attempts < NOTIFICATION_MAX_ATTEMPTS`;
  worker applies quiet-hours deferral (does not consume an attempt), then sends
  HTML to the linked `tg_id`. Telegram `Forbidden` unlinks the account and marks
  the change failed; transient errors retry with exponential backoff.
- For digest modes, the scheduler creates one `notification_digests` row per
  user/period (`daily` or `weekly`). Due creation is based on local time; muted
  pages are excluded; empty periods are recorded as `empty` without queueing.
  The worker sends one or more HTML messages grouped by page (up to 5 changes
  per page per digest, 240-char snippets), marks the digest/counted changes
  notified, or retries/fails it.

### Embeddings and AI question answering

- A change gets a summary optionally from the LLM (worker on creation; API on
  `POST /changes/{id}/summarize`). Re-summarizing resets embedding attempts so
  the embedding is refreshed.
- If an embedding model is configured (`EMBEDDING_MODEL` plus base URL/key,
  falling back to `LLM_*` base URL/key), the scheduler claims changes without a
  matching embedding (or with a stale model/retry due) and publishes
  `embed_change`. The worker stores a `vector` in `change_embeddings` (pgvector).
- `POST /pages/{id}/ask` (and the bot's `/ask`) calls the LLM with a question.
  When semantic search is configured and succeeds, it embeds the question,
  retrieves the closest `MAX_SEMANTIC_CHANGES` (8) changes by cosine distance
  for the same model, merges the latest 4 changes, dedupes and caps history at
  `MAX_CHANGES_FOR_QA` (12). If embeddings are unavailable/not configured, it
  falls back to the latest 12 changes. If the LLM itself is not configured,
  both summary and ask endpoints return `503`.
- LLM/embedding calls happen outside open DB transactions (the session is
  committed before the network call), and errors become `502` for interactive
  API calls or logged warnings/retries in the worker.

### Account deletion

`DELETE /users/me` re-verifies the password and deletes the user row inside a
transaction. Foreign keys with `ON DELETE CASCADE` remove pages, snapshots,
changes, tags, folders, sessions, recovery codes, digests, emails and
embeddings; folders referenced by pages use `SET NULL` but are owned by the
same deleted user. There is no grace period or undo.

## Reliability and concurrency

| Concern | Mechanism |
| --- | --- |
| Duplicate page checks | Redis lock `diffmind:lock:page:{id}` + stale-snapshot check inside a PostgreSQL row-lock transaction + unique `(page_id, new_snapshot_id)` constraint |
| Retryable page failures | `consecutive_failures` with exponential delay `min(base * 2^(failures-1), interval)` |
| Due-page dispatch exactly-once-ish | Scheduler `FOR UPDATE SKIP LOCKED` + short claim lease in `next_check_at`; worker finalizes the next interval |
| Notification retries | Outbox columns on `changes` (`notification_attempts`, `next_attempt_at`, `notified_at`, `notification_error`); scheduler claims, worker marks |
| Duplicate sends | Redis locks per change/digest/email; DB status checks re-read inside locks |
| Digest dedupe | Unique `(user_id, period_date)` and pending digest change-id exclusion |
| Email outbox | `email_messages` rows written transactionally; partial unique index prevents duplicate pending message per user/kind; sent/failed/cancelled states |
| Embedding retries | Scheduler claims missing/stale embeddings with `SKIP LOCKED`; worker upserts by `change_id`; attempts/backoff columns on `changes` |
| Redis unavailable | Rate-limit checks fail closed when `RATE_LIMIT_FAIL_CLOSED=true` (production enforced); worker locks fail open and rely on DB guards; readiness reports Redis error |
| Rate limits | Atomic Redis Lua `INCR`/`EXPIRE` keys keyed by hashed IP/email/user, optional `Retry-After` |
| Transactional consistency | User page quota uses a user row lock; bulk actions run in one transaction; notification/digest marking and email/token updates happen transactionally |
| Scheduler crash | Claimed `next_check_at` leases are re-claimed after expiry; no task loss for rows that remain due |
| Retention | Batched deletes with per-page cap and orphan snapshot cleanup; always preserves each page's latest snapshot |

### Transaction boundaries and external calls

- FastAPI request sessions commit before calling LLM/embeddings providers so a
  slow external call never holds a database connection/transaction open.
- SMTP and Telegram calls happen only in worker tasks, never in API handlers.
- The scraper call happens outside a DB write transaction; the resulting data is
  persisted only after a fresh row-lock check confirms the expected baseline.

## Design trade-offs and limitations

- Headless Chromium renders public pages without authentication, cookies or
  anti-bot solving. JS-heavy sites work, but login-gated pages do not.
- SSRF protection is application-level in the scraper; hostile multi-tenant
  deployments should add network egress restrictions/outbound proxy as defense
  in depth.
- Semantic retrieval is a brute-force pgvector cosine scan over a page's
  capped history (no ANN index); history is bounded by retention and the query
  merges only the top semantic + recent changes.
- The scheduler is a single loop designed for one replica; batch claims use
  `SKIP LOCKED`, but the retention loop and digest creation are naturally
  serialized by uniqueness/locking rather than horizontally partitioned.
- Telegram delivery errors beyond retries and forbidden-chat unlinking are only
  stored in `notification_error`; there is no admin UI/dead-letter replay UI.
- 2FA has no "remember this device" option; a code is required on every login.
- The observability profile and Mailpit are development/staging aids; the
  production Compose stack expects external SMTP and monitoring integration.
