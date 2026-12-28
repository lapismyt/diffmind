# DiffMind

DiffMind is a web page change tracker with Telegram notifications, change history,
optional AI summaries and an AI assistant that answers questions about the recorded
changes of a page.

The project is organized as a small microservice system:

- **Rust scraper** (`services/scraper`) — a stateless HTTP service that renders pages in
  headless Chromium, extracts normalized text (with an optional CSS selector), hashes it
  and computes a unified diff against the previous snapshot.
- **Python API** (`services/diffmind_api`) — FastAPI application with short-lived JWT
  access tokens, rotating refresh sessions, password reset, rate limits/quotas, page
  management, change history, AI endpoints and internal endpoints for the Telegram bot.
- **Python worker** (`services/diffmind_worker`) — taskiq consumer connected to RabbitMQ.
  Runs page checks, stores snapshots/changes, generates AI summaries, sends Telegram
  notifications and delivers transactional emails.
- **Python scheduler** (`services/diffmind_worker`) — separate process that claims due
  pages in PostgreSQL (`FOR UPDATE SKIP LOCKED`) and publishes check tasks to RabbitMQ.
- **Telegram bot** (`services/diffmind_tg_bot`) — aiogram bot that links a Telegram
  account via a deep link and provides `/pages`, `/settings`, `/mute`, `/unmute`,
  `/last` and `/ask` commands.
- **React frontend** (`frontend`) — Vite + TypeScript + TanStack Query application.
- **Infrastructure** (`deploy`) — Docker Compose with PostgreSQL, Redis, RabbitMQ,
  nginx, Adminer and an optional Prometheus/Grafana observability profile.

## Documentation

Detailed reference documentation lives in [`docs/`](docs/README.md):

- [Architecture](docs/architecture.md) — components, data flows and concurrency model
- [API reference](docs/api.md) — endpoints, auth, schemas, pagination and status codes
- [Configuration](docs/configuration.md) — every environment variable and production validation
- [Database](docs/database.md) — schema, constraints, Alembic migrations and retention
- [Worker and scheduler](docs/worker.md) — queues, retries, digests, emails, embeddings and locks
- [Scraper](docs/scraper.md) — `/check` contract, extraction, diff limits and SSRF policy
- [Telegram bot](docs/telegram-bot.md) — linking, commands and configuration
- [Frontend](docs/frontend.md) — screens, routes, API client and Playwright E2E tests
- [Deployment](docs/deployment.md) — Compose stacks, ports, nginx/TLS, backups and upgrades
- [Development](docs/development.md) — local setup, checks, tests, migrations and CI
- [Operations](docs/operations.md) — health, metrics, alerts, runbooks and troubleshooting
- [Security](docs/security.md) — auth/session model, 2FA, rate limits, SSRF and hardening

## Architecture

```
Browser ──> nginx ──> React frontend (static)
                    └─ /api/v1/ ──> diffmind_api (FastAPI) ──> PostgreSQL
                                         │
                                         ├── internal API <── diffmind_tg_bot (aiogram)
                                         └── SQLAlchemy models shared via diffmind_core

PostgreSQL (due pages) ──> scheduler ──> RabbitMQ [checks] ──> worker
                                                               │
                                                               ├──> Rust scraper (headless Chromium)
                                                               ├──> PostgreSQL (snapshots, changes)
                                                               ├──> LLM (optional summary)
                                                               ├──> RabbitMQ [notifications] ──> worker ──> Telegram
                                                               └──> RabbitMQ [embeddings] ──> worker ──> embeddings API ──> pgvector

PostgreSQL (email outbox) ──> scheduler ──> RabbitMQ [emails] ──> worker ──> SMTP
```

Key design decisions:

- The scraper is stateless and isolated. It only knows how to turn a URL into text and
  how to diff two texts, which makes it easy to scale or replace.
- All domain logic and persistence live in Python.
- RabbitMQ (taskiq + aio-pika) is used as the task broker with four queues: `checks`,
  `notifications`, `emails` and `embeddings`, plus a dead-letter queue for rejected
  messages.
- Redis provides per-page and per-notification distributed locks so duplicate tasks
  cannot run concurrently. The worker also re-checks the latest snapshot inside the
  database transaction, so stale or duplicate results are never written.
- Failed page checks use exponential backoff (`consecutive_failures`, capped at the
  page interval). Notifications use a transactional outbox: the scheduler re-dispatches
  pending changes with exponential backoff until they are delivered, become permanently
  unreachable (Telegram forbidden unlinks the account), or reach the attempt limit.
- Registration emails use the same outbox pattern in the `email_messages` table, so the
  API never talks to SMTP directly. Password reset uses the same transactional outbox
  with a separate message kind. Both email features are disabled by default.
- Access tokens are short-lived (15 minutes by default). Refresh tokens are opaque,
  stored only as SHA-256 hashes in `refresh_sessions`, delivered in an `httpOnly`,
  `SameSite=Lax` cookie and rotated on every refresh. Sessions are grouped into token
  families: replaying a rotated token outside the short reuse grace window revokes
  that family (the login's rotations) without logging out other devices, and password
  reset/change revokes all sessions.
- Redis provides atomic Lua-based rate-limit counters (fail closed with `503` by
  default if Redis is down; production requires `RATE_LIMIT_FAIL_CLOSED=true`) and
  per-user page quotas are enforced transactionally in PostgreSQL.
- Structured JSON logs include a request ID (also returned as `X-Request-ID`) and user
  context where available. Prometheus metrics are exposed by the API, worker and
  scheduler; `/ready` checks PostgreSQL and Redis.
- AI features use an OpenAI-compatible Chat Completions API (`LLM_BASE_URL`,
  `LLM_API_KEY`, `LLM_MODEL`), so OpenAI, OpenRouter, Ollama or vLLM can be plugged in.
  If the LLM is not configured, the rest of the app still works: notifications fall
  back to a raw diff excerpt and AI endpoints return `503`.
- The frontend reads `GET /features` to discover which optional integrations are
  configured and hides unavailable controls: the Telegram linking card, AI summary and
  Ask AI panels, and the Forgot password link when password reset is disabled. Stored
  AI summaries remain visible as part of the change history.
- Semantic Q&A uses an OpenAI-compatible Embeddings API (`EMBEDDING_BASE_URL`,
  `EMBEDDING_API_KEY`, `EMBEDDING_MODEL`; falls back to the `LLM_*` base URL and key).
  When configured, the worker stores one `vector` embedding per change in PostgreSQL
  (pgvector) and Ask AI retrieves the most relevant changes by cosine distance before
  answering. Embedding failures are retried with exponential backoff; when embeddings
  are disabled or unavailable, Q&A falls back to the latest changes.

## Quick start (Docker Compose)

Requirements: Docker with Compose v2. Compose uses the `pgvector/pgvector:pg18`
PostgreSQL image; the API migration enables the `vector` extension automatically.

```bash
cp .env.example .env
# edit .env: set JWT_SECRET, INTERNAL_TOKEN, TELEGRAM_BOT_TOKEN and optionally LLM_*
docker compose --env-file .env -f deploy/docker-compose.dev.yml up --build
```

Open http://localhost:8080 and create an account.

Email verification and password reset are optional and off by default. To try them
locally, enable the features in `.env`:

```dotenv
EMAIL_VERIFICATION_ENABLED=true
PASSWORD_RESET_ENABLED=true
SMTP_HOST=mailpit
SMTP_PORT=1025
SMTP_FROM_EMAIL=noreply@diffmind.local
SMTP_STARTTLS=false
```

Then start (or recreate) the stack with the bundled Mailpit SMTP catcher:

```bash
docker compose --env-file .env -f deploy/docker-compose.dev.yml --profile mail up -d --build
```

Register, then open http://localhost:8025 to read the message and follow the link.
Login is blocked until the address is confirmed. The **Forgot password?** link on the
sign-in form sends a reset email to the same Mailpit inbox.

To inspect metrics and dashboards, start the optional observability profile (Prometheus
at http://localhost:9090, Grafana at http://localhost:3000 with `admin` / `admin`):

```bash
docker compose --env-file .env -f deploy/docker-compose.dev.yml --profile observability up -d
```

Useful endpoints:

| Service              | URL                              |
| -------------------- | -------------------------------- |
| Web app              | http://localhost:8080            |
| API docs (Swagger)   | http://localhost:8000/docs       |
| API liveness         | http://localhost:8000/health     |
| API readiness        | http://localhost:8000/ready      |
| API metrics          | `http://api:8000/metrics` (Bearer `METRICS_TOKEN`) |
| Scraper health       | `http://scraper:8001/health` (internal Compose network only) |
| RabbitMQ management  | http://localhost:15672 (diffmind / diffmind) |
| Adminer              | http://localhost:8081            |
| Mailpit (optional)   | http://localhost:8025            |
| Prometheus (optional)| http://localhost:9090            |
| Grafana (optional)   | http://localhost:3000 (admin / admin) |

Smoke scenario:

1. Register in the web app.
2. Open the dashboard, press **Link Telegram** and follow the deep link to the bot
   (`/start <code>`). The bot confirms the linked account.
3. Add a page URL (for example a page with frequently changing content or your own
   test page served locally). The first check creates a baseline snapshot.
4. Press **Check now** after modifying the page. Wait a few seconds: the change appears
   in the history, and a Telegram notification is sent if the bot token is configured.
5. Open the change to see the diff, press **AI summary** (if the LLM is configured) and
   ask a question in the **Ask AI** panel or with `/ask <page_id> <question>` in the bot.

## Environment variables

| Variable                 | Default                          | Description                                      |
| ------------------------ | -------------------------------- | ------------------------------------------------ |
| `ENVIRONMENT`            | `development`                    | Set `production` to enforce strict startup checks on secrets, cookies and rate limiting |
| `JWT_SECRET`             | dev value in compose             | Secret used to sign API access tokens; production requires at least 32 non-placeholder characters |
| `TOTP_ENCRYPTION_KEY`    | dev value in compose             | Fernet key encrypting stored TOTP and webhook signing secrets (API and worker); keep stable and set a unique value in production |
| `ACCESS_TOKEN_TTL_MINUTES` | `15`                           | Access JWT lifetime                              |
| `REFRESH_TOKEN_TTL_DAYS` | `30`                             | Refresh session lifetime                         |
| `REFRESH_REUSE_GRACE_SECONDS` | `5`                         | Concurrent refresh replay grace window           |
| `TWO_FACTOR_CHALLENGE_TTL_SECONDS` | `300`                     | Lifetime of the 2FA login challenge token       |
| `TWO_FACTOR_TRUSTED_DEVICE_DAYS` | `30`                      | Lifetime of "remember this device" cookies for 2FA |
| `WEBAUTHN_RP_ID`         | host of `FRONTEND_URL`           | WebAuthn relying party id (passkeys); defaults to the `FRONTEND_URL` hostname |
| `WEBAUTHN_RP_NAME`       | `DiffMind`                       | WebAuthn relying party display name |
| `WEBAUTHN_CHALLENGE_TTL_SECONDS` | `300`                     | Lifetime of passkey registration/login challenges |
| `COOKIE_SECURE`          | `false`                          | Set `true` for HTTPS refresh cookies             |
| `CORS_ORIGINS`           | `http://localhost:8080,http://localhost:5173` | Comma-separated allowed browser origins (set the public HTTPS origin in production) |
| `API_URL`                | `http://api:8000`                | API base URL used by the Telegram bot            |
| `PASSWORD_RESET_ENABLED` | `false`                          | Enable password reset emails and tokens          |
| `PASSWORD_RESET_TTL_MINUTES` | `60`                         | Password reset link lifetime                     |
| `PASSWORD_RESET_COOLDOWN_SECONDS` | `60`                   | Minimum delay between reset emails               |
| `RATE_LIMIT_ENABLED`     | `true`                           | Enable Redis-backed rate limits                  |
| `RATE_LIMIT_FAIL_CLOSED` | `true`                           | Reject rate-limited requests if Redis is down    |
| `RATE_LIMIT_LOGIN_PER_IP_PER_MINUTE` | `10`                 | Login attempts per IP per minute                 |
| `RATE_LIMIT_LOGIN_PER_EMAIL_PER_MINUTE` | `5`              | Login attempts per email per minute              |
| `RATE_LIMIT_REGISTER_PER_IP_PER_HOUR` | `5`                 | Registrations per IP per hour                    |
| `RATE_LIMIT_EMAIL_PER_IP_PER_HOUR` | `5`                     | Verification/reset email requests per IP/hour    |
| `RATE_LIMIT_AI_PER_USER_PER_HOUR` | `30`                   | AI summary/Q&A calls per user per hour           |
| `RATE_LIMIT_CHECKS_PER_USER_PER_MINUTE` | `10`             | Manual page checks per user per minute           |
| `RATE_LIMIT_PASSWORD_RESET_PER_IP_PER_MINUTE` | `10`       | Password reset submissions per IP per minute     |
| `RATE_LIMIT_PASSWORD_CHANGE_PER_USER_PER_MINUTE` | `10`   | Password change attempts per authenticated user per minute |
| `RATE_LIMIT_REFRESH_PER_IP_PER_MINUTE` | `60`             | Token refresh calls per IP per minute            |
| `RATE_LIMIT_VERIFY_PER_IP_PER_MINUTE` | `10`              | Email verification submissions per IP per minute |
| `RATE_LIMIT_2FA_PER_IP_PER_MINUTE` | `10`                  | Two-factor login attempts per IP per minute      |
| `RATE_LIMIT_2FA_PER_USER_PER_MINUTE` | `5`                 | Two-factor login attempts per user per minute    |
| `RATE_LIMIT_2FA_MANAGE_PER_USER_PER_MINUTE` | `10`           | 2FA setup/disable/recovery-code calls per user per minute |
| `MAX_PAGES_PER_USER`     | `50`                             | Maximum tracked pages per user                   |
| `TRUST_PROXY_HEADERS`    | `true` in Compose                | Trust `X-Real-IP` / `X-Forwarded-For` for limits |
| `PASSWORD_BREACH_CHECK_ENABLED` | `false`                   | Check new passwords against Have I Been Pwned (k-anonymity, recommended in production) |
| `HIBP_TIMEOUT_SECONDS`   | `3`                              | Timeout for the HIBP range request; fails open on outage |
| `LOG_LEVEL`, `LOG_FORMAT` | `INFO`, `json` in Compose       | Logging level and `json`/`text` format           |
| `METRICS_ENABLED`        | `true` in Compose                | Expose API `/metrics` and worker/scheduler ports |
| `METRICS_TOKEN`          | dev value in compose             | Required bearer token protecting `/metrics` on API, worker and scheduler |
| `WORKER_METRICS_PORT`    | `9100`                           | Internal metrics port for the worker             |
| `SCHEDULER_METRICS_PORT` | `9101`                           | Internal metrics port for the scheduler          |
| `OTEL_TRACES_ENABLED`    | `false`                          | Enable OpenTelemetry OTLP/HTTP tracing in API/worker |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty                       | OTLP/HTTP traces endpoint (e.g. `http://otel-collector:4318/v1/traces`) |
| `OTEL_SERVICE_NAME`      | `diffmind-api`/`diffmind-worker` | OTel service name (set per service) |
| `INTERNAL_TOKEN`         | dev value in compose             | Shared secret for API <-> bot internal requests  |
| `FRONTEND_URL`           | `http://localhost:8080`          | Base URL used in Telegram notification links     |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` | empty, `diffmind_bot` | Telegram linking controls are shown only when both are set |
| `LLM_BASE_URL`           | empty                            | OpenAI-compatible base URL, e.g. `https://api.openai.com/v1` |
| `LLM_API_KEY`            | empty                            | API key for the LLM provider                     |
| `LLM_MODEL`              | empty                            | Chat model name                                  |
| `LLM_PROXY_URL`          | empty                            | Optional HTTP/SOCKS proxy for LLM requests       |
| `EMBEDDING_BASE_URL`     | empty (falls back to `LLM_BASE_URL`) | OpenAI-compatible embeddings base URL        |
| `EMBEDDING_API_KEY`      | empty (falls back to `LLM_API_KEY`)  | API key for the embedding provider           |
| `EMBEDDING_MODEL`        | empty                            | Embedding model; empty disables semantic search  |
| `EMBEDDING_PROXY_URL`    | empty (falls back to `LLM_PROXY_URL`) | Optional HTTP/SOCKS proxy for embedding requests |
| `EMBEDDING_BATCH_SIZE`   | `20`                             | Changes claimed per scheduler embedding dispatch |
| `EMBEDDING_MAX_ATTEMPTS` | `5`                              | Embedding attempts before a change is given up   |
| `EMBEDDING_RETRY_BASE_SECONDS` | `60`                        | Base delay for exponential embedding retries     |
| `EMBEDDING_MAX_INPUT_CHARS` | `8000`                        | Max characters of a change sent to the embedder  |
| `ECHO_SQL`               | `0`                              | Log SQL queries                                  |
| `SCRAPER_ALLOW_PRIVATE_NETWORKS` | `false`                  | Disables SSRF blocking for local smoke tests only |
| `PAGE_LOCK_TTL_SECONDS`  | `180`                            | TTL of the Redis lock around a page check        |
| `PAGE_RETRY_BASE_SECONDS`| `60`                             | Base delay for exponential page-check backoff    |
| `SCHEDULER_INTERVAL_SECONDS` | `5.0`                        | Sleep between scheduler loop iterations          |
| `SCHEDULER_BATCH_SIZE`   | `50`                             | Max rows claimed per queue/type per scheduler loop |
| `NOTIFICATION_MAX_ATTEMPTS` | `5`                           | Delivery attempts before a notification is closed |
| `NOTIFICATION_RETRY_BASE_SECONDS` | `60`                    | Base delay for notification outbox retries       |
| `WEBHOOK_TIMEOUT_SECONDS` | `10`                            | Timeout for user webhook deliveries              |
| `WEBHOOK_ALLOW_PRIVATE_NETWORKS` | `false`                  | Disables webhook SSRF protection for local tests only |
| `RETENTION_ENABLED`      | `true`                           | Run periodic pruning of old changes/snapshots    |
| `RETENTION_DAYS`         | `180`                            | Delete changes older than this many days         |
| `RETENTION_MAX_CHANGES_PER_PAGE` | `500`                    | Keep at most this many changes per page          |
| `RETENTION_INTERVAL_SECONDS` | `3600`                       | How often the scheduler runs retention           |
| `RETENTION_BATCH_SIZE`   | `1000`                           | Rows deleted per batch                           |
| `EMAIL_VERIFICATION_ENABLED` | `false`                     | Require email confirmation before login          |
| `EMAIL_VERIFICATION_TOKEN_TTL_MINUTES` | `1440`            | Verification link lifetime                       |
| `EMAIL_VERIFICATION_RESEND_COOLDOWN_SECONDS` | `60`        | Minimum delay between verification emails        |
| `EMAIL_MAX_ATTEMPTS`     | `5`                              | SMTP delivery attempts before an email is failed |
| `EMAIL_RETRY_BASE_SECONDS` | `60`                           | Base delay for email outbox retries              |
| `EMAIL_LOCK_TTL_SECONDS` | `180`                            | TTL of the Redis lock around an email delivery   |
| `SMTP_HOST`              | empty                            | SMTP server; required when verification or reset is enabled |
| `SMTP_PORT`              | `587`                            | SMTP port                                        |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | empty                    | Optional SMTP credentials                        |
| `SMTP_FROM_EMAIL`        | empty                            | Sender address; required when verification or reset is enabled |
| `SMTP_FROM_NAME`         | `DiffMind`                       | Sender display name                              |
| `SMTP_STARTTLS`          | `true`                           | Upgrade the SMTP connection with STARTTLS        |
| `SMTP_SSL`               | `false`                          | Use implicit TLS (mutually exclusive with STARTTLS) |
| `SMTP_TIMEOUT_SECONDS`   | `15`                             | SMTP connection/operation timeout                |

Scanner limits are configured in `services/scraper`: page timeout 60s, selector wait 8s,
and a short settle delay after render for client-side scripts.

## Scraping safety and comparison controls

The scraper resolves hostnames before navigation and rejects loopback, private,
link-local, CGNAT, multicast, documentation, IPv4-mapped and IPv6 unique-local/link-local
addresses, including the cloud metadata address `169.254.169.254`. Every HTTP(S) request
made by Chromium (top-level navigation, redirects and subresources) is intercepted and
validated against the same policy, and the final URL is checked again after rendering.
The scraper port is exposed only on the internal Compose network. For hostile
multi-tenant deployments, also apply an egress firewall or an outbound proxy as
defense in depth.

`SCRAPER_ALLOW_PRIVATE_NETWORKS=true` bypasses these checks and exists only for local
smoke tests against a test server on a private address. Never enable it in production.

Each page can define an optional CSS selector, wait-for-selector selector, extra wait after load (0–15000 ms), full-page scroll, an optional conditional alert (`alert_condition`: `contains`/`not_contains`/`regex`) and a list of regular-expression ignore
patterns. Patterns are applied line by line before hashing and diffing, so changing
noise (timestamps, counters, ads) does not create changes or notifications. Selector and
ignore patterns can be edited on the page detail screen; the API validates regex
syntax, pattern length and the maximum number of patterns.

A paused page returns `409` from `POST /pages/{id}/check`; running a manual check no
longer resumes it implicitly. Resume the page first, then trigger the check.

Notifications can be muted per page (`notify_enabled`, default `true`) from the page
card, the page detail screen, the API (`PATCH /pages/{id}`), or the bot with
`/mute <page_id>` and `/unmute <page_id>`. Muting immediately suppresses changes that
are still waiting for delivery; re-enabling does not replay changes that accumulated
while the page was muted, so only new changes notify. Muted pages are excluded from
both instant delivery and digests.

## Tags, search and filtering

Pages can be organized with flat, color-coded tags (eight built-in colors). Each user
can create up to 20 tags, and a page can carry up to 10 tags. Tag names are trimmed and
unique per user ignoring case. Deleting a tag removes only its assignments; the pages
and their history are kept.

The dashboard's **Search title or URL** box matches case-insensitively, while the tag
chips, status selector and sort control narrow the page list server-side. Multiple
selected tags use OR semantics (match a page carrying any selected tag). Filters are
stored in the URL (`q`, repeated `tag`, `status`, `folder`, `sort`/`order`), so a
filtered view can be bookmarked or shared. Tags are created, renamed, recolored and
deleted from the **Manage tags** panel, assigned while adding a page, and edited on
the page detail screen.

## Folders, display names and bulk actions

Each page can be named with an optional display name that is separate from the
scraped page title. When set, the display name is used on the dashboard, page detail,
search, notifications, digests, Telegram bot messages, AI summaries and page Q&A.
Clearing it falls back to the scraped title.

Folders are flat, one level deep, and optional: each page belongs to at most one
folder. Each user can create up to 50 folders with names unique per user ignoring
case. Deleting a folder keeps its pages and history, leaving them unfiled. Folders
are created, renamed and deleted from the **Manage folders** panel, assigned while
adding a page or in the **Page details** card, and filtered from the dashboard
(`folder_id` or `unfiled` query parameters on `GET /pages`).

Pages can be selected individually or with **Select all** for bulk actions: pause,
resume, mute, unmute, move to a folder or remove from a folder, add tags, remove tags
and delete. Bulk tag additions enforce the 10-tags-per-page limit for every selected
page and the whole bulk request is transactional.

## Email verification flow

When `EMAIL_VERIFICATION_ENABLED=true`, registration creates an unverified user, stores
only the SHA-256 hash of a one-time token and inserts a pending `email_messages` row in
the same transaction. The scheduler claims due messages with `FOR UPDATE SKIP LOCKED` and
publishes them to the `emails` queue; the worker takes a Redis lock, sends the message
through SMTP and records success or an exponential retry. Exhausted attempts are marked
`failed_at`, and tokens are cleared once used or superseded.

Login returns `403` until the address is confirmed. `POST /auth/verify-email/resend`
rotates the token (subject to the cooldown) and always returns `202`, so it does not
reveal whether an account exists. Existing users are marked verified by the migration
so enabling the feature does not lock anybody out.

## Sessions, refresh tokens and password reset

Login creates a row in `refresh_sessions` and sets an opaque refresh token in an
`httpOnly`, `SameSite=Lax` cookie (add `Secure` via `COOKIE_SECURE=true` on HTTPS).
The browser keeps only the short-lived access JWT in memory and calls `/auth/refresh`
on startup or after a `401`; concurrent refreshes are collapsed into a single request.
Each refresh rotates the token and revokes the previous one. Replaying a revoked token
outside `REFRESH_REUSE_GRACE_SECONDS` is treated as theft and revokes the whole token
family (that login's rotations) without affecting other devices. Access JWTs carry a
session ID (`sid`), so logout, password reset and password change immediately invalidate
existing access tokens.

Password reset is opt-in with `PASSWORD_RESET_ENABLED=true` (SMTP settings required).
`POST /auth/password/forgot` always returns `202` to avoid account enumeration, stores
only the SHA-256 hash of the token, applies a cooldown and queues a `password_reset`
message in the `email_messages` outbox. A successful reset clears the token, cancels
pending reset emails, and revokes all refresh sessions for the user.

Signed-in users can review and revoke sessions and configure notifications and their
time zone on the `/settings` screen (`GET /auth/sessions`, `DELETE /auth/sessions/{id}`,
`DELETE /auth/sessions`, `PATCH /users/me`, `GET/PATCH /users/me/notifications`). Time
zones are validated against the IANA database and used for dates in notifications and
email. Notifications can be delivered instantly, as a daily digest, or as a weekly
digest on the chosen local weekday and hour. Quiet hours are evaluated in the user's
local time zone and support windows crossing midnight; deferred notifications are
delivered when the window ends without consuming delivery retry attempts. Daily and
weekly digests are grouped by page, split across Telegram messages when needed, and
retried through the `notification_digests` outbox without duplicating a period.
Per-page notification muting is described above; the bot exposes `/settings` for a
read-only summary and `/mute` / `/unmute` for toggling pages, while changing modes and
schedules stays in the web settings screen.
Account deletion
(`DELETE /users/me` with `{ "password": "..." }`) re-checks the password, is rate-limited
and immediately cascades to pages, snapshots, changes, sessions, notification digests
and queued emails. It has
no grace period and cannot be undone.

## Two-factor authentication (TOTP)

Users can enable TOTP two-factor authentication in `/settings` using any standard
authenticator app. Setup returns a one-time secret and `otpauth://` URI; the web UI
renders a QR code locally in the browser. The secret is stored encrypted in the database
with Fernet using `TOTP_ENCRYPTION_KEY`, and 2FA becomes active only after the user
confirms a valid 6-digit code. Enabling generates ten single-use recovery codes that are
shown once and stored only as hashes.

When 2FA is enabled, `POST /auth/login` returns `202` with `two_factor_required: true`
and a short-lived single-use `challenge_token` instead of creating a session.
`POST /auth/login/2fa` accepts that token together with a TOTP code (±1 time step) or a
recovery code and returns the normal access token and refresh cookie. TOTP codes cannot
be replayed (`totp_last_used_step`), recovery codes are consumed atomically, and failed
guesses are rate-limited per IP and per user.

Endpoints: `POST /auth/2fa/setup`, `POST /auth/2fa/enable`, `POST /auth/2fa/disable`
(requires password and a TOTP or recovery code), and
`POST /auth/2fa/recovery-codes/regenerate` (requires password and a TOTP or recovery
code). Enabling or disabling 2FA signs out all other sessions. Password reset and
password change do **not** disable 2FA: the second factor is still required at the next
login, so keep recovery codes safe. There is no "remember this device" option yet; a
code is required on every new sign-in.

## Security hardening

- **Headers:** nginx (both the frontend container and the production edge proxy) sends a
  strict Content-Security-Policy (`default-src 'self'`, no inline scripts/styles),
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`,
  `Permissions-Policy`, `Cross-Origin-Opener-Policy` and hides the nginx version. The
  production HTTPS server also sends `Strict-Transport-Security`. The shared snippet is
  `deploy/nginx/security-headers.conf`; it is included explicitly in every location block
  that defines its own `add_header` directives because nginx stops inheriting them there.
- **Breached passwords:** with `PASSWORD_BREACH_CHECK_ENABLED=true`, registration, password
  reset and password change reject passwords found in Have I Been Pwned and return `400`.
  The lookup uses k-anonymity: only the first five characters of the SHA-1 hash are sent
  to `api.pwnedpasswords.com`, the request sets `Add-Padding: true`, ignores proxy
  environment variables and fails open on network errors/timeouts so a third-party outage
  cannot block sign-up. It is off by default and recommended for production.
- **Containers:** the scraper image runs as an unprivileged user (`uid 10001`). In Compose
  it and the production services use read-only root filesystems where possible, dropped
  capabilities, `no-new-privileges`, tmpfs `/tmp`, PID/memory/CPU limits and no published
  database/broker ports in production.

## Rate limits and quotas

Rate limits use an atomic Redis Lua `INCR`/`EXPIRE` counter keyed by IP, email or user
ID, so concurrent requests cannot bypass the limit. Exceeding a limit returns `429` with
a `Retry-After` header. Limits are configurable with the `RATE_LIMIT_*` variables above.
If Redis is unavailable, rate-limited requests fail closed with `503` by default
(`RATE_LIMIT_FAIL_CLOSED=true`, also required in production); setting it to `false` is
only for local debugging. Page creation is protected by a
transactional per-user row lock and count against `MAX_PAGES_PER_USER`, returning `409`
when the quota is reached. When running behind nginx, keep `TRUST_PROXY_HEADERS=true` so
client IPs come from `X-Real-IP`/`X-Forwarded-For`; do not enable it when clients can
reach the API directly.

## Observability

- **Logs:** API, worker and scheduler emit JSON logs when `LOG_FORMAT=json`. Each API
  request gets an `X-Request-ID` (incoming IDs are accepted if they contain only safe
  characters) and logs include `request_id` and `user_id` where available.
- **Health:** `GET /health` is liveness only; `GET /ready` checks PostgreSQL and Redis
  (both required) and reports RabbitMQ and the scraper for diagnostics, returning `503`
  with per-dependency details when a required dependency is unavailable. The API
  container healthcheck uses `/ready`.
- **Metrics:** `GET /metrics` on the API, worker (`9100`) and scheduler (`9101`)
  requires `Authorization: Bearer <METRICS_TOKEN>` and exposes HTTP request
  counts/latencies, LLM counters, page-check, change, notification, email, scheduler,
  retention and backlog metrics. Worker and scheduler ports stay on the internal Compose
  network.
- **Retention:** the scheduler periodically prunes changes older than `RETENTION_DAYS`
  or beyond `RETENTION_MAX_CHANGES_PER_PAGE`, then removes snapshots referenced only by
  deleted changes; the latest snapshot of every page is always kept as the baseline.
  Changing a page's selector or ignore patterns schedules a fresh baseline instead of a
  false change.
- **Dashboards and alerts:** the optional `observability` Compose profile runs Prometheus
  (scraping API, worker and scheduler with `deploy/observability/alerts.yml` rules for
  5xx rate, target availability, queue backlogs, stalled scheduler and LLM/notification
  failures) and Grafana with a provisioned Prometheus datasource and a
  `DiffMind overview` dashboard.

## API overview

All application endpoints except `/health`, `/ready`, `/features`, `/auth/*` and
internal bot endpoints require `Authorization: Bearer <access_token>`.
`GET /metrics` on API, worker and scheduler requires
`Authorization: Bearer <METRICS_TOKEN>` and is disabled unless `METRICS_ENABLED=true`.

- `GET /features` — public capability flags (`telegram_enabled`, `ai_enabled`,
  `password_reset_enabled`, `semantic_search_enabled`) derived from configured
  settings; no secrets are exposed
- `POST /auth/register`, `POST /auth/login` — login returns `202` with a challenge when
  2FA is enabled; complete it with `POST /auth/login/2fa`
- `POST /auth/2fa/setup`, `POST /auth/2fa/enable`, `POST /auth/2fa/disable`,
  `POST /auth/2fa/recovery-codes/regenerate` — manage TOTP two-factor authentication
- `POST /auth/refresh` — rotate the refresh cookie and return a new access token
- `POST /auth/logout` — revoke the current refresh session and clear the cookie
- `POST /auth/verify-email`, `POST /auth/verify-email/resend`
- `POST /auth/password/forgot` — always `202`, sends a reset email only for existing
  accounts when password reset is enabled
- `POST /auth/password/reset` — set a new password and revoke all sessions
- `POST /auth/password/change` — requires the current password and revokes all sessions
- `GET /auth/sessions` — list active sessions (current one marked `is_current`)
- `DELETE /auth/sessions/{id}` — revoke one session (clears the cookie if it is current)
- `DELETE /auth/sessions` — revoke all sessions except the current one
- `GET /users/me`, `PATCH /users/me` — profile and IANA `timezone`
- `GET/PATCH /users/me/notifications` — notification mode (`instant`, `daily_digest`,
  `weekly_digest`), digest hour/weekday, quiet hours and effective time zone
- `DELETE /users/me` — delete the account and all data after password re-entry
- `POST /users/me/telegram/link`, `DELETE /users/me/telegram/link`
- `GET /tags`, `POST /tags`, `PATCH /tags/{id}`, `DELETE /tags/{id}` — manage tags
  (`page_count` is included in responses)
- `GET /folders`, `POST /folders`, `PATCH /folders/{id}`, `DELETE /folders/{id}` —
  manage flat folders (`page_count` is included in responses; deleting a folder leaves
  its pages unfiled)
- `GET /pages` — filters: `q` (display name/title/URL search), repeatable `tag_id`
  (OR), `folder_id`, `unfiled`, `status` (`active`, `paused`, `error`), `sort`
  (`created`, `last_checked`, `last_change`) and `order` (`asc`, `desc`); page
  responses include their `tags`, `folder` and `display_name`
- `POST /pages`, `GET /pages/{id}`, `PATCH /pages/{id}`, `DELETE /pages/{id}` — accept
  `display_name` and `folder_id`; page responses include `notify_enabled`; setting it
  to `false` suppresses pending changes, and re-enabling starts notifications for
  future changes only
- `POST /pages/bulk` — apply `pause`, `resume`, `mute`, `unmute`, `move_folder`,
  `add_tags`, `remove_tags` or `delete` to up to 200 owned pages in one transaction
- `POST /pages/{id}/check` — queue an immediate check for an active page (`202 Accepted`,
  `409 Conflict` when paused)
- `GET /pages/{id}/changes` — change history envelope `{ "items": [...], "next_cursor": "..." }`;
  supports `limit` (1–100, default 50) and opaque `before` cursor from `next_cursor`
  for loading older changes (`next_cursor` is `null` when fully loaded; invalid or
  cross-page cursors return `400`)
- `GET /changes/{id}`
- `POST /changes/{id}/summarize`
- `POST /pages/{id}/ask` — answers from semantically relevant changes when embeddings
  are configured, otherwise from the latest changes
- Internal (header `X-Internal-Token`): `POST /internal/telegram/link`,
  `GET /internal/telegram/{tg_id}/pages`,
  `GET /internal/telegram/{tg_id}/settings`,
  `PATCH /internal/telegram/{tg_id}/pages/{page_id}/notifications`,
  `GET /internal/telegram/{tg_id}/pages/{page_id}/last-change`,
  `POST /internal/telegram/{tg_id}/ask`

A page check compares the new content hash with the latest snapshot. The first
successful check stores a baseline snapshot without creating a change. Subsequent
checks create a change only when the normalized content actually changes. Page checks
and notifications are deduplicated with Redis locks and database constraints, and a
failed check schedules an exponential retry instead of losing the page.

## Production deployment (Docker Compose)

`deploy/docker-compose.prod.yml` is a hardened single-host stack: nginx terminates TLS
(HTTP redirects to HTTPS, HSTS enabled), `COOKIE_SECURE=true`, Python services run as
configured images, the scraper is read-only/unprivileged with limits, and PostgreSQL,
Redis and RabbitMQ have no host ports. Adminer, Mailpit, Prometheus and Grafana are not
part of the production stack.

```bash
cp .env.prod.example .env.prod
# edit .env.prod: replace all secrets, set FRONTEND_URL/CORS_ORIGINS and TLS_CERTS_DIR
# place fullchain.pem and privkey.pem in TLS_CERTS_DIR
docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml up -d --build
```

The API container runs `alembic upgrade head` on startup. Verify readiness at
`https://<host>/api/v1/ready` (the edge strips the `/api/v1` prefix), then register an
account. Keep `.env.prod`, TLS keys and backups out of version control.

Backups use `pg_dump` in custom format with atomic rename, `0600` permissions and age
rotation:

```bash
./deploy/backup.sh
# e.g. daily cron: 15 3 * * * cd /srv/diffmind && ./deploy/backup.sh >> backups/backup.log 2>&1
```

Restore into a running stack (replace `<file>` with a dump from `backups/`):

```bash
docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml exec -T postgres \
  pg_restore -U diffmind -d diffmind --clean --if-exists --no-owner < backups/<file>.dump
```

Back up volumes (or the dump directory) off-host and test restores periodically. For
multi-tenant or public deployments, set `PASSWORD_BREACH_CHECK_ENABLED=true`, enable SMTP
and monitoring, and add network egress restrictions around the scraper as defense in
depth.

## Local development (without Docker)

Python dependencies are managed by uv, the workspace requires Python 3.15.

```bash
uv sync --all-packages

# Infrastructure
docker compose -f deploy/docker-compose.dev.yml up -d postgres redis rabbitmq

# API
export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
export RABBITMQ_URL=amqp://diffmind:diffmind@localhost:5672//
export REDIS_URL=redis://localhost:6379/0
export SCRAPER_URL=http://localhost:8001
alembic upgrade head
granian --interface asgi diffmind_api.main:app --host 0.0.0.0 --port 8000 --loop uvloop

# Scraper (requires a Chromium binary, set CHROME_PATH if it is not auto-detected)
cd services/scraper && cargo run

# Worker and scheduler
taskiq worker diffmind_worker.broker:broker diffmind_worker.tasks
python -m diffmind_worker.scheduler

# Bot
python -m diffmind_tg_bot

# Frontend dev server (proxies /api/v1 to localhost:8000)
cd frontend && npm install && npm run dev
```

Checks:

```bash
ruff check packages services migrations tests
ruff format --check packages services migrations tests
ty check packages services migrations tests
cd services/scraper && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test
cd frontend && npm ci && npm audit --audit-level=high && npm run build
# Dependency audits (cargo-audit can be installed with `cargo install cargo-audit --locked`)
cargo audit --file services/scraper/Cargo.lock
uv export --frozen --no-emit-workspace -o /tmp/diffmind-requirements.txt && uvx pip-audit -r /tmp/diffmind-requirements.txt
cp .env.example .env && docker compose --env-file .env -f deploy/docker-compose.dev.yml config -q
```

Integration tests need PostgreSQL and Redis (the same services as local development):

```bash
docker compose -f deploy/docker-compose.dev.yml up -d postgres redis
export DATABASE_URL=postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind
export RABBITMQ_URL=amqp://diffmind:diffmind@localhost:5672//
export REDIS_URL=redis://localhost:6379/0
alembic upgrade head
pytest -q
```

They run the real API, database, Redis locks and worker pipeline against local fake
scraper, OpenAI-compatible LLM and SMTP servers.

End-to-end Playwright tests live in `frontend/e2e`. They run against the full Compose
stack with Mailpit and verification/password reset enabled:

```bash
# .env: EMAIL_VERIFICATION_ENABLED=true, PASSWORD_RESET_ENABLED=true,
# SMTP_HOST=mailpit, SMTP_PORT=1025, SMTP_STARTTLS=false,
# SMTP_FROM_EMAIL=noreply@diffmind.local
docker compose --env-file .env -f deploy/docker-compose.dev.yml --profile mail up -d --build
cd frontend
npm ci
npx playwright install chromium
npm run e2e
docker compose --env-file .env -f deploy/docker-compose.dev.yml --profile mail down -v
```

CI runs backend lint/migrations/pytest plus `pip-audit`, Rust fmt/clippy/tests plus
`cargo audit`, frontend build plus `npm audit`, the Playwright job against
Compose/Mailpit, Trivy HIGH/CRITICAL image scans for all three built images, and
Dependabot updates for Python, Rust, npm, Docker and GitHub Actions dependencies.

## Project layout

```
packages/diffmind_core/       SQLAlchemy models, shared LLM client/prompts
services/diffmind_api/        FastAPI application and routers
services/diffmind_worker/     taskiq broker, tasks, scheduler
services/diffmind_tg_bot/     aiogram bot
services/scraper/             Rust axum scraper (headless Chromium)
frontend/                     React + TypeScript UI and Playwright E2E specs
migrations/                   Alembic migrations
deploy/                       Docker Compose, nginx and observability configuration
```

## Limitations / next steps

- Headless Chromium renders pages without authentication, cookies or anti-bot solving.
- Semantic Q&A uses a brute-force pgvector cosine scan over a page's (capped) change
  history; it is intentionally simple and has no approximate-nearest-neighbour index.
  When embeddings are unavailable it falls back to the latest changes.
- The observability stack and Mailpit are optional Compose profiles intended for
  local/staging use; use external SMTP and monitoring with the production Compose stack.
- 2FA has no "remember this device" option and does not support WebAuthn/passkeys;
  future scraper browser reuse, additional bot commands and page organization
  enhancements remain separate stages.
- SSRF protection is application-level; pair it with network egress restrictions for
  untrusted multi-tenant use.
- Telegram delivery errors beyond retries and forbidden-chat unlinking are only surfaced
  through `notification_error`; there is no admin UI for the dead-letter queue yet.
