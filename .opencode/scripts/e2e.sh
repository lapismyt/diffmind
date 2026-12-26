#!/usr/bin/env bash
# Run DiffMind Playwright E2E against an isolated Compose project with Mailpit.
# Extra arguments are forwarded to `playwright test` (e.g. e2e/ux.spec.ts).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

PROJECT_NAME="${E2E_PROJECT_NAME:-diffmind-e2e}"
COMPOSE_FILE="deploy/docker-compose.dev.yml"
ENV_FILE=".env.example"
E2E_SPECS=("$@")

if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  echo "ERROR: Docker daemon is not available; cannot run E2E." >&2
  exit 1
fi
if ! command -v npm >/dev/null 2>&1; then
  echo "ERROR: npm is not available; cannot run E2E." >&2
  exit 1
fi

COMPOSE=(
  docker compose
  -p "$PROJECT_NAME"
  --env-file "$ENV_FILE"
  -f "$COMPOSE_FILE"
  --profile mail
)

cleanup() {
  echo "Stopping isolated Compose project '$PROJECT_NAME'..."
  "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

# Mirror the E2E environment from .github/workflows/ci.yml without touching
# the user's .env. Compose interpolates these into the service environment.
export EMAIL_VERIFICATION_ENABLED=true
export PASSWORD_RESET_ENABLED=true
export SMTP_HOST=mailpit
export SMTP_PORT=1025
export SMTP_FROM_EMAIL=noreply@diffmind.local
export SMTP_FROM_NAME=DiffMind
export SMTP_STARTTLS=false
export SMTP_SSL=false
export JWT_SECRET=ci-jwt-secret-at-least-32-bytes-long
export INTERNAL_TOKEN=ci-internal-token
export METRICS_TOKEN=ci-metrics-token
export RATE_LIMIT_REGISTER_PER_IP_PER_HOUR=100
export RATE_LIMIT_LOGIN_PER_IP_PER_MINUTE=100
export RATE_LIMIT_LOGIN_PER_EMAIL_PER_MINUTE=100
export RATE_LIMIT_EMAIL_PER_IP_PER_HOUR=100
export RATE_LIMIT_REFRESH_PER_IP_PER_MINUTE=1000
export RATE_LIMIT_PASSWORD_RESET_PER_IP_PER_MINUTE=100
export E2E_BASE_URL=http://localhost:8080
export MAILPIT_URL=http://localhost:8025

echo "Starting isolated Compose stack (project: $PROJECT_NAME, profile: mail)..."
"${COMPOSE[@]}" up -d --build

echo "Waiting for API readiness and frontend..."
ready=0
for _ in $(seq 1 60); do
  if curl -fsS http://localhost:8000/ready >/dev/null 2>&1 \
    && curl -fsS http://localhost:8080 >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 5
done
if [ "$ready" != "1" ]; then
  echo "ERROR: Compose stack did not become ready; recent logs:" >&2
  "${COMPOSE[@]}" logs --tail=200 >&2 || true
  exit 1
fi

cd frontend
if [ ! -d node_modules ]; then
  npm ci
fi
if [ "${E2E_INSTALL_BROWSER:-1}" = "1" ]; then
  npx playwright install chromium
fi

echo "Running Playwright E2E..."
if [ "${#E2E_SPECS[@]}" -gt 0 ]; then
  npm run e2e -- "${E2E_SPECS[@]}"
else
  npm run e2e
fi
