#!/usr/bin/env bash
set -euo pipefail

# MachinaIQ Verified Restore Script (Linux / Ubuntu Server)
# Usage: ./scripts/restore.sh ./storage/backups/<timestamp_dir>

if [ $# -lt 1 ]; then
  echo "Usage: $0 <backup_directory>"
  exit 1
fi

BACKUP_DIR="$1"
CONTAINER_NAME="${POSTGRES_CONTAINER:-machinaiq-prod-db}"
POSTGRES_DB="${POSTGRES_DB:-machinaiq}"
POSTGRES_USER="${POSTGRES_USER:-machinaiq}"

DB_DUMP="$(find "${BACKUP_DIR}" -maxdepth 1 -name '*.dump' | head -n 1)"
REPORTS_TAR="$(find "${BACKUP_DIR}" -maxdepth 1 -name 'reports_templates_*.tar.gz' | head -n 1)"

if [ -z "${DB_DUMP}" ]; then
  echo "Error: No .dump file found in ${BACKUP_DIR}"
  exit 1
fi

echo "[MachinaIQ Restore] Verifying checksums..."
(cd "${BACKUP_DIR}" && sha256sum -c SHA256SUMS.txt)

echo "[MachinaIQ Restore] Verifying dump readability..."
docker exec -i "${CONTAINER_NAME}" pg_restore --list < "${DB_DUMP}" > /dev/null

echo "[MachinaIQ Restore] Restoring database ${POSTGRES_DB}..."
docker exec -i "${CONTAINER_NAME}" pg_restore -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" --clean --if-exists < "${DB_DUMP}"

if [ -n "${REPORTS_TAR}" ]; then
  echo "[MachinaIQ Restore] Restoring reports & templates..."
  tar -xzf "${REPORTS_TAR}" -C ./storage
fi

echo "[MachinaIQ Restore] Restore completed successfully."

