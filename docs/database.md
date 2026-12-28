# Database

DiffMind stores all durable state in PostgreSQL 18 with the `pgvector`
extension. The schema is defined once as SQLAlchemy 2 models in
`packages/diffmind_core/src/diffmind_core/db/models.py` and shared by the API,
worker and scheduler. Alembic migrations live in `migrations/versions/` and are
applied by the API container (or manually with `uv run alembic upgrade head`).

See also: [Architecture](architecture.md), [Worker and scheduler](worker.md),
[Development](development.md#migrations) and [Operations](operations.md#backups-and-restores).

## Tables at a glance

| Table | Owner | Purpose |
| --- | --- | --- |
| `users` | API, worker | Accounts, preferences, Telegram link, email/password-reset tokens, encrypted TOTP state |
| `refresh_sessions` | API | Rotating refresh-token sessions grouped into families |
| `recovery_codes` | API | Hashed one-time 2FA recovery codes |
| `folders` | API | Flat per-user page folders (max 50 per user) |
| `tags` | API | Per-user color-coded tags (max 20 per user) |
| `page_tags` | API | Many-to-many page ↔ tag assignments (max 10 tags per page) |
| `tracked_pages` | API, worker, scheduler | Tracked URLs, selectors, ignore patterns, schedule and status |
| `snapshots` | Worker | Normalized page text and SHA-256 hash from each successful check |
| `changes` | Worker, API | One diff per detected content change with notification/embedding outbox fields |
| `change_embeddings` | Worker, API | pgvector(1536) embeddings of changes for semantic Q&A with an HNSW cosine index |
| `notification_digests` | Scheduler, worker | Daily/weekly digest outboxes |
| `email_messages` | API, scheduler, worker | Transactional email outbox for verification, password reset and account emails |
| `trusted_devices` | API | Hashed "remember this device" 2FA bypass tokens with expiry |
| `audit_events` | API | User security audit trail (no secrets) |
| `webauthn_credentials` | API | WebAuthn passkeys: credential id, public key PEM, algorithm, sign counter |

`users`, `folders`, `tags` and `tracked_pages` include `created_at`/`updated_at`
from `TimestampMixin` (`updated_at` is set by SQLAlchemy `onupdate`).

## Entity relationships

```
users 1──* folders
users 1──* tags
users 1──* tracked_pages       (folder_id nullable, ON DELETE SET NULL)
users 1──* refresh_sessions    (ON DELETE CASCADE)
users 1──* recovery_codes      (ON DELETE CASCADE)
users 1──* notification_digests(ON DELETE CASCADE)
users 1──* email_messages      (ON DELETE CASCADE)

tracked_pages *──* tags        through page_tags (both sides ON DELETE CASCADE)
tracked_pages 1──* snapshots   (ON DELETE CASCADE)
tracked_pages 1──* changes     (ON DELETE CASCADE)
snapshots     1──* changes     old_snapshot_id / new_snapshot_id (ON DELETE CASCADE)
changes       1──0..1 change_embeddings (ON DELETE CASCADE)
```

Deleting a user cascades to every owned row. Deleting a page cascades to its
snapshots, changes, page tags and embeddings. Deleting a folder leaves pages in
place with `folder_id = NULL`; deleting a tag removes only assignments.

## Table details

### `users`

Columns beyond timestamps: `email` (unique case-insensitively), `timezone`
(IANA name, nullable), `notification_mode` (`instant`, `daily_digest`,
`weekly_digest`, default `instant`), `digest_hour` (0–23, default 9),
`digest_weekday` (0 = Monday … 6 = Sunday, default 0), paired
`quiet_hours_start`/`quiet_hours_end`, `tg_id` (unique Telegram user ID),
`password_hash`, `tg_link_code` (unique) and `tg_link_expires_at`,
`email_verified_at`, `email_verification_token_hash`/`expires_at`/`sent_at`,
`password_reset_token_hash`/`expires_at`/`sent_at`, `totp_secret_encrypted`,
`totp_enabled_at`, `totp_last_used_step`, `email_notifications_enabled`,
`webhook_url` and `webhook_secret`. `tracked_pages` also stores render options
(`wait_for_selector`, `wait_after_load_ms`, `scroll_page`) and the optional
conditional alert (`alert_condition` JSONB).

Constraints and indexes:

- `uq_users_email_lower` — unique expression index on `lower(email)`.
- `ck_users_notification_mode`, `ck_users_digest_hour`, `ck_users_digest_weekday`.
- `ck_users_quiet_hours_pair` — both quiet-hour columns are set or both are null.
- `ck_users_quiet_hours_distinct` — start and end cannot be equal.
- Indexes on `email_verification_token_hash` and `password_reset_token_hash`.
- SQLAlchemy properties `email_verified` and `totp_enabled` derive booleans from
  `*_at` columns for API output.

### `refresh_sessions`

`id` UUID primary key, `user_id` FK, `token_hash` (unique SHA-256 hex),
`family_id` UUID (indexed), `expires_at`, `created_at`, `last_used_at`,
`revoked_at`, `user_agent` (512 chars) and `ip_address` (64 chars). Index
`ix_refresh_sessions_user_revoked` supports listing active sessions and bulk
revocation. `family_id` links every rotation of one login; presenting a revoked
token outside the replay grace window revokes the whole family (see migration
`f4c6e8a0b2d4`).

### `recovery_codes`

`id`, `user_id`, `code_hash` (SHA-256), `used_at`, `created_at`; index
`ix_recovery_codes_user_used`. Only hashes are stored and each code is consumed
once.

### `folders`, `tags`, `page_tags`

- `folders`: `user_id`, `name` (64 chars), unique per user ignoring case via
  `uq_folders_user_name_lower`.
- `tags`: `user_id`, `name` (32 chars), `color` (default `blue`), unique per user
  ignoring case via `uq_tags_user_name_lower`.
- `page_tags`: composite primary key (`page_id`, `tag_id`), index on `tag_id`.

Application-level limits (enforced by API validation, not database triggers) are
50 folders per user, 20 tags per user, 10 tags per page and 200 pages per bulk
request.

### `tracked_pages`

`user_id`, `url` (2048 chars), scraped `title` (512), optional `display_name`
(200), optional `folder_id`, optional CSS `selector` (512), `ignore_patterns`
JSONB array (default `[]`), `interval_seconds` (default 3600), `is_active`
(default true), `notify_enabled` (default true), `next_check_at`,
`last_checked_at`, `last_status` (`ok`/`error` or null), `last_error` (text),
`consecutive_failures` (default 0) and `baseline_reset_pending` (default false).

Indexes: `ix_tracked_pages_due` on (`is_active`, `next_check_at`) drives the
scheduler claim query; `ix_tracked_pages_user_folder` on (`user_id`, `folder_id`)
drives dashboard listing/filtering; `user_id` and `folder_id` are indexed by
their FK definitions where applicable.

### `snapshots`

`page_id`, `content` (normalized text, limited by the scraper to 500,000
characters), `content_hash` (SHA-256 hex), `fetched_at`. Indexes on `page_id` and
`ix_snapshots_page_fetched` (`page_id`, `fetched_at`). The newest snapshot for a
page is the comparison baseline for the next check.

### `changes`

`page_id`, `old_snapshot_id`, `new_snapshot_id`, `diff`, optional `summary`,
`notified_at`, `notification_attempts`, `notification_error`,
`notification_next_attempt_at`, `embedding_attempts`, `embedding_error`,
`embedding_next_attempt_at`, `created_at`.

Constraints and indexes:

- `uq_changes_page_new_snapshot` — unique (`page_id`, `new_snapshot_id`), which
  makes change creation idempotent when the same snapshot is processed twice.
- `ix_changes_page_created` (`page_id`, `created_at`) — history pagination.
- `ix_changes_pending_notifications` (`notified_at`, `notification_next_attempt_at`).
- `ix_changes_pending_embeddings` (`embedding_attempts`, `embedding_next_attempt_at`).

See [Worker and scheduler](worker.md) for retry and outbox semantics.

### `change_embeddings`

`change_id` primary key and FK (`ON DELETE CASCADE`), `embedding` (`vector`,
dimension is defined by the first configured embedding model), `model` (128
chars), `content_hash` (64 chars), `created_at`. Migration `f3b5c7d9e1a3` runs
`CREATE EXTENSION IF NOT EXISTS vector`. Semantic search uses a brute-force
cosine distance scan over the page's changes; there is no ANN index by design.

### `notification_digests`

`user_id`, `kind` (`daily` or `weekly`), `period_date`, `scheduled_for`,
`change_ids` JSONB array, `status` (`pending`, `sent`, `empty`, `failed`),
`attempts`, `next_attempt_at`, `last_error`, `sent_at`, `created_at`.

- `uq_notification_digests_user_period` — unique (`user_id`, `period_date`)
  prevents duplicate digests for the same period.
- `ix_notification_digests_pending` (`status`, `next_attempt_at`).
- Check constraints on `kind` and `status`.

### `email_messages`

`user_id`, `kind` (`email_verification`, `password_reset`), `recipient`,
`payload` JSONB, `attempts`, `next_attempt_at`, `sent_at`, `failed_at`,
`cancelled_at`, `last_error`, `created_at`.

- Partial unique index `uq_email_messages_pending_user_kind` on (`user_id`,
  `kind`) `WHERE sent_at IS NULL AND failed_at IS NULL AND cancelled_at IS NULL`
  — at most one queued message per user and kind; the API updates that row when
  a token is rotated.
- `ix_email_messages_pending` covering the pending columns and
  `next_attempt_at`.

## Migration chain

`alembic.ini` points at `migrations/`; `migrations/env.py` imports
`diffmind_core.db.models` for metadata and reads `DATABASE_URL` from the
environment (overriding `sqlalchemy.url`). File names use UTC dates and the
revision ID. Current chain, oldest to newest:

| Revision | Migration | Summary |
| --- | --- | --- |
| `98101c341485` | initial | `users` table |
| `7f3a1c2b9d10` | pages_history | `tracked_pages`, `snapshots`, `changes` |
| `b2d4e6f8a1c3` | sprint_hardening | Lock/retry/outbox columns, unique change per new snapshot |
| `c3e5f7a9b2d4` | email_verification | Verification columns and `email_messages` outbox |
| `d4f6a8b0c2e5` | sessions_password_reset | `refresh_sessions`, password-reset token columns |
| `e5a7b9c1d3f6` | user_timezone | `users.timezone` |
| `f6b8c0d2e4a7` | retention_baseline | `baseline_reset_pending` and retention indexes |
| `a7c9e1d3f5b2` | page_tags | `tags`, `page_tags` |
| `b8d0e2f4a6c1` | notification_preferences | Notification mode/digest/quiet-hours columns |
| `c9e1f3a5b7d2` | notification_digests | `notification_digests` table |
| `d1f5a7c9e3b4` | page_notify_enabled | `tracked_pages.notify_enabled` |
| `e2a4b6c8d0f2` | two_factor_auth | TOTP columns and `recovery_codes` |
| `f3b5c7d9e1a3` | change_embeddings | `vector` extension and `change_embeddings` |
| `a1c3e5f7b9d2` | page_organization | `folders`, `display_name`, `folder_id` |
| `f4c6e8a0b2d4` | refresh_session_families | Backfills `family_id` and indexes it |

Every migration implements `downgrade()`. The CI backend job runs
`alembic upgrade head`, `downgrade -1`, `upgrade head` against PostgreSQL with
pgvector to prove the chain is reversible. When changing `models.py`, add a new
migration with `uv run alembic revision -m "<summary>"` (the file template
produces `YYYYMMDD_<rev>_<slug>.py`) and verify the round trip; never edit an
applied migration in place.

Note: the latest migration `f4c6e8a0b2d4` drops its index and column on
downgrade, so downgrading it discards `family_id` backfill data by design.

## Data lifecycle and retention

1. **Registration** creates a `users` row. With email verification enabled, the
   API also inserts a pending `email_messages` row in the same transaction.
2. **Page check**: the worker inserts a `snapshots` row. The first snapshot is
   the baseline and creates no `changes` row. Later snapshots create a `changes`
   row only if the normalized text hash differs from the latest snapshot, and the
   unique (`page_id`, `new_snapshot_id`) constraint prevents duplicates.
3. **Change side effects**: notification and embedding state are columns on
   `changes`; the scheduler/worker retry them until delivered, permanently
   failed, or the attempt limit is reached. Successful summaries update
   `changes.summary`.
4. **Retention** runs in the scheduler (default every hour). It deletes changes
   older than `RETENTION_DAYS` or beyond the newest
   `RETENTION_MAX_CHANGES_PER_PAGE` per page, in batches of
   `RETENTION_BATCH_SIZE`, then deletes snapshots no longer referenced by any
   change, always preserving the latest snapshot of every page as the baseline.
   Cascades remove associated embeddings.
5. **Account deletion** removes the user; all owned data is removed by foreign
   key cascades, including queued emails, digests, sessions and pages.

Backups are taken with `pg_dump -Fc` by `deploy/backup.sh`; see
[Deployment](deployment.md#backup-and-restore) for the restore procedure.
