# Operations

This page covers health checks, logging, metrics, alerts, routine procedures
and troubleshooting. Deployment topology and backups are in
[Deployment](deployment.md); configuration variables are in
[Configuration](configuration.md).

## Health and readiness

| Endpoint | Service | Behaviour |
| --- | --- | --- |
| `GET /health` | API | Always `200 {"ok": true}`. Liveness only; Compose healthcheck uses `/ready` instead |
| `GET /ready` | API | `200` when PostgreSQL (`SELECT 1`) and Redis (`PING`) both succeed; otherwise `503`. RabbitMQ (2 s connect) and scraper `/health` (2 s) are checked for diagnostics only and do **not** fail readiness. Body: `{"ok": bool, "checks": {"postgres": "ok|error", "redis": "ok|error", "rabbitmq": "ok|error", "scraper": "ok|error"}}` |
| `GET /health` | Scraper | `200 {"ok": true}` on internal port 8001; used by API readiness diagnostic |
| `GET /metrics` | API/worker/scheduler | See [Metrics](#metrics). API returns 404 if `METRICS_ENABLED=false`; 401 when a token is configured and the bearer header does not match |
| Compose healthcheck | API | `python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/ready')"` every 10 s, 5 s timeout, 12 retries, 20 s start period |
| Compose healthcheck | PostgreSQL | `pg_isready -U diffmind -d diffmind` every 5 s |
| Compose healthcheck | Redis | `redis-cli ping` (prod uses `-a "$REDIS_PASSWORD" --no-auth-warning`) every 5 s |
| Compose healthcheck | RabbitMQ | `rabbitmq-diagnostics -q ping` every 10 s, 20 s start period |

In production the edge nginx serves the API under `/api/v1/`, so from outside
the host readiness is `https://<host>/api/v1/ready` and liveness is
`https://<host>/api/v1/health`. Compose service dependencies use `depends_on`
conditions: API waits for healthy postgres/redis/rabbitmq and started scraper;
worker waits for healthy API (migrations complete), postgres, redis, rabbitmq
and started scraper; scheduler waits for healthy API, postgres, rabbitmq; bot
and frontend/nginx wait on API health.

The scheduler deps do not include Redis (it imports task functions but the
broker itself connects to RabbitMQ); worker depends on Redis for locks. If the
API is unhealthy, worker/scheduler/bot do not start.

## Logging

`diffmind_core.logging.configure_logging(service, log_level, log_format)` is
called by API, worker, scheduler; the bot uses a simple `INFO` text format.
`LOG_LEVEL` defaults to `INFO`; `LOG_FORMAT` is `json` in Compose or `text`
locally.

- **Text format**: `%(asctime)s %(levelname)s %(name)s [%(request_id)s]: %(message)s`.
- **JSON format**: fields `timestamp` (UTC ISO), `level`, `service`
  (`api`/`worker`/`scheduler`), `logger`, `message`, plus `request_id` and
  `user_id` when available from context variables, and `exception` stack trace
  when an exception was logged.
- API request logs: `METHOD /path -> status in N.Nms` per request, with request
  context; API unhandled exceptions log `Unhandled error while processing
  METHOD /path` with stack trace and return `500 {"detail": "Internal server
  error"}`.
- `X-Request-ID`: API accepts an incoming ID containing only alphanumerics,
  `-`, `_`, `.` (up to 128 chars), otherwise generates a UUID hex; it is
  returned in the response header and included in logs. Error responses also
  carry it.
- Worker/scheduler log page-check outcomes (`Checked page N: changed=...`),
  failures with retry delay (`Page N check failed (attempt N), retry in Ns`),
  stale results skipped, notification/digest/email failures, scheduler queued
  counts and retention deletions.
- The bot logs at `INFO`; API failures when calling internal endpoints log a
  warning with status/body preview (truncated to 300 chars).

Logs go to stdout in containers; use the Docker logging driver or an external
collector. Never log secrets, tokens or raw emails/passwords; existing code
truncates errors before storing/sending to logs where they could be long.

**Note on retention logs**: bot logs `scheduler` etc. with container names;
`docker compose logs -f api worker scheduler bot scraper` is the simplest way
to follow them.

## Outbox and DLQ recovery

The internal admin API (`/internal/admin/*`, `X-Internal-Token`) summarizes
pending/failed outbox rows (`GET /outbox`) and requeues a failed change
notification, digest or email (`POST /changes/{id}/retry`,
`POST /digests/{id}/retry`, `POST /emails/{id}/retry`). Requeued rows are
picked up by the scheduler on its next loop; emails whose payload was cleared
cannot be retried and must be requested again. The taskiq dead-letter queue
(`taskiq.dead_letter`) can be inspected/replayed with RabbitMQ tooling; fixing
the underlying failure (e.g. SMTP) before replaying is recommended.

## Tracing

Set `OTEL_TRACES_ENABLED=true` and `OTEL_EXPORTER_OTLP_ENDPOINT` (for example
`http://otel-collector:4318/v1/traces`) to export OpenTelemetry traces from API
and worker. Tracing is inactive when the endpoint is empty; existing request
IDs and Prometheus metrics remain available without a collector.

## Metrics

Prometheus metrics are exposed by:

- **API** on its HTTP port at `/metrics` (behind `/api/v1/metrics` through
  nginx if routed; see nginx config — only `/api/v1/` is proxied). `404` when
  `METRICS_ENABLED=false`; requires `Authorization: Bearer <METRICS_TOKEN>` when
  `METRICS_TOKEN` is set (401 otherwise). `/metrics` requests are excluded from
  HTTP request counters/log stats.
- **Worker** on `WORKER_METRICS_PORT` (default 9100) and **scheduler** on
  `SCHEDULER_METRICS_PORT` (default 9101), started only when
  `METRICS_ENABLED=true`. Both return 404 for any path other than `/metrics`
  and enforce the same bearer token when `METRICS_TOKEN` is set. In Compose
  these ports are internal only (`expose`, no host mapping; production does not
  publish them). `METRICS_ENABLED=true` requires `METRICS_TOKEN` (settings
  validation).

### Metric catalog

API (`services/diffmind_api/src/diffmind_api/metrics.py`), custom registry:

| Metric | Type | Labels | Meaning |
| --- | --- | --- | --- |
| `diffmind_http_requests_total` | Counter | `method`, `route`, `status` | API requests by FastAPI route template and status; unmatched routes use `unmatched` |
| `diffmind_http_request_duration_seconds` | Histogram | `method`, `route` | Request duration |
| `diffmind_llm_requests_total` | Counter | `operation`, `status` | LLM/embedding calls from API: `operation` is `summary`, `ask` or `embedding`; `status` is `ok`/`error` |
| `diffmind_llm_request_duration_seconds` | Histogram | `operation` | LLM call duration |

Worker/scheduler (`services/diffmind_worker/src/diffmind_worker/metrics.py`):

| Metric | Type | Labels | Meaning |
| --- | --- | --- | --- |
| `diffmind_page_checks_total` | Counter | `status` (`ok`, `error`) | Page check outcomes |
| `diffmind_page_check_duration_seconds` | Histogram | — | Duration of `check_page` work |
| `diffmind_changes_created_total` | Counter | — | New changes recorded |
| `diffmind_llm_requests_total` | Counter | `operation`, `status` | Worker LLM requests (summary) |
| `diffmind_llm_request_duration_seconds` | Histogram | `operation` | Worker LLM duration |
| `diffmind_notifications_total` | Counter | `status` (`sent`, `failed`, `retry`, `deferred`) | Instant notification outcomes |
| `diffmind_notification_digests_total` | Counter | `status` (`sent`, `empty`, `failed`, `retry`) | Digest outcomes |
| `diffmind_emails_total` | Counter | `kind`, `status` | Email outcomes (`email_verification`/`password_reset`; `sent`, `failed`, `retry`) |
| `diffmind_embeddings_total` | Counter | `status` (`ok`, `error`) | Embedding outcomes |
| `diffmind_embedding_duration_seconds` | Histogram | — | Embedding call duration |
| `diffmind_scheduler_dispatched_total` | Counter | `queue` (`checks`, `notifications`, `digests`, `emails`, `embeddings`) | Tasks published by scheduler |
| `diffmind_due_pages` | Gauge | — | Active pages with `next_check_at <= now` |
| `diffmind_pending_notifications` | Gauge | — | Changes with `notified_at IS NULL` and attempts below max |
| `diffmind_pending_digests` | Gauge | — | Digests in `pending` status |
| `diffmind_pending_emails` | Gauge | — | Emails not sent/failed/cancelled |
| `diffmind_pending_embeddings` | Gauge | — | Changes needing embeddings (0 when embeddings not configured) |
| `diffmind_retention_deleted_total` | Counter | `kind` (`changes`, `snapshots`) | Rows deleted by retention |

Prometheus default process/Python metrics are not added because the API and
worker use dedicated `CollectorRegistry` instances (`diffmind_*` only).

### Prometheus and Grafana (Compose `observability` profile)

`deploy/observability/prometheus.yml` scrapes three jobs every 15 s with the
metrics token from `/tmp/metrics_token`, written by the Prometheus container
entrypoint from `METRICS_TOKEN`:

| Job | Target | Path |
| --- | --- | --- |
| `api` | `api:8000` | `/metrics` |
| `worker` | `worker:9100` | `/metrics` |
| `scheduler` | `scheduler:9101` | `/metrics` |

Alerting rules are loaded from `/etc/prometheus/alerts.yml`
(`deploy/observability/alerts.yml`). Grafana is provisioned from
`deploy/observability/grafana/provisioning` with a default Prometheus
datasource (`http://prometheus:9090`, uid `prometheus`) and dashboard
`deploy/observability/grafana/dashboards/diffmind.json` (title **DiffMind
overview**, uid `diffmind-overview`, folder `DiffMind`). Panels: API request
rate by route/status, API 5xx rate, API p95 latency by route, page checks by
status, scheduler backlog (`diffmind_due_pages`), pending notifications, pending
emails, notification outcomes, email outcomes by kind, LLM p95 latency by
operation and LLM request rate.

Start with:

```bash
docker compose --env-file .env -f deploy/docker-compose.dev.yml --profile observability up -d
# Prometheus http://localhost:9090, Grafana http://localhost:3000 (admin/admin)
```

The observability profile is intended for local/staging monitoring. The
production stack does not include Prometheus/Grafana; point an external
Prometheus at the internal metrics endpoints (or a sidecar/network on the
Compose network) with the same bearer token, and ship logs/backups off-host.

### Alert rules

From `deploy/observability/alerts.yml` (evaluated by Prometheus; alerting
notification channels are not configured in-repo):

| Alert | Expression summary | For | Severity |
| --- | --- | --- | --- |
| `DiffMindApiHighErrorRate` | 5xx responses / total over 5m > 0.05 | 10m | warning |
| `DiffMindTargetDown` | `up{job=~"api\|worker\|scheduler"} == 0` | 5m | critical |
| `DiffMindPendingNotifications` | `diffmind_pending_notifications > 50` | 15m | warning |
| `DiffMindPendingDigests` | `diffmind_pending_digests > 50` | 30m | warning |
| `DiffMindDuePagesBacklog` | `diffmind_due_pages > 50` and unchanged for 15m | 15m | warning |
| `DiffMindSchedulerStalled` | scheduler dispatched rate (15m) == 0 while `max(diffmind_due_pages) > 0` | 15m | critical |
| `DiffMindPendingEmails` | `diffmind_pending_emails > 50` | 30m | warning |
| `DiffMindLlmErrorRate` | LLM error rate over 15m > 0.5 | 15m | warning |
| `DiffMindNotificationFailures` | increase of failed notifications in 1h > 10 | 5m | warning |
| `DiffMindDigestFailures` | increase of failed digests in 1h > 5 | 5m | warning |
| `DiffMindPageCheckFailures` | page-check error rate over 15m > 0.5 | 15m | warning |

## Routine procedures

### Check service state

```bash
docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml ps
curl -fsS https://<host>/api/v1/ready
docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml logs --tail=200 api worker scheduler bot scraper
```

In development use `curl -fsS http://localhost:8000/ready` and
`docker compose --env-file .env -f deploy/docker-compose.dev.yml logs ...`.

### Read metrics manually

```bash
# API (dev publishes :8000)
curl -H "Authorization: Bearer $METRICS_TOKEN" http://localhost:8000/metrics | grep '^diffmind_'

# Worker/scheduler are internal; run curl inside the Compose network
docker compose --env-file .env -f deploy/docker-compose.dev.yml exec api \
  python -c "import urllib.request; r=urllib.request.Request('http://worker:9100/metrics', headers={'Authorization':'Bearer '+__import__('os').environ['METRICS_TOKEN']}); print(urllib.request.urlopen(r).read().decode())" | grep '^diffmind_'
```

Never print the token itself in shared logs; prefer Prometheus/Grafana when
configured.

### Inspect queues and outboxes

RabbitMQ management UI is available only in development
(http://localhost:15672, `diffmind`/`diffmind`). Queues: `checks`,
`notifications`, `emails`, `embeddings` and `taskiq.dead_letter`. In production
use `docker compose ... exec rabbitmq rabbitmqctl list_queues name messages consumers`.

Durable backlogs are visible as gauges and directly in PostgreSQL:

```sql
-- due pages
SELECT count(*) FROM tracked_pages WHERE is_active AND next_check_at <= now();
-- pending/failed notifications (notified_at set also means terminal failure)
SELECT count(*) FILTER (WHERE notified_at IS NULL),
       count(*) FILTER (WHERE notified_at IS NOT NULL AND notification_error IS NOT NULL)
FROM changes;
-- pending digests by status
SELECT status, count(*) FROM notification_digests GROUP BY status;
-- pending emails by kind
SELECT kind, count(*) FROM email_messages
WHERE sent_at IS NULL AND failed_at IS NULL AND cancelled_at IS NULL GROUP BY kind;
-- recent page errors
SELECT id, last_status, consecutive_failures, left(last_error, 120), next_check_at
FROM tracked_pages WHERE last_status = 'error' ORDER BY last_check_at DESC LIMIT 20;
```

Terminal notification failures are rows with `notified_at` set and
`notification_error` non-null; exhausted retries do not stay in the pending
queue. There is no admin UI to replay dead-lettered tasks or reset outbox rows;
to retry a failed notification manually, clear `notified_at` and
`notification_next_attempt_at`/`notification_attempts` as appropriate for the
affected change, and the scheduler will re-dispatch it. Telegram-forbidden
failures also clear `users.tg_id`, so the user must relink before delivery can
succeed.

### Pause/resume/mute work

- Pause a page: dashboard **Pause**, detail **Pause**, or
  `PATCH /pages/{id} {"is_active": false}`; active pages are not dispatched.
- Mute a page: **Mute** in UI, `PATCH /pages/{id} {"notify_enabled": false}`,
  or bot `/mute <page_id>`. Muting suppresses pending changes and excludes the
  page from digests; unmuting applies only to future changes.
- Manual check: **Check now**, `POST /pages/{id}/check` (202, 409 when paused),
  or let the scheduler pick it up on the next interval.

### Retention and cleanup

Retention runs from the scheduler; adjust `RETENTION_ENABLED`, `RETENTION_DAYS`,
`RETENTION_MAX_CHANGES_PER_PAGE`, `RETENTION_INTERVAL_SECONDS`,
`RETENTION_BATCH_SIZE` and restart scheduler (and API for validation? API does
not use retention settings). To prune manually, wait for the scheduler interval
or run `python -m diffmind_worker.scheduler` with a short interval in a
maintenance context; the latest snapshot per page is always preserved. Account
deletion follows the user's password-protected `DELETE /users/me` and cascades
all data immediately, with no grace period.

### Backups and restores

See [Deployment — backup and restore](deployment.md#backup-and-restore).
Schedule `deploy/backup.sh` (custom-format `pg_dump`, mode 0600, age rotation
default 14 days) and test restores periodically. Include `.env.prod` and TLS
certificates in off-host secret backups; rotating `TOTP_ENCRYPTION_KEY` breaks
existing 2FA enrollment and webhook signing secret decryption (users must re-save
webhook URLs).

### Upgrades

See [Deployment — upgrades and rollbacks](deployment.md#upgrades-and-rollbacks).
The API runs `alembic upgrade head` on start; worker/scheduler/bot wait for API
health. Back up before upgrading and roll back to the previous `IMAGE_TAG`
together with a matching schema downgrade if needed.

## Troubleshooting

| Symptom | Likely cause | Checks and remedy |
| --- | --- | --- |
| API container restarts at startup; logs mention `JWT_SECRET`, `INTERNAL_TOKEN`, `TOTP_ENCRYPTION_KEY`, `COOKIE_SECURE`, `RATE_LIMIT_FAIL_CLOSED` | `ENVIRONMENT=production` validation failed | Fill unique secrets in `.env.prod` (JWT ≥ 32 chars, internal token ≥ 24, valid Fernet key), set `COOKIE_SECURE=true`, keep `RATE_LIMIT_FAIL_CLOSED=true` |
| API starts locally but fails settings validation for `METRICS_ENABLED` or SMTP | `METRICS_ENABLED=true` without `METRICS_TOKEN`, email feature enabled without `SMTP_HOST`/`SMTP_FROM_EMAIL`, or both `SMTP_STARTTLS` and `SMTP_SSL` true | Set the missing variables or disable the feature |
| `/ready` returns 503 with `postgres: error` or `redis: error` | Database/Redis down, wrong URL/password, migrations not finished | Check `docker compose ps`, logs, credentials in `.env*`, `alembic upgrade head`; Redis in production requires the password in `REDIS_URL` |
| `/ready` 200 but `rabbitmq`/`scraper` show `error` | Optional dependencies unavailable; readiness still 200 | Check RabbitMQ/scraper containers and URLs (`RABBITMQ_URL`, `SCRAPER_URL`); worker/scheduler cannot process checks without them |
| Checks stuck / `DiffMindSchedulerStalled` | Scheduler not running, API not healthy (dependency), RabbitMQ publish failing, or no due pages | Inspect scheduler logs (`Scheduler iteration failed`, `Queued ...`), RabbitMQ health/credentials, `diffmind_due_pages`, `next_check_at` values |
| Pages remain `pending` / error with `browser_launch_failed` | Chromium missing or `CHROME_PATH` wrong | Check scraper logs and `CHROME_PATH=/usr/bin/chromium` in Compose; run scraper binary with Chromium installed locally |
| Scraper returns `blocked_url` / `blocked_request` / `blocked_redirect` | URL resolves to a private/loopback/link-local/documentation/CGNAT address | Expected SSRF protection. Use a public URL; for local smoke tests only, set `SCRAPER_ALLOW_PRIVATE_NETWORKS=true` and never in production |
| Scraper `422 blocked_url` for a public hostname | DNS resolves to a blocked IP (e.g. internal DNS split-horizon) | Verify from the scraper container (`getent hosts`); use a hostname with public A/AAAA records |
| Page errors `selector_not_found`, `extraction_failed`, `empty_content_after_ignore`, `invalid_ignore_pattern` | Bad selector/pattern, content hidden behind JS/login, or filters remove everything | Fix selector/patterns in UI; wait longer may not help if page requires auth/anti-bot; check scraper error message stored in `last_error` |
| `last_status=error` with `Scraper returned HTTP 502/504` | Browser/navigation failure or 60 s page timeout | Check target site availability, scraper memory/CPU, Chromium logs; the worker retries with exponential backoff capped at the page interval |
| Telegram notifications not arriving | No token, user not linked (`tg_id` null), page muted, digest mode, quiet hours, or delivery failed | Check `.env*` token in API+worker+bot, `/pages` in bot, `users.tg_id`, page `notify_enabled`, `changes.notification_error`, worker logs. Forbidden chat clears `tg_id`; relink |
| Notification tests fail or `401` from Telegram | Invalid/revoked bot token | Update `TELEGRAM_BOT_TOKEN` in API/worker/bot and restart |
| Digest not sent | Digest hour/day not reached in user's time zone, no changes, or quiet hours defer it | Check user `timezone`, `notification_mode`, `digest_hour`, `digest_weekday`, `quiet_hours_*`, `notification_digests.status/last_error` |
| Emails not delivered | Feature disabled, SMTP misconfigured, or pending row failing | Check `EMAIL_VERIFICATION_ENABLED`/`PASSWORD_RESET_ENABLED`, `SMTP_*`, worker logs and `email_messages` (`attempts`, `last_error`, `failed_at`, `cancelled_at`). Mailpit only in dev profile |
| AI controls missing | `features.ai_enabled=false` (no `LLM_BASE_URL`/`LLM_MODEL`) or Telegram not both configured | Set LLM settings on API (and worker for automatic summaries); `/features` drives the UI. Changes with stored summaries remain visible |
| Ask AI returns 503 | LLM not configured on API | Configure `LLM_BASE_URL`/`LLM_API_KEY`/`LLM_MODEL`; `503` is expected when the model settings are incomplete |
| Semantic retrieval not used | `EMBEDDING_MODEL` empty or embeddings failing | Configure embeddings, check `diffmind_embeddings_total{status="error"}`, `changes.embedding_error`, `embedding_attempts`; Q&A falls back to latest changes |
| `429` responses with `Retry-After` | Rate limit exceeded | Limits are `RATE_LIMIT_*` env vars, keyed by IP/email/user. Behind a proxy keep `TRUST_PROXY_HEADERS=true` in Compose and ensure nginx sets `X-Real-IP`/`X-Forwarded-For`; do not trust headers when the API is directly exposed |
| Login/register fails with "Too many requests" from one IP in tests | E2E/test traffic shares an IP | CI/E2E raise rate limits; do not disable limits in production. `RATE_LIMIT_FAIL_CLOSED=true` rejects when Redis is down |
| 2FA login fails with challenge errors | Challenge expired (`TWO_FACTOR_CHALLENGE_TTL_SECONDS`, default 300 s), code reused, or wrong `TOTP_ENCRYPTION_KEY`/clock | Ensure API time is synced (NTP), retry with a fresh code or recovery code; never rotate `TOTP_ENCRYPTION_KEY` after enrollment |
| Password reset/verification link invalid | Token expired, already used, cooldown/resend suppressed, or `FRONTEND_URL` wrong in emails | Use the latest email link; check `EMAIL_VERIFICATION_TOKEN_TTL_MINUTES`/`PASSWORD_RESET_TTL_MINUTES`, cooldown settings, and `FRONTEND_URL` for the public origin |
| `SQLAlchemy`/Alembic errors after deploy | Migrations failed or schema out of date | Check API startup logs (`alembic upgrade head`); run `alembic current`/`alembic heads`; back up before repairs; never edit applied migrations |
| Redis outage | API rate limits fail closed by default; worker locks fail open | Restore Redis. With `RATE_LIMIT_FAIL_CLOSED=true` (default and required in production) rate-limited API requests return `503 {"detail": "Rate limiting is temporarily unavailable"}`; setting it false is only for local debugging and is rejected in production |

For issues not covered here, inspect structured logs with the request ID from the
API response header `X-Request-ID` and the relevant PostgreSQL rows identified
above.
