#!/usr/bin/env bash
set -euo pipefail

# MachinaIQ Verified Backup Script (Neon PostgreSQL / Docker PostgreSQL)
# Set DATABASE_URL (postgresql://...) for cloud Neon backups, or POSTGRES_CONTAINER for Docker.

BACKUP_ROOT="${BACKUP_ROOT:-./storage/backups}"
CONTAINER_NAME="${POSTGRES_CONTAINER:-machinaiq-dev-db}"
POSTGRES_DB="${POSTGRES_DB:-machinaiq}"
POSTGRES_USER="${POSTGRES_USER:-machinaiq}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"

TS="$(date -u +%Y%m%d_%H%M%S)"
OUT_DIR="${BACKUP_ROOT}/${TS}"
mkdir -p "${OUT_DIR}"

echo "[MachinaIQ Backup] Starting backup ${TS}..."

DB_DUMP="${OUT_DIR}/machinaiq_${TS}.dump"
if [ -n "${DATABASE_URL:-}" ]; then
  CLEAN_URL="${DATABASE_URL/postgresql+psycopg:\/\//postgresql:\/\/}"
  pg_dump "${CLEAN_URL}" -Fc --no-owner --no-acl -f "${DB_DUMP}"
  pg_restore --list "${DB_DUMP}" > /dev/null
else
  docker exec -i "${CONTAINER_NAME}" pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc > "${DB_DUMP}"
  docker exec -i "${CONTAINER_NAME}" pg_restore --list < "${DB_DUMP}" > /dev/null
fi
echo "[MachinaIQ Backup] PostgreSQL dump verified successfully."

REPORTS_TAR="${OUT_DIR}/reports_templates_${TS}.tar.gz"
if [ -d ./storage/reports ] && [ -d ./storage/templates ]; then
  tar -czf "${REPORTS_TAR}" -C ./storage reports templates
  tar -tzf "${REPORTS_TAR}" > /dev/null
  echo "[MachinaIQ Backup] Reports archive verified successfully."
fi

if [ -f .env ]; then
  grep -v -E '^(SECRET_KEY|POSTGRES_PASSWORD|DATABASE_URL)=' .env > "${OUT_DIR}/env.sanitized.txt" || true
fi

(cd "${OUT_DIR}" && sha256sum * > SHA256SUMS.txt)
find "${BACKUP_ROOT}" -mindepth 1 -maxdepth 1 -type d -mtime +"${RETENTION_DAYS}" -exec rm -rf {} +

echo "[MachinaIQ Backup] Completed and verified at ${OUT_DIR}"
echo "[MachinaIQ Backup] Store ${OUT_DIR} in an external encrypted location outside Render."
