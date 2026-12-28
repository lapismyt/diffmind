# Worker and scheduler

`services/diffmind_worker` contains two entry points built on the same code and
settings:

- **Worker** (`taskiq worker diffmind_worker.broker:broker diffmind_worker.tasks`)
  consumes RabbitMQ tasks and performs page checks, summaries, Telegram
  delivery, digests, emails and embeddings.
- **Scheduler** (`python -m diffmind_worker.scheduler`) runs an `asyncio` loop
  that claims due work from PostgreSQL with `FOR UPDATE SKIP LOCKED`, publishes
  tasks, updates backlog gauges and periodically runs retention.

Both processes use `diffmind_worker.settings.Settings`; see
[Configuration](configuration.md) for every variable and default. State lives in
PostgreSQL (`packages/diffmind_core/src/diffmind_core/db/models.py`); see
[Database](database.md). RabbitMQ and Redis are transport/locking only.

## Queues and broker

`diffmind_worker/broker.py` creates an `AioPikaBroker` with four queues and one
dead-letter queue:

| Queue | Tasks | Producer |
| --- | --- | --- |
| `checks` | `check_page(page_id)` | Scheduler (due pages), API (`POST /pages/{id}/check`) |
| `notifications` | `send_notification(change_id)`, `send_digest(digest_id)` | Scheduler |
| `emails` | `send_email(email_id)` | Scheduler (from `email_messages`) |
| `embeddings` | `embed_change(change_id)` | Scheduler |
| `taskiq.dead_letter` | rejected/unroutable messages | RabbitMQ/taskiq |

Compose starts the worker with `--workers 1`, so one taskiq process consumes
each queue sequentially. Multiple replicas are safe: Redis locks and database
row locks/unique constraints make duplicate deliveries idempotent, and stale
scrape results are dropped.

Notification delivery fans out to every configured channel: Telegram (if
linked), email (if enabled and verified) and the signed webhook. A change whose
page `alert_condition` does not match is marked filtered without consuming
retries; if any channel fails the notification is retried until the attempt cap
(at-least-once delivery, so already successful channels may receive duplicates).
Webhook delivery resolves once, blocks non-public addresses, pins the validated
IP for the connection, disables redirects/proxy env and sends
`X-DiffMind-Signature`.

## Scheduler advisory lock and tracing

`run_scheduler()` acquires a PostgreSQL session-level advisory lock
(`pg_try_advisory_lock(727001001)`) before dispatching so only one scheduler
replica dispatches at a time; the lock is released in a `finally` block and on
connection loss. When `OTEL_TRACES_ENABLED=true`, the worker and API configure
an OTLP/HTTP tracer provider and instrument SQLAlchemy/HTTPX (API also
instrumented FastAPI).

## Redis locks

`diffmind_worker/lock.py` implements a token-based `SET key token NX EX ttl` lock
and releases it with a Lua compare-and-delete script.

| Lock key | TTL setting (default) | Holder |
| --- | --- | --- |
| `diffmind:lock:page:{page_id}` | `PAGE_LOCK_TTL_SECONDS` (180 s) | `check_page` |
| `diffmind:lock:notification:{change_id}` | `NOTIFICATION_RETRY_BASE_SECONDS` (60 s) | `send_notification` |
| `diffmind:lock:digest:{digest_id}` | `NOTIFICATION_RETRY_BASE_SECONDS` (60 s) | `send_digest` |
| `diffmind:lock:email:{email_id}` | `EMAIL_LOCK_TTL_SECONDS` (180 s) | `send_email` |

Locks **fail open** when Redis is unavailable (the task proceeds and logs the
error). Correctness therefore does not rely on Redis alone: the database
transaction re-reads the latest snapshot, checks `notified_at`/status columns,
uses unique constraints and upserts.

## Scheduler loop

`run_scheduler()` starts the broker, then repeats every
`SCHEDULER_INTERVAL_SECONDS` (default 5 s). Each iteration isolates failures:
an exception in one iteration is logged and the loop continues. The loop calls,
in order:

1. **`dispatch_due_pages`** — in one transaction, select up to
   `SCHEDULER_BATCH_SIZE` (50) active pages with `next_check_at <= now`,
   ordered by `next_check_at`, `FOR UPDATE SKIP LOCKED`. Each page's
   `next_check_at` is set to `now + PAGE_LOCK_TTL_SECONDS` as a short claim
   lease; after committing, `check_page.kiq(page_id=...)` is published for each
   claimed page.
2. **`dispatch_pending_notifications`** — claim up to 50 changes that have
   `notified_at IS NULL`, `notification_attempts < NOTIFICATION_MAX_ATTEMPTS`,
   belong to users in `instant` mode and pages with `notify_enabled = true`, and
   whose `notification_next_attempt_at` is null or due. Claimed rows get
   `next_attempt_at = now + NOTIFICATION_RETRY_BASE_SECONDS`; `send_notification`
   tasks are published.
3. **`dispatch_pending_digests`** — for every user in daily/weekly digest mode
   with a linked Telegram account, verified email notifications or webhook,
   create a digest row when a period is due
   (idempotent per `(user_id, period_date)`), then claim pending digests with
   attempts left and `next_attempt_at <= now` (up to 50) and publish
   `send_digest`.
4. **`dispatch_pending_emails`** — claim up to 50 pending `email_messages`
   rows (`sent_at`, `failed_at`, `cancelled_at` all null, attempts left,
   `next_attempt_at <= now`), set the claim lease, publish `send_email`.
5. **`dispatch_pending_embeddings`** — only when an embedding model is
   configured. Select up to `EMBEDDING_BATCH_SIZE` (20) changes with fewer
   than `EMBEDDING_MAX_ATTEMPTS` either lacking an embedding, having an
   embedding from a different model, or due for retry. Publish `embed_change`.
6. **`update_backlog_gauges`** — recompute Prometheus gauges for due pages,
   pending notifications, pending digests, pending emails and pending
   embeddings.
7. **Retention** — run `run_retention()` at most once per
   `RETENTION_INTERVAL_SECONDS` (default 3600 s; first iteration runs it when
   enabled). See [Retention](#retention).

Publishing failures leave the claim lease in place, so the next loop retries
after the lease expires. The scheduler does not render pages or call external
APIs; it only reads/writes PostgreSQL and RabbitMQ. Its optional metrics HTTP
server listens on `SCHEDULER_METRICS_PORT` (9101).

## Task semantics

### `check_page(page_id)` — queue `checks`

1. Acquire `diffmind:lock:page:{page_id}`; if not acquired, log and return.
2. Read the page (must exist and be active) and the latest snapshot. A missing
   page or inactive page returns without error.
3. POST to the scraper's `/check` with `url`, `selector`, `ignore_patterns`
   and `previous_content` (latest snapshot content, if any). HTTP client
   timeout is 90 s connect 10 s, with proxy environment variables ignored.
4. Any scraper/network/validation exception calls `_mark_error`:
   - increments `consecutive_failures`,
   - sets `last_checked_at = now`, `last_status = "error"`,
   - stores `last_error = str(exc)[:2000]`,
   - schedules `next_check_at = now + retry_delay`, where
     `retry_delay = min(PAGE_RETRY_BASE_SECONDS * 2^min(failures - 1, 10), interval_seconds)`.
5. In one transaction lock the page row `FOR UPDATE` and re-read the latest
   snapshot ID. If it differs from the snapshot read before scraping, another
   worker advanced the page; discard this stale result without writing.
6. Update the page: `last_checked_at = now`, `last_status = "ok"`,
   `last_error = null`, `consecutive_failures = 0`,
   `next_check_at = now + interval_seconds`, and refresh `title` when the
   scraper returned a non-empty title.
7. Snapshot/change decision:
   - `baseline_reset_pending = true` (set by the API when selector or ignore
     patterns change): store a new snapshot as baseline, clear the flag, create
     no change.
   - No previous snapshot: store the first snapshot as baseline, create no
     change.
   - Content changed (`changed` from scraper or `content_hash` differs): store a
     new snapshot and insert a `changes` row with
     `INSERT ... ON CONFLICT (page_id, new_snapshot_id) DO NOTHING RETURNING id`.
     The diff comes from the scraper response.
   - Otherwise: no new snapshot or change (only page status/timestamps update).
8. If a new change ID was returned, attempt an AI summary immediately when the
   LLM is configured. Summary failures are logged and metered but never fail
   the check; the change remains without a summary and can be summarized later
   via the API. A successful summary sets `changes.summary` and resets the
   change's embedding attempt counters so the new summary is embedded.

Metrics: `diffmind_page_checks_total{status="ok|error"}`,
`diffmind_page_check_duration_seconds`, `diffmind_changes_created_total`,
`diffmind_llm_requests_total{operation="summary"}`.

### `send_notification(change_id)` — queue `notifications`

Acquire the per-change notification lock. Then:

- No `TELEGRAM_BOT_TOKEN`: mark the change permanently failed with attempt
  increment and error `TELEGRAM_BOT_TOKEN is not configured`.
- Already `notified_at`: return.
- User has no `tg_id`: mark failed (fatal) with `Telegram account is not linked`.
- User is not in `instant` mode or page has `notify_enabled = false`: return
  without marking, so digest mode can include the change later and muted pages
  stay unnotified.
- `now` falls in the user's local quiet hours: defer with
  `notification_next_attempt_at = quiet hours end`, without consuming an
  attempt.
- Otherwise send an HTML Telegram message built from the display name (or
  title/URL), page link, stored summary or diff excerpt (notification text is
  truncated).
  - On success set `notified_at = now`.
  - `TelegramForbiddenError` clears `users.tg_id`, marks the change failed
    (fatal) and includes the Telegram error.
  - Other exceptions increment `notification_attempts`, store
    `notification_error = str(exc)[:2000]`, and if attempts reach
    `NOTIFICATION_MAX_ATTEMPTS` (or the error is fatal) set `notified_at = now`
    and clear `notification_next_attempt_at` to mark the change terminal;
    otherwise set
    `notification_next_attempt_at = now + NOTIFICATION_RETRY_BASE_SECONDS * 2^min(attempts - 1, 10)`.

`notified_at` therefore means "notification processing finished" — it is set on
success, on permanent failure (including a fatal error or exhausted attempts),
but not when a change is skipped for digest mode, a muted page or quiet hours.
The `diffmind_notifications_total{status}` counter distinguishes `sent`,
`failed`, `retry` and `deferred`.

### Digests — queue `notifications`

Configured per user: `notification_mode` (`daily_digest` or `weekly_digest`),
`digest_hour`, `digest_weekday` (Monday = 0) and `timezone`.

`digest_due_period()` evaluates local time. A daily digest is due once per local
date when `local_now.hour >= digest_hour`; a weekly digest additionally
requires `local_now.weekday() == digest_weekday`. The period is not created
again for the same `(user_id, period_date)`.

When due, the scheduler locks the user row and collects all unnotified changes
on the user's pages with `notify_enabled = true`, excluding change IDs already
listed in another pending digest (so changes cannot appear in two pending
digests). If none exist, an `empty` digest row is inserted (and metered)
without sending anything. Otherwise a `pending` digest is created with
`scheduled_for` at the configured local hour and `next_attempt_at` deferred to
the end of quiet hours if applicable.

`send_digest(digest_id)` locks the digest via Redis, sends grouped messages
(per-page blocks, at most 5 changes per page, snippets capped at 240 chars,
messages split under 4000 characters), marks the digest `sent` and sets
`notified_at` for its changes, or marks it `failed` (fatal on forbidden chat,
with `tg_id` cleared, or after `NOTIFICATION_MAX_ATTEMPTS`) and increments
attempts with exponential backoff `NOTIFICATION_RETRY_BASE_SECONDS * 2^min(attempts - 1, 10)`.
Digest delivery is metered by `diffmind_notification_digests_total{status}`.

### `send_email(email_id)` — queue `emails`

Uses the transactional outbox in `email_messages` (kinds `email_verification`
and `password_reset`). The API writes the row; the scheduler publishes it; the
worker:

1. Acquires `diffmind:lock:email:{email_id}`.
2. Re-reads the message; skips if already sent, failed or cancelled.
3. Builds a MIME message from `payload` (`to`, subject/body built for the
   kind; `FRONTEND_URL` forms verification/reset links) and sends via `aiosmtplib`
   using `SMTP_*` settings (`SMTP_TIMEOUT_SECONDS = 15`). `SMTP_SSL` and
   `SMTP_STARTTLS` are mutually exclusive.
4. On success sets `sent_at`.
5. On permanent SMTP failures (e.g. invalid recipient) or when attempts reach
   `EMAIL_MAX_ATTEMPTS`: sets `failed_at` and `last_error`.
6. Otherwise increments `attempts`, stores `last_error[:2000]` and sets
   `next_attempt_at = now + EMAIL_RETRY_BASE_SECONDS * 2^min(attempts - 1, 10)`.
7. Rows are skipped if the user no longer exists or, for verification email,
   if the address was already verified; those rows are marked cancelled.

The API never writes to SMTP and only queues rows while the corresponding
feature flag is enabled; the worker requires `SMTP_HOST` and `SMTP_FROM_EMAIL`
(validated at startup when verification/reset is enabled).

### `embed_change(change_id)` — queue `embeddings`

Requires a configured embedding client (`EMBEDDING_MODEL`, with base URL/key
falling back to `LLM_*`). The task:

1. Locks the change row and checks attempts.
2. Builds embedding text from the change `summary` (if present) and `diff`,
   truncated to `EMBEDDING_MAX_INPUT_CHARS` (default 8000), and computes its
   SHA-256.
3. If an embedding already exists for the same model and content hash, clears
   attempts/error and returns.
4. Calls the embeddings API. On `EmbeddingError` increments
   `embedding_attempts`, stores `embedding_error[:2000]`; after
   `EMBEDDING_MAX_ATTEMPTS` sets `embedding_next_attempt_at = null`, otherwise
   `now + EMBEDDING_RETRY_BASE_SECONDS * 2^(attempts - 1)`.
5. On success upserts `change_embeddings` (`ON CONFLICT (change_id) DO UPDATE`)
   and clears attempts/error/next attempt.

A later summary resets embedding attempts so the embedding is regenerated from
the summary.

## Retry and backoff summary

| Work | Attempt counter | Limit | Backoff base | Cap on exponent |
| --- | --- | --- | --- | --- |
| Page check | `tracked_pages.consecutive_failures` | none (keeps retrying) | `PAGE_RETRY_BASE_SECONDS` | 10; capped at page `interval_seconds` |
| Telegram notification / digest | `notification_attempts` / `attempts` | `NOTIFICATION_MAX_ATTEMPTS` | `NOTIFICATION_RETRY_BASE_SECONDS` | 10 |
| Email | `email_messages.attempts` | `EMAIL_MAX_ATTEMPTS` | `EMAIL_RETRY_BASE_SECONDS` | 10 |
| Embedding | `changes.embedding_attempts` | `EMBEDDING_MAX_ATTEMPTS` | `EMBEDDING_RETRY_BASE_SECONDS` | uncapped (base × 2^(attempts-1)) |

All retries are persisted in PostgreSQL; no retry state lives only in RabbitMQ
or process memory. Taskiq's dead-letter queue holds messages rejected by the
broker, not application-level retries.

## Quiet hours and time zones

Quiet hours are two local times (`quiet_hours_start`, `quiet_hours_end`),
validated by the API to be both set or both null and not equal. The scheduler
and worker evaluate them in the user's IANA time zone (falling back to UTC for
legacy/invalid values). Windows may cross midnight (`22:00`–`08:00`): if local
time is inside the window, delivery is deferred to the local end time converted
to UTC. Deferred instant notifications do not consume an attempt. Digests
created inside the window get `next_attempt_at` at the window end.

## Retention

`run_retention()` is disabled when `RETENTION_ENABLED=false`. It executes three
batched SQL statements, committing each batch of `RETENTION_BATCH_SIZE` (default
1000) rows:

1. Delete `changes` older than `now - RETENTION_DAYS` (default 180) in
   `created_at` order.
2. If `RETENTION_MAX_CHANGES_PER_PAGE > 0`, delete changes beyond the newest
   `RETENTION_MAX_CHANGES_PER_PAGE` (default 500) per page using
   `row_number() OVER (PARTITION BY page_id ORDER BY created_at DESC, id DESC)`.
3. Delete snapshots that are not referenced by any remaining change
   (`old_snapshot_id`/`new_snapshot_id`) and are not the latest snapshot of
   their page (latest by `fetched_at DESC, id DESC`). The latest baseline is
   always preserved.

Change deletion cascades to `change_embeddings`. Metrics:
`diffmind_retention_deleted_total{kind="changes|snapshots"}`.

## Metrics server

When `METRICS_ENABLED=true`, worker and scheduler start a stdlib HTTP server on
`WORKER_METRICS_PORT` (9100) and `SCHEDULER_METRICS_PORT` (9101). It answers
`GET /metrics` with Prometheus text format; all other paths return 404. When
`METRICS_TOKEN` is set, the request must include
`Authorization: Bearer <METRICS_TOKEN>`, otherwise 401. The ports are only
exposed on the internal Compose network; Prometheus scrapes them with the token
file created at startup (see [Operations](operations.md#metrics)).

Metric series are defined in `diffmind_worker/metrics.py`; names are listed in
[Operations](operations.md#metric-catalog).
