# Configuration

DiffMind services read configuration from environment variables through
Pydantic Settings (`pydantic-settings`). Compose passes variables from `.env`
(development) or `.env.prod` (production) using `env_file`/explicit
`environment` mapping. Each service also looks for `.env` in its working
directory; do not commit real `.env`/`.env.prod` files. Start from
[`.env.example`](../.env.example) and [`.env.prod.example`](../.env.prod.example).

Configuration is split because each process validates only the settings it
needs:

- **API** (`services/diffmind_api/src/diffmind_api/settings.py`) — auth/session
  TTLs, TOTP key, CORS, rate limits, quotas, optional LLM/embedding clients,
  email feature flags/SMTP sender fields, metrics.
- **Worker and scheduler** (`services/diffmind_worker/src/diffmind_worker/settings.py`)
  — DB/RabbitMQ/Redis, scraper URL, Telegram token, SMTP credentials, LLM and
  embedding clients, retry/backoff/lock/retention, scheduler loop, metrics.
- **Bot** (`services/diffmind_tg_bot/src/diffmind_tg_bot/settings.py`) — token,
  API base URL, internal token, frontend URL.
- **Scraper** (`services/scraper/src/main.rs`) — Chromium path, port, SSRF
  bypass for local testing, Rust log filter.

Compose maps the shared variables to each service; see
[`deploy/docker-compose.dev.yml`](../deploy/docker-compose.dev.yml) and
[`deploy/docker-compose.prod.yml`](../deploy/docker-compose.prod.yml).

## Production validation rules

The API refuses to start (`model_validator` raises `ValueError`) when any of
these fail:

- `ENVIRONMENT=production` (case-insensitive) requires:
  - `JWT_SECRET` length ≥32, not the default `change-me-in-production`, and not
    starting with `replace-with`;
  - `INTERNAL_TOKEN` length ≥24, not the default `change-me-internal-token`,
    and not starting with `replace-with`;
  - `TOTP_ENCRYPTION_KEY` a valid Fernet key, not the default dev key and not
    starting with `replace-with`;
  - `COOKIE_SECURE=true`;
  - `RATE_LIMIT_FAIL_CLOSED=true`.
- If `METRICS_ENABLED=true`, `METRICS_TOKEN` must be set (API and worker).
- If `EMAIL_VERIFICATION_ENABLED=true` or `PASSWORD_RESET_ENABLED=true`, the API
  requires `SMTP_HOST` and `SMTP_FROM_EMAIL`. The worker additionally requires
  those plus rejects `SMTP_STARTTLS=true` together with `SMTP_SSL=true`.

Generate secrets with `openssl rand -hex 32` (URL-safe letters/digits are
recommended because secrets are embedded in PostgreSQL/Redis/RabbitMQ URLs),
generate the TOTP key with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep `TOTP_ENCRYPTION_KEY` stable: rotating it makes existing TOTP secrets and
webhook signing secrets undecryptable. Rotating `JWT_SECRET` invalidates access tokens (users refresh
on next request if their session is still valid). Changing
`INTERNAL_TOKEN` requires restarting API and bot together.

## Core infrastructure

| Variable | Services | Default | Description |
| --- | --- | --- | --- |
| `DATABASE_URL` | API, worker, scheduler | none (required) | SQLAlchemy asyncpg URL, e.g. `postgresql+asyncpg://diffmind:diffmind@postgres:5432/diffmind` |
| `RABBITMQ_URL` | API (readiness), worker, scheduler | none (required) | AMQP URL, e.g. `amqp://diffmind:diffmind@rabbitmq:5672//` |
| `REDIS_URL` | API, worker, scheduler | none (required) | Redis URL, e.g. `redis://redis:6379/0` (production includes password) |
| `ECHO_SQL` | API, worker/scheduler | `false` | Log SQL statements (development only) |
| `ENVIRONMENT` | API | `development` | Set to `production` for strict validation |
| `SCRAPER_URL` | API (readiness), worker | `http://scraper:8001` | Scraper base URL |
| `API_URL` | Bot | `http://api:8000` | Internal API base URL used by the bot |
| `FRONTEND_URL` | API, worker, bot | `http://localhost:8080` | Public web origin used in bot/notification/email links and bot settings link; set HTTPS URL in production |
| `CORS_ORIGINS` | API | `http://localhost:8080,http://localhost:5173` | Comma-separated allowed origins for browser requests (credentials enabled). Set to the public origin in production. |

## Authentication, sessions and 2FA

| Variable | Service | Default | Description |
| --- | --- | --- | --- |
| `JWT_SECRET` | API | `change-me-in-production` (dev default; Compose default `dev-jwt-secret-change-me`) | HS256 signing key for access JWTs and 2FA challenge tokens |
| `ACCESS_TOKEN_TTL_MINUTES` | API | `15` | Access JWT lifetime in minutes; `expires_in` is `ttl*60` |
| `REFRESH_TOKEN_TTL_DAYS` | API | `30` | Refresh session lifetime and cookie `Max-Age` |
| `REFRESH_REUSE_GRACE_SECONDS` | API | `5` | Grace window for concurrent refresh of a just-rotated token; replay outside it revokes the token family |
| `COOKIE_SECURE` | API | `false` | Adds `Secure` to the refresh cookie; must be `true` in production |
| `TWO_FACTOR_CHALLENGE_TTL_SECONDS` | API | `300` | Lifetime of the 2FA login challenge token |
| `TWO_FACTOR_TRUSTED_DEVICE_DAYS` | API | `30` | Lifetime of trusted-device cookies that skip TOTP on that device |
| `WEBAUTHN_RP_ID` | API | host of `FRONTEND_URL` | WebAuthn relying party id; must match the public site's registrable domain |
| `WEBAUTHN_RP_NAME` | API | `DiffMind` | WebAuthn relying party display name |
| `WEBAUTHN_CHALLENGE_TTL_SECONDS` | API | `300` | Lifetime of passkey registration/login challenges in Redis |
| `TOTP_ENCRYPTION_KEY` | API, worker | dev Fernet key in Compose | Fernet key encrypting `users.totp_secret_encrypted` and `users.webhook_secret`; must be valid, unique and stable in production (API writes/reads, worker decrypts for delivery) |
| `TRUST_PROXY_HEADERS` | API | `false` (`true` in Compose) | Trust `X-Real-IP` / first `X-Forwarded-For` for client IP (rate limits/audit). Enable only behind nginx; do not enable if clients can reach the API directly |
| `PASSWORD_BREACH_CHECK_ENABLED` | API | `false` | Check new passwords against Have I Been Pwned using k-anonymity (only a 5-char SHA-1 prefix leaves the process); fails open on outage |
| `HIBP_TIMEOUT_SECONDS` | API | `3.0` | Timeout for the HIBP range request |

## Rate limits and quotas

| Variable | Service | Default | Description |
| --- | --- | --- | --- |
| `RATE_LIMIT_ENABLED` | API | `true` | Master switch for Redis-backed rate limits |
| `RATE_LIMIT_FAIL_CLOSED` | API | `true` | When Redis fails, reject rate-limited requests (`503`) instead of allowing; production requires `true` |
| `RATE_LIMIT_LOGIN_PER_IP_PER_MINUTE` | API | `10` | Login attempts per IP per minute |
| `RATE_LIMIT_LOGIN_PER_EMAIL_PER_MINUTE` | API | `5` | Login attempts per email per minute |
| `RATE_LIMIT_REGISTER_PER_IP_PER_HOUR` | API | `5` | Registrations per IP per hour |
| `RATE_LIMIT_EMAIL_PER_IP_PER_HOUR` | API | `5` | Verification/resend/forgot email requests per IP (and per email) per hour |
| `RATE_LIMIT_AI_PER_USER_PER_HOUR` | API | `30` | AI summarize and ask calls per user per hour |
| `RATE_LIMIT_CHECKS_PER_USER_PER_MINUTE` | API | `10` | Manual `POST /pages/{id}/check` calls per user per minute |
| `RATE_LIMIT_PASSWORD_RESET_PER_IP_PER_MINUTE` | API | `10` | Password reset submissions per IP per minute |
| `RATE_LIMIT_PASSWORD_CHANGE_PER_USER_PER_MINUTE` | API | `10` | Password change attempts per user per minute |
| `RATE_LIMIT_REFRESH_PER_IP_PER_MINUTE` | API | `60` | Refresh calls per IP per minute |
| `RATE_LIMIT_VERIFY_PER_IP_PER_MINUTE` | API | `10` | Email verification submissions per IP per minute |
| `RATE_LIMIT_2FA_PER_IP_PER_MINUTE` | API | `10` | 2FA login attempts per IP per minute |
| `RATE_LIMIT_2FA_PER_USER_PER_MINUTE` | API | `5` | 2FA login attempts per user per minute |
| `RATE_LIMIT_2FA_MANAGE_PER_USER_PER_MINUTE` | API | `10` | 2FA setup/enable/disable/recovery-code operations per user per minute |
| `MAX_PAGES_PER_USER` | API | `50` | Tracked pages per user; enforced transactionally with a user row lock; new page over quota returns `409` |

Account deletion is additionally limited to 5 attempts per user per hour
(not configurable). Tag (20/user, 10/page), folder (50/user) and bulk-page
(200/request) limits are constants in the API models.

## Optional AI (LLM and embeddings)

| Variable | Services | Default | Description |
| --- | --- | --- | --- |
| `LLM_BASE_URL` | API, worker | empty | OpenAI-compatible base URL (e.g. `https://api.openai.com/v1`); requests go to `<base>/chat/completions` |
| `LLM_API_KEY` | API, worker | empty | API key for the chat provider |
| `LLM_MODEL` | API, worker | empty | Chat model name; all three are required for AI summaries/Q&A |
| `LLM_PROXY_URL` | API, worker | empty | Optional HTTP/SOCKS proxy URL for LLM requests |
| `EMBEDDING_BASE_URL` | API, worker | empty (falls back to `LLM_BASE_URL`) | OpenAI-compatible base URL for `/embeddings` |
| `EMBEDDING_API_KEY` | API, worker | empty (falls back to `LLM_API_KEY`) | Embedding provider key |
| `EMBEDDING_MODEL` | API, worker | empty | Embedding model; empty disables semantic search (Ask AI falls back to recent changes) |
| `EMBEDDING_PROXY_URL` | API, worker | empty (falls back to `LLM_PROXY_URL`) | Optional proxy URL for embedding requests |
| `EMBEDDING_BATCH_SIZE` | Worker/scheduler | `20` | Changes claimed per scheduler embedding dispatch |
| `EMBEDDING_MAX_ATTEMPTS` | Worker/scheduler | `5` | Attempts before a change stops being retried for embedding |
| `EMBEDDING_RETRY_BASE_SECONDS` | Worker/scheduler | `60` | Base delay for exponential embedding retry (also used as the scheduler claim lease) |
| `EMBEDDING_MAX_INPUT_CHARS` | Worker | `8000` | Max characters of summary/diff text sent to the embeddings endpoint |

The feature flag returned by `/features` is:
`ai_enabled` = LLM base URL + API key + model configured; `semantic_search_enabled`
= embedding client configured (all three of base URL/key/model, after
fallbacks).

## Email verification and password reset

Both email features are off by default. Enabling either requires `SMTP_HOST`
and `SMTP_FROM_EMAIL` in the API and `SMTP_HOST`/`SMTP_FROM_EMAIL` (plus
credentials if needed) in the worker.

| Variable | Services | Default | Description |
| --- | --- | --- | --- |
| `EMAIL_VERIFICATION_ENABLED` | API, worker | `false` | Require verified email before login; registration queues verification email |
| `EMAIL_VERIFICATION_TOKEN_TTL_MINUTES` | API | `1440` | Verification link lifetime (24 hours) |
| `EMAIL_VERIFICATION_RESEND_COOLDOWN_SECONDS` | API | `60` | Minimum delay between verification emails for a user |
| `PASSWORD_RESET_ENABLED` | API, worker | `false` | Enable forgot/reset password flow and expose `password_reset_enabled` in `/features` |
| `PASSWORD_RESET_TTL_MINUTES` | API | `60` | Password reset link lifetime |
| `PASSWORD_RESET_COOLDOWN_SECONDS` | API | `60` | Minimum delay between reset emails for a user |
| `EMAIL_MAX_ATTEMPTS` | Worker | `5` | SMTP delivery attempts before an email is marked failed |
| `EMAIL_RETRY_BASE_SECONDS` | Worker/scheduler | `60` | Base delay for exponential retry; scheduler claim lease for emails |
| `EMAIL_LOCK_TTL_SECONDS` | Worker | `180` | Redis lock TTL around one email delivery |
| `SMTP_HOST` | API (validation), worker | empty | SMTP server hostname (e.g. `mailpit` or provider host) |
| `SMTP_PORT` | Worker | `587` | SMTP port (Mailpit uses `1025`) |
| `SMTP_USERNAME` | Worker | empty | Optional SMTP username |
| `SMTP_PASSWORD` | Worker | empty | Optional SMTP password |
| `SMTP_FROM_EMAIL` | API (validation), worker | empty | Sender address (required when email features enabled) |
| `SMTP_FROM_NAME` | Worker | `DiffMind` | Sender display name |
| `SMTP_STARTTLS` | Worker | `true` | Upgrade plaintext SMTP with STARTTLS; set `false` for Mailpit |
| `SMTP_SSL` | Worker | `false` | Use implicit TLS; cannot be `true` together with `SMTP_STARTTLS=true` |
| `SMTP_TIMEOUT_SECONDS` | Worker | `15.0` | SMTP operation timeout |

Local testing with Mailpit (enabled with the `mail` Compose profile):

```dotenv
EMAIL_VERIFICATION_ENABLED=true
PASSWORD_RESET_ENABLED=true
SMTP_HOST=mailpit
SMTP_PORT=1025
SMTP_FROM_EMAIL=noreply@diffmind.local
SMTP_STARTTLS=false
```

## Telegram

| Variable | Services | Default | Description |
| --- | --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | API, worker, bot | empty | BotFather token. Empty disables bot polling and Telegram delivery; API `/features` hides Telegram controls unless both token and username are set. API and worker must share the same token as the bot |
| `TELEGRAM_BOT_USERNAME` | API | `diffmind_bot` | Bot username used to build `https://t.me/<username>?start=<code>` deep links; also required (with token) for `telegram_enabled` |
| `INTERNAL_TOKEN` | API, bot | `change-me-internal-token` (Compose default `dev-internal-token`; `.env.example` placeholder) | Shared secret for `X-Internal-Token` on `/internal/telegram/*`; must match in API and bot; production requires ≥24 unique chars |

The bot also needs `API_URL` and `FRONTEND_URL` (see core infrastructure).

## Page checks, locks, retries and retention

| Variable | Services | Default | Description |
| --- | --- | --- | --- |
| `PAGE_LOCK_TTL_SECONDS` | Worker/scheduler | `180` | Redis lock TTL per page check; also the scheduler claim lease written to `next_check_at` when dispatching |
| `PAGE_RETRY_BASE_SECONDS` | Worker | `60` | Base delay for page check failures: `min(base * 2^(failures-1), interval_seconds)` (exponent capped at 10) |
| `NOTIFICATION_MAX_ATTEMPTS` | Worker/scheduler | `5` | Max delivery attempts for a change notification or digest |
| `NOTIFICATION_RETRY_BASE_SECONDS` | Worker/scheduler | `60` | Base delay for notification/digest retry (`base * 2^(attempts-1)`, exponent capped at 10); scheduler claim lease for notifications/digests |
| `WEBHOOK_TIMEOUT_SECONDS` | Worker | `10.0` | Timeout for user webhook delivery requests |
| `WEBHOOK_ALLOW_PRIVATE_NETWORKS` | Worker | `false` | Test only: disables webhook SSRF address blocking; never enable in production |
| `SCHEDULER_INTERVAL_SECONDS` | Scheduler | `5.0` | Sleep between scheduler loops |
| `SCHEDULER_BATCH_SIZE` | Scheduler | `50` | Max rows claimed per queue/type per loop (pages, notifications, digests, emails) |
| `RETENTION_ENABLED` | Worker/scheduler | `true` | Run periodic pruning from the scheduler process |
| `RETENTION_DAYS` | Scheduler | `180` | Delete changes older than this many days |
| `RETENTION_MAX_CHANGES_PER_PAGE` | Scheduler | `500` | Keep at most this many newest changes per page (≤0/0 disables the cap) |
| `RETENTION_INTERVAL_SECONDS` | Scheduler | `3600` | How often retention runs; first run happens on the first scheduler loop |
| `RETENTION_BATCH_SIZE` | Scheduler | `1000` | Rows deleted per batch |

## Scraper

| Variable | Services | Default | Description |
| --- | --- | --- | --- |
| `CHROME_PATH` | Scraper | auto-detected by chromiumoxide; image sets `/usr/bin/chromium` | Explicit Chromium/Chrome executable path |
| `SCRAPER_PORT` | Scraper | `8001` | HTTP listen port |
| `SCRAPER_ALLOW_PRIVATE_NETWORKS` | Scraper | `false` (any of `1`, `true`, `yes` enables) | **Test only.** Disables SSRF address blocking; never enable in production |
| `RUST_LOG` | Scraper | `info` | Tracing env filter |

Scraper limits are constants in `services/scraper/src/main.rs` and `diff.rs`:
request body max 10 MB, total render timeout 60 s, selector wait 8 s, settle
delay 600 ms, content max 500,000 chars, diff max 200,000 chars. See
[Scraper](scraper.md).

## Logging and metrics

| Variable | Services | Default | Description |
| --- | --- | --- | --- |
| `LOG_LEVEL` | API, worker/scheduler | `INFO` | Minimum log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, ...) |
| `LOG_FORMAT` | API, worker/scheduler | `text` (Compose default `json`) | `json` emits one JSON object per line with `timestamp`, `level`, `service`, `logger`, `message`, optional `request_id`, `user_id`, `exception`; `text` uses a human format |
| `METRICS_ENABLED` | API, worker/scheduler | `false` (Compose default `true`) | Enable `/metrics` on API and metrics HTTP servers for worker/scheduler; requires `METRICS_TOKEN` |
| `METRICS_TOKEN` | API, worker/scheduler | none | Bearer token for metrics endpoints. Production requires it when metrics are enabled |
| `WORKER_METRICS_PORT` | Worker | `9100` | Internal metrics port exposed by the worker container |
| `SCHEDULER_METRICS_PORT` | Scheduler | `9101` | Internal metrics port exposed by the scheduler container |
| `OTEL_TRACES_ENABLED` | API, worker | `false` | Enable OpenTelemetry OTLP/HTTP tracing (FastAPI, SQLAlchemy, HTTPX spans) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | API, worker | empty | OTLP/HTTP traces endpoint; tracing is inactive when empty |
| `OTEL_SERVICE_NAME` | API, worker | `diffmind-api` / `diffmind-worker` | OTel `service.name` resource attribute |

Prometheus scrapes `api:8000/metrics`, `worker:9100/metrics`,
`scheduler:9101/metrics` with the bearer token in the `observability` Compose
profile. See [Operations](operations.md#metrics).

## Deployment/Compose-only variables

| Variable | Where | Purpose |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | `docker-compose.prod.yml` | PostgreSQL password, embedded in `DATABASE_URL`; required |
| `REDIS_PASSWORD` | `docker-compose.prod.yml` | Redis `requirepass` and URL password; required |
| `RABBITMQ_PASSWORD` | `docker-compose.prod.yml` | RabbitMQ password and AMQP URL; required |
| `FRONTEND_URL`, `CORS_ORIGINS` | `.env.prod` | Public HTTPS origin for links and CORS |
| `TLS_CERTS_DIR` | `docker-compose.prod.yml` | Host directory mounted read-only at `/etc/nginx/certs`; must contain `fullchain.pem` and `privkey.pem` |
| `HTTP_PORT`, `HTTPS_PORT` | `docker-compose.prod.yml` | Host ports mapped to nginx `80`/`443` (defaults `80`/`443`) |
| `IMAGE_TAG` | `docker-compose.prod.yml` | Optional image tag suffix for locally built images (default `latest`) |
| `BACKUP_DIR`, `BACKUP_KEEP_DAYS`, `COMPOSE_ENV_FILE`, `COMPOSE_FILE` | `deploy/backup.sh` | Override backup output directory, retention days (default 14), env file (`.env.prod`) and Compose file |

## Frontend build-time configuration

The frontend reads only `VITE_API_BASE` (default `/api/v1`) at build time.
Never put server secrets in `VITE_*` variables; everything prefixed `VITE_` is
embedded in the browser bundle. The default `/api/v1` works with the nginx
edge and Vite dev proxy. See [Frontend](frontend.md#build-dev-server-and-configuration).

## Security notes

- Do not read, log or commit real `.env`/`.env.prod` files or secrets. Example
  files contain placeholders only.
- In production set `ENVIRONMENT=production`, strong unique secrets, valid
  Fernet key, HTTPS/TLS certificates, `COOKIE_SECURE=true`,
  `TRUST_PROXY_HEADERS=true` behind nginx, and `RATE_LIMIT_FAIL_CLOSED=true`.
- Enable `PASSWORD_BREACH_CHECK_ENABLED=true` for public deployments.
- `SCRAPER_ALLOW_PRIVATE_NETWORKS=true` is strictly a local-testing escape
  hatch; leave it false in production and add egress firewall rules around the
  scraper for multi-tenant use.
- Never run production with the example database/broker/Redis passwords; the
  production stack omits published DB/Redis/RabbitMQ ports but still requires
  strong passwords.
