# Backup and Disaster Recovery Guide

## 1. Automated & Manual Backups
MachinaIQ backs up:
1. **PostgreSQL database** (`pg_dump -Fc` custom binary format)
2. **Generated reports & active templates** (`storage/reports/`, `storage/templates/`)
3. **Sanitized configuration** (`.env` with `SECRET_KEY` and `POSTGRES_PASSWORD` stripped)
4. **SHA-256 verification checksums** (`SHA256SUMS.txt`)

Every backup script automatically runs `pg_restore --list` and archive listing checks so an unreadable dump is never reported as valid.

### Linux
```bash
./scripts/backup.sh
```
### Windows PowerShell
```powershell
.\scripts\backup.ps1
```
Default retention is `30` days (`BACKUP_RETENTION_DAYS=30`). **Always replicate the timestamped backup folder to an external NAS or off-server drive.**

## 2. Recovery Procedures
### Scenario A: Database Corruption or Accidental Data Loss
1. Stop backend to pause writes: `docker compose -f docker-compose.prod.yml stop backend`
2. Run verified restore:
   - Linux: `./scripts/restore.sh ./storage/backups/<timestamp>`
   - Windows: `.\scripts\restore.ps1 -BackupDir .\storage\backups\<timestamp>`
3. Restart backend: `docker compose -f docker-compose.prod.yml start backend`

### Scenario B: Complete Server Hardware Failure
1. Provision a new Linux/Windows server with Docker.
2. Restore the MachinaIQ repository, `.env`, and latest off-server backup directory.
3. Start PostgreSQL: `docker compose -f docker-compose.prod.yml up -d postgres`
4. Run `restore.sh` / `restore.ps1`, then bring up all containers: `docker compose -f docker-compose.prod.yml up -d`

### Scenario C: Application Upgrade or Migration Failure
1. Stop backend (`docker compose -f docker-compose.prod.yml stop backend`).
2. Restore the pre-upgrade database dump taken immediately before upgrading.
3. Roll back to the previous Docker image tag / Git commit and restart.

