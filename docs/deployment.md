# Deployment

DiffMind ships two Docker Compose stacks under `deploy/`:

- `deploy/docker-compose.dev.yml` — local development stack with published
  infrastructure ports, hot build, Adminer and optional Mailpit/observability
  profiles.
- `deploy/docker-compose.prod.yml` — hardened single-host stack with TLS edge
  nginx, no published database/broker ports and no Adminer/Mailpit/monitoring.

Both build `services/diffmind_api/Dockerfile` into one Python image
(`diffmind-python:<IMAGE_TAG>`) shared by `api`, `worker`, `scheduler` and `bot`,
plus `diffmind-scraper` and `diffmind-frontend` images. The API image installs the
Python 3.15 uv workspace (`uv sync --frozen --no-dev --all-packages`) and uses
Granian with uvloop; the scraper runtime image runs as an unprivileged user
(uid 10001). Details are in the Dockerfiles.

See also: [Configuration](configuration.md), [Operations](operations.md),
[Security — hardening](security.md#production-hardening-checklist),
[Development](development.md).

## Development stack

```bash
cp .env.example .env
# edit .env: set JWT_SECRET, INTERNAL_TOKEN, TOTP_ENCRYPTION_KEY and optionally TELEGRAM_BOT_TOKEN / LLM_*
docker compose --env-file .env -f deploy/docker-compose.dev.yml up --build
```

Compose project name: `diffmind`. Services:

| Service | Image / build | Published ports | Notes |
| --- | --- | --- | --- |
| `nginx` | `nginx:1.29-alpine` | `8080:80` | Edge proxy: `/api/v1/` → `api:8000`, `/` → `frontend:80`; security headers; depends on api+frontend |
| `api` | `diffmind-python` | `8000:8000` | `alembic upgrade head` then Granian (`diffmind_api.main:app`, uvloop); healthcheck `GET /ready` |
| `worker` | `diffmind-python` | internal `9100` (expose) | taskiq `diffmind_worker.broker:broker diffmind_worker.tasks --workers 1` |
| `scheduler` | `diffmind-python` | internal `9101` (expose) | `python -m diffmind_worker.scheduler` |
| `bot` | `diffmind-python` | none | `python -m diffmind_tg_bot`; idle if no token |
| `scraper` | `services/scraper/Dockerfile` | internal `8001` (expose) | read-only rootfs, tmpfs `/tmp` 2 GB, `shm_size` 1 GB, cap_drop ALL, `no-new-privileges`, limits |
| `frontend` | `frontend/Dockerfile` | internal 80 | static SPA served by nginx |
| `postgres` | `pgvector/pgvector:pg18` | `5432:5432` | user/password/db `diffmind`, volume `pg_data` |
| `redis` | `redis:8-alpine` | `6379:6379` | AOF enabled, volume `redis_data` |
| `rabbitmq` | `rabbitmq:4-management-alpine` | `5672:5672`, `15672:15672` | user/pass `diffmind`, volume `rabbitmq_data` |
| `adminer` | `adminer:5` | `8081:8080` | preconfigured for the `postgres` host |
| `mailpit` | `axllent/mailpit:latest` | `8025:8025`, `1025:1025` | profile `mail` only; SMTP catcher + web UI |
| `prometheus` | `prom/prometheus:latest` | `9090:9090` | profile `observability`; mounts configs, writes metrics token file |
| `grafana` | `grafana/grafana:latest` | `3000:3000` | profile `observability`; admin/admin, provisioning and dashboards mounted |

Volumes: `pg_data`, `redis_data`, `rabbitmq_data`, `prometheus_data`,
`grafana_data`. The Python services share a YAML anchor (`x-python-common`)
that sets defaults for every env var from the root `.env` (loaded with
`required: false`), overriding the infrastructure URLs to the Compose service
names (`postgres`, `redis`, `rabbitmq`, `scraper`, `api`). `TRUST_PROXY_HEADERS`,
`COOKIE_SECURE`, `METRICS_*`, `CORS_ORIGINS` defaults are development-friendly
(see `.env.example` and [Configuration](configuration.md)).

Profiles:

```bash
# Mailpit (SMTP local testing); set SMTP_HOST=mailpit SMTP_PORT=1025 SMTP_STARTTLS=false
docker compose --env-file .env -f deploy/docker-compose.dev.yml --profile mail up -d --build

# Prometheus + Grafana
docker compose --env-file .env -f deploy/docker-compose.dev.yml --profile observability up -d
```

Useful dev URLs: web http://localhost:8080, API docs http://localhost:8000/docs,
API health http://localhost:8000/health, API readiness
http://localhost:8000/ready, RabbitMQ management http://localhost:15672
(`diffmind`/`diffmind`), Adminer http://localhost:8081, Mailpit
http://localhost:8025, Prometheus http://localhost:9090, Grafana
http://localhost:3000 (`admin`/`admin`). API `/metrics` is served on the API
port but requires `Authorization: Bearer <METRICS_TOKEN>`; worker/scheduler
metrics remain internal (`worker:9100`, `scheduler:9101`).

The dev stack publishes database, Redis and RabbitMQ ports for local tools and
tests; do not expose it to untrusted networks.

## Production stack

```bash
cp .env.prod.example .env.prod
# edit .env.prod: replace every placeholder secret; set FRONTEND_URL, CORS_ORIGINS,
# TLS_CERTS_DIR and optional Telegram/AI/SMTP settings
# put fullchain.pem and privkey.pem for the hostname into TLS_CERTS_DIR
docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml up -d --build
```

Compose project name: `diffmind-prod`. Topology:

- **`nginx`** (only published service) listens on `${HTTP_PORT:-80}` (redirects
  all requests to HTTPS `301`) and `${HTTPS_PORT:-443}` with TLS 1.2/1.3,
  HTTP/2, HSTS, the shared security headers, `client_max_body_size 20m` and
  read/send timeouts of 300 s. `/api/v1/` proxies to `api:8000` and strips the
  prefix; `/` proxies to `frontend:80`. Certificates are mounted read-only from
  `${TLS_CERTS_DIR:-./certs}` to `/etc/nginx/certs` and must be named
  `fullchain.pem` and `privkey.pem`.
- **`api`** runs `alembic upgrade head` then Granian; depends on healthy
  postgres, redis, rabbitmq and started scraper; healthcheck `GET /ready` every
  10 s (20 s start period).
- **`worker`**, **`scheduler`**, **`bot`** are the same Python image with the
  same commands as development. Worker and scheduler do not expose metrics
  outside the Compose network in production (their metrics ports are not
  published). `worker` and `scheduler` depend on a healthy API (so migrations
  finish first); `bot` also depends on API health.
- **`scraper`** is read-only, non-root (uid 10001), drops all capabilities,
  `no-new-privileges`, tmpfs `/tmp` 2 GB, shared memory 1 GB, and
  `SCRAPER_ALLOW_PRIVATE_NETWORKS=false` is hard-coded.
- **`frontend`** only serves static files on the internal network.
- **`postgres`**, **`redis`**, **`rabbitmq`** have **no host ports**.
  Redis requires `REDIS_PASSWORD` (`--requirepass`) and healthchecks use it;
  RabbitMQ uses `RABBITMQ_PASSWORD`; Postgres uses `POSTGRES_PASSWORD`.

Environment wiring: all Python services load `.env.prod` (`required: true`) and
the `x-python-common` anchor overrides connection strings with the secrets:

- `DATABASE_URL=postgresql+asyncpg://diffmind:${POSTGRES_PASSWORD}@postgres:5432/diffmind`
- `RABBITMQ_URL=amqp://diffmind:${RABBITMQ_PASSWORD}@rabbitmq:5672//`
- `REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379/0`
- `ENVIRONMENT=production` (default), `TRUST_PROXY_HEADERS=true`,
  `COOKIE_SECURE=true`

Compose `${VAR:?message}` expressions fail fast when required secrets are
missing. The API production validator additionally requires unique non-placeholder
secrets (`JWT_SECRET` ≥ 32 chars, `INTERNAL_TOKEN` ≥ 24 chars, valid Fernet
`TOTP_ENCRYPTION_KEY`), `COOKIE_SECURE=true` and `RATE_LIMIT_FAIL_CLOSED=true`
(see [Configuration — production validation](configuration.md#production-validation-rules)).

Resource limits in production: api 512 MB / 1 CPU, worker 512 MB / 1 CPU,
scheduler and bot 256 MB / 0.5 CPU each, scraper 2 GB / 2 CPUs / 512 PIDs,
frontend and nginx 128 MB, postgres 1 GB, redis 256 MB, rabbitmq 512 MB.
Volumes: `pg_data`, `redis_data`, `rabbitmq_data`. Set `IMAGE_TAG` to tag
built images for a release.

Because the edge strips `/api/v1`, health from the host is
`https://<host>/api/v1/health` and readiness `https://<host>/api/v1/ready`
(nginx proxies `/api/v1/...` to the API root, where `/ready` lives).

### Production checklist

- Copy `.env.prod.example` → `.env.prod`; never commit it. Generate URL-safe
  secrets (e.g. `openssl rand -hex 32`) because passwords are embedded in URLs.
- Keep `TOTP_ENCRYPTION_KEY` stable and backed up: rotating it makes existing
  2FA secrets undecryptable. Generate with
  `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
- Put valid certificates for the public hostname in `TLS_CERTS_DIR`; open
  `HTTP_PORT`/`HTTPS_PORT` (or map 80/443) in the host firewall.
- Set `FRONTEND_URL` and `CORS_ORIGINS` to the public HTTPS origin.
- Configure `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` and (optionally)
  `LLM_*`/`EMBEDDING_*`; configure SMTP if enabling email verification/reset.
- Consider `PASSWORD_BREACH_CHECK_ENABLED=true`, monitoring, and egress
  restrictions for the scraper.
- Back up `pg_data`/dumps, `.env.prod` and certificates off-host; test restores.

## Backup and restore

`deploy/backup.sh` dumps PostgreSQL from the production stack using
`docker compose exec -T postgres pg_dump -U diffmind -d diffmind -Fc` (custom
format). It writes to a `.partial` file and renames atomically, sets mode
`0600`, prints the size, and deletes `diffmind-*.dump` files older than
`BACKUP_KEEP_DAYS` (default 14, disabled if non-numeric or 0).

Environment overrides: `COMPOSE_ENV_FILE` (default `<repo>/.env.prod`),
`COMPOSE_FILE` (default `deploy/docker-compose.prod.yml`), `BACKUP_DIR`
(default `<repo>/backups`), `BACKUP_KEEP_DAYS`.

```bash
./deploy/backup.sh
# cron example: 15 3 * * * cd /srv/diffmind && ./deploy/backup.sh >> backups/backup.log 2>&1
```

Restore into a running stack (this replaces objects in the target database;
stop the API/worker/scheduler first or accept writes during restore):

```bash
docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml exec -T postgres \
  pg_restore -U diffmind -d diffmind --clean --if-exists --no-owner < backups/<file>.dump
```

Also back up Redis/RabbitMQ volumes if you need queued/locked state, though all
durable domain state and outbox rows live in PostgreSQL and are rebuilt by the
scheduler. Test restores regularly and copy backups off-host.

## Upgrades and rollbacks

- **Application upgrade**: update code/images and run
  `docker compose --env-file .env.prod -f deploy/docker-compose.prod.yml up -d --build`.
  The API container runs `alembic upgrade head` before Granian starts; worker,
  scheduler and bot wait for API health, so migrations finish first.
- **Zero-downtime**: not built in; the single API/nginx instance is briefly
  restarted. For multi-replica deployments run migrations as a separate step
  before rolling services, and use an external load balancer/registry.
- **Rollback**: redeploy the previous `IMAGE_TAG`. Migrations are reversible
  individually (`alembic downgrade -1`), but the API does not downgrade
  automatically; plan a matching downgrade before rolling back across a schema
  change. Back up before upgrading.
- **Secret changes**: JWT secret rotation invalidates existing access tokens
  (refresh cookies still work until rotated); changing `INTERNAL_TOKEN` requires
  restarting API and bot together; changing database/Redis/RabbitMQ passwords
  requires updating the services and the persisted broker/DB credentials; never
  rotate `TOTP_ENCRYPTION_KEY` without re-enrolling users.

## Scaling notes

- The API and worker are stateless (all secrets/settings via env; uploads
  none); multiple worker replicas are supported because Redis locks, row locks
  and unique constraints make tasks idempotent. The scheduler is designed for a
  single instance per database (`FOR UPDATE SKIP LOCKED` claims protect against
  duplicates, but running more adds contention with no benefit).
- The scraper launches one Chromium per check; raise its memory/CPU limit or
  add replicas/queue workers for higher check throughput. Do not publish its
  port.
- PostgreSQL with pgvector is the only stateful service that needs backups;
  Redis holds rate-limit counters, locks and optional AOF data.
