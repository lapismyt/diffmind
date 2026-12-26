#!/usr/bin/env bash
# Change-aware verification for DiffMind. Run from anywhere; paths are resolved
# relative to the repository root.
set -uo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

usage() {
  cat <<'EOF'
Usage: ./.opencode/scripts/verify.sh [options]

Without area flags, changed files are detected from git (including untracked
files) and only the relevant checks run.

Options:
  --all              Run backend, rust, frontend and Compose checks
  --backend          Python ruff lint/format, ty, migrations + pytest
  --rust             Rust fmt, clippy and tests
  --frontend         Frontend production build (tsc + vite)
  --compose          Validate the dev Docker Compose configuration
  --e2e              Run Playwright E2E via .opencode/scripts/e2e.sh
  --audit            Also run dependency audits (pip-audit, cargo audit, npm audit)
  --skip-tests       Skip Alembic/pytest checks for backend
  --require-tests    Fail instead of SKIP when PostgreSQL/Redis are unreachable
  -h, --help         Show this help

Exit status is 0 only when every executed check passes.
EOF
}

ALL=0
EXPLICIT=0
RUN_BACKEND=0
RUN_RUST=0
RUN_FRONTEND=0
RUN_COMPOSE=0
RUN_E2E=0
RUN_AUDIT=0
RUN_TESTS=1
REQUIRE_TESTS=0
MIGRATION_ROUNDTRIP=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --all)
      ALL=1
      EXPLICIT=1
      RUN_BACKEND=1
      RUN_RUST=1
      RUN_FRONTEND=1
      RUN_COMPOSE=1
      MIGRATION_ROUNDTRIP=1
      ;;
    --backend) RUN_BACKEND=1; EXPLICIT=1 ;;
    --rust) RUN_RUST=1; EXPLICIT=1 ;;
    --frontend) RUN_FRONTEND=1; EXPLICIT=1 ;;
    --compose) RUN_COMPOSE=1; EXPLICIT=1 ;;
    --e2e) RUN_E2E=1; EXPLICIT=1 ;;
    --audit) RUN_AUDIT=1 ;;
    --skip-tests) RUN_TESTS=0 ;;
    --require-tests) REQUIRE_TESTS=1 ;;
    -h|--help) usage; exit 0 ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

if [ "$EXPLICIT" -eq 0 ]; then
  changed="$({
    git diff --name-only HEAD 2>/dev/null || true
    git ls-files --others --exclude-standard
  } | sort -u)"

  if [ -z "$changed" ]; then
    echo "No changed files detected. Use --help to force areas (e.g. --all)."
    exit 0
  fi

  while IFS= read -r path; do
    case "$path" in
      packages/*|services/diffmind_api/*|services/diffmind_worker/*|services/diffmind_tg_bot/*|migrations/*|tests/*|pyproject.toml|uv.lock|alembic.ini)
        RUN_BACKEND=1
        ;;
      services/scraper/*)
        RUN_RUST=1
        ;;
      frontend/*)
        RUN_FRONTEND=1
        ;;
      deploy/*|.env.example|.env.prod.example)
        RUN_COMPOSE=1
        ;;
    esac
    case "$path" in
      migrations/*|packages/diffmind_core/src/diffmind_core/db/models.py)
        MIGRATION_ROUNDTRIP=1
        ;;
    esac
  done <<< "$changed"

  if [ "$RUN_BACKEND" -eq 0 ] && [ "$RUN_RUST" -eq 0 ] && [ "$RUN_FRONTEND" -eq 0 ] && [ "$RUN_COMPOSE" -eq 0 ]; then
    echo "Changed files do not map to code areas:"
    echo "$changed" | sed 's/^/  /'
    echo "If this is docs/workflow-only, no runtime checks are required. Use --all to force checks."
    exit 0
  fi
  echo "Auto-detected changed files:"
  echo "$changed" | sed 's/^/  /'
fi

export DATABASE_URL="${DATABASE_URL:-postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind}"
export RABBITMQ_URL="${RABBITMQ_URL:-amqp://diffmind:diffmind@localhost:5672//}"
export REDIS_URL="${REDIS_URL:-redis://localhost:6379/0}"

FAILED=0
SKIPPED=()

run_step() {
  local name="$1"
  shift
  printf '\n▶ %s\n  $ %s\n' "$name" "$*"
  if "$@"; then
    printf '✔ PASS: %s\n' "$name"
  else
    local status=$?
    printf '✘ FAIL: %s (exit %d)\n' "$name" "$status"
    FAILED=$((FAILED + 1))
  fi
}

skip_step() {
  printf '\n⚠ SKIP: %s — %s\n' "$1" "$2"
  SKIPPED+=("$1 — $2")
}

infra_ok() {
  command -v python3 >/dev/null 2>&1 || return 1
  python3 - <<'PY' >/dev/null 2>&1
import os
import socket
from urllib.parse import urlparse


def check(url: str, default_port: int) -> None:
    parsed = urlparse(url)
    host = parsed.hostname or "localhost"
    port = parsed.port or default_port
    with socket.create_connection((host, port), timeout=1.5):
        pass


check(
    os.environ.get(
        "DATABASE_URL",
        "postgresql+asyncpg://diffmind:diffmind@localhost:5432/diffmind",
    ),
    5432,
)
check(os.environ.get("REDIS_URL", "redis://localhost:6379/0"), 6379)
PY
}

run_backend() {
  if ! command -v uv >/dev/null 2>&1; then
    printf '\n✘ FAIL: uv is not installed\n'
    FAILED=$((FAILED + 1))
    return
  fi

  run_step "Ruff lint" uv run ruff check packages services migrations tests
  run_step "Ruff format check" uv run ruff format --check packages services migrations tests
  run_step "Type check (ty)" uv run ty check packages services migrations tests

  if [ "$RUN_TESTS" -eq 1 ]; then
    if infra_ok; then
      run_step "Alembic upgrade head" uv run alembic upgrade head
      if [ "$MIGRATION_ROUNDTRIP" -eq 1 ]; then
        run_step "Alembic round trip (downgrade -1 / upgrade head)" \
          bash -c 'uv run alembic downgrade -1 && uv run alembic upgrade head'
      fi
      # Run pytest from a neutral cwd so a developer's local .env (read by
      # pydantic-settings) cannot override the deterministic test defaults.
      run_step "Backend integration tests (pytest -q)" \
        bash -c 'mkdir -p /tmp/opencode/diffmind-test-cwd && cd /tmp/opencode/diffmind-test-cwd && uv run --project "$1" pytest "$1/tests" -q' _ "$ROOT_DIR"
    elif [ "$REQUIRE_TESTS" -eq 1 ]; then
      printf '\n✘ FAIL: Backend test infrastructure is not reachable (--require-tests)\n'
      echo "  Start PostgreSQL + Redis: docker compose --env-file .env.example -f deploy/docker-compose.dev.yml up -d postgres redis"
      FAILED=$((FAILED + 1))
    else
      skip_step "Alembic upgrade/round trip" "PostgreSQL/Redis not reachable"
      skip_step "Backend integration tests (pytest -q)" "PostgreSQL/Redis not reachable; start postgres + redis with deploy/docker-compose.dev.yml"
    fi
  else
    skip_step "Alembic + pytest" "--skip-tests was passed"
  fi

  if [ "$RUN_AUDIT" -eq 1 ]; then
    run_step "Python dependency audit (pip-audit)" \
      bash -c 'uv export --frozen --no-emit-workspace -o /tmp/diffmind-requirements.txt && uvx pip-audit -r /tmp/diffmind-requirements.txt'
  fi
}

run_rust() {
  if ! command -v cargo >/dev/null 2>&1; then
    printf '\n✘ FAIL: cargo is not installed\n'
    FAILED=$((FAILED + 1))
    return
  fi

  run_step "Rust fmt" bash -c 'cd services/scraper && cargo fmt --check'
  run_step "Rust clippy" bash -c 'cd services/scraper && cargo clippy --all-targets --locked -- -D warnings'
  run_step "Rust tests" bash -c 'cd services/scraper && cargo test --locked'

  if [ "$RUN_AUDIT" -eq 1 ]; then
    if command -v cargo-audit >/dev/null 2>&1; then
      run_step "Rust dependency audit (cargo audit)" bash -c 'cd services/scraper && cargo audit'
    else
      skip_step "Rust dependency audit (cargo audit)" "cargo-audit is not installed"
    fi
  fi
}

run_frontend() {
  if ! command -v npm >/dev/null 2>&1; then
    printf '\n✘ FAIL: npm is not installed\n'
    FAILED=$((FAILED + 1))
    return
  fi

  if [ ! -d frontend/node_modules ]; then
    run_step "Frontend npm ci" bash -c 'cd frontend && npm ci'
  fi
  run_step "Frontend build (tsc -b && vite build)" bash -c 'cd frontend && npm run build'

  if [ "$RUN_AUDIT" -eq 1 ]; then
    run_step "Frontend dependency audit (npm audit)" bash -c 'cd frontend && npm audit --audit-level=high'
  fi
}

run_compose() {
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    run_step "Compose config (dev)" \
      docker compose --env-file .env.example -f deploy/docker-compose.dev.yml config -q
  else
    skip_step "Compose config (dev)" "Docker daemon not available"
  fi
}

if [ "$RUN_BACKEND" -eq 1 ]; then run_backend; fi
if [ "$RUN_RUST" -eq 1 ]; then run_rust; fi
if [ "$RUN_FRONTEND" -eq 1 ]; then run_frontend; fi
if [ "$RUN_COMPOSE" -eq 1 ]; then run_compose; fi
if [ "$RUN_E2E" -eq 1 ]; then
  run_step "Playwright E2E (isolated Compose stack)" ./.opencode/scripts/e2e.sh
fi

printf '\n=== Verification summary ===\n'
if [ "$FAILED" -eq 0 ]; then
  echo "PASS: all executed checks succeeded."
else
  echo "FAIL: $FAILED check(s) failed."
fi
if [ "${#SKIPPED[@]}" -gt 0 ]; then
  echo "SKIPPED:"
  for item in "${SKIPPED[@]}"; do
    printf '  - %s\n' "$item"
  done
fi

if [ "$FAILED" -eq 0 ]; then
  exit 0
fi
exit 1
