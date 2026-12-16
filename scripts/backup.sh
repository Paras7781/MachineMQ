#!/usr/bin/env bash
set -euo pipefail

# MachinaIQ Verified Backup Script (Linux / Ubuntu Server)
# Backs up PostgreSQL (custom format), generated reports, and sanitized config metadata.

BACKUP_ROOT="${BACKUP_ROOT:-./storage/backups}"
CONTAINER_NAME="${POSTGRES_CONTAINER:-machinaiq-prod-db}"
POSTGRES_DB="${POSTGRES_DB:-machinaiq}"
POSTGRES_USER="${POSTGRES_USER:-machinaiq}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"

TS="$(date -u +%Y%m%d_%H%M%S)"
OUT_DIR="${BACKUP_ROOT}/${TS}"
mkdir -p "${OUT_DIR}"

echo "[MachinaIQ Backup] Starting backup ${TS}..."

# 1. PostgreSQL dump
DB_DUMP="${OUT_DIR}/machinaiq_${TS}.dump"
docker exec -i "${CONTAINER_NAME}" pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc > "${DB_DUMP}"

# 2. Verify PostgreSQL dump integrity
docker exec -i "${CONTAINER_NAME}" pg_restore --list < "${DB_DUMP}" > /dev/null
echo "[MachinaIQ Backup] PostgreSQL dump verified successfully."

# 3. Reports & templates archive
REPORTS_TAR="${OUT_DIR}/reports_templates_${TS}.tar.gz"
tar -czf "${REPORTS_TAR}" -C ./storage reports templates
tar -tzf "${REPORTS_TAR}" > /dev/null
echo "[MachinaIQ Backup] Reports archive verified successfully."

# 4. Sanitized configuration backup (exclude secrets)
if [ -f .env ]; then
  grep -v -E '^(SECRET_KEY|POSTGRES_PASSWORD)=' .env > "${OUT_DIR}/env.sanitized.txt" || true
fi

# 5. Checksums
(cd "${OUT_DIR}" && sha256sum * > SHA256SUMS.txt)

# 6. Retention pruning
find "${BACKUP_ROOT}" -mindepth 1 -maxdepth 1 -type d -mtime +"${RETENTION_DAYS}" -exec rm -rf {} +

echo "[MachinaIQ Backup] Completed and verified at ${OUT_DIR}"
echo "[MachinaIQ Backup] IMPORTANT: Copy ${OUT_DIR} to an off-server NAS/external drive."

