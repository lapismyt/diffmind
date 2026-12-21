#!/usr/bin/env bash
# Dump the PostgreSQL database from the production Compose stack.
#
# Usage:
#   ./deploy/backup.sh
# Environment overrides:
#   COMPOSE_ENV_FILE=.env.prod  COMPOSE_FILE=deploy/docker-compose.prod.yml
#   BACKUP_DIR=./backups        BACKUP_KEEP_DAYS=14
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_ENV_FILE="${COMPOSE_ENV_FILE:-${REPO_ROOT}/.env.prod}"
COMPOSE_FILE="${COMPOSE_FILE:-${SCRIPT_DIR}/docker-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-${REPO_ROOT}/backups}"
BACKUP_KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
TARGET="${BACKUP_DIR}/diffmind-${STAMP}.dump"
TEMP="${TARGET}.partial"

if [[ ! -f "${COMPOSE_ENV_FILE}" ]]; then
  echo "Missing ${COMPOSE_ENV_FILE}; copy .env.example to .env.prod and fill in secrets." >&2
  exit 1
fi
mkdir -p "${BACKUP_DIR}"
cleanup() { rm -f "${TEMP}"; }
trap cleanup EXIT

docker compose --env-file "${COMPOSE_ENV_FILE}" -f "${COMPOSE_FILE}" \
  exec -T postgres pg_dump -U diffmind -d diffmind -Fc > "${TEMP}"
mv "${TEMP}" "${TARGET}"
chmod 600 "${TARGET}"
echo "Backup written to ${TARGET} ($(du -h "${TARGET}" | cut -f1))"

if [[ "${BACKUP_KEEP_DAYS}" =~ ^[0-9]+$ ]] && (( BACKUP_KEEP_DAYS > 0 )); then
  find "${BACKUP_DIR}" -maxdepth 1 -name 'diffmind-*.dump' -type f \
    -mtime "+${BACKUP_KEEP_DAYS}" -delete
fi
