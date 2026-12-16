# MachinaIQ Database Backup & Disaster Recovery Guide

## 1. Free-Tier Architecture Notes (Neon PostgreSQL + Render Free)
- **Single Source of Truth:** All machines, tool jobs, allocations, execution histories, holidays, downtime, settings, audit logs, and generated Excel/CSV binary blobs (`generated_reports.content_bytes`) live in **Neon Free PostgreSQL (`neondb`)**.
- Because Render Free has an ephemeral filesystem (resets on deploy or sleep), backing up Neon PostgreSQL preserves **both** relational production data and generated report files.
- Neon Free also includes built-in Point-in-Time Restore / branching window limits on its free plan; always supplement with off-cloud `.dump` backups for company records.

## 2. Creating a Verified Backup (PostgreSQL `pg_dump`)
Never commit connection strings or `.dump` files to GitHub. Run from a trusted computer with PostgreSQL client tools (`pg_dump`, `pg_restore`) installed:

### Linux / macOS
```bash
export DATABASE_URL="postgresql://<user>:<password>@<neon-host>/neondb?sslmode=require"
./scripts/backup.sh
```

### Windows PowerShell
```powershell
$env:DATABASE_URL = "postgresql://<user>:<password>@<neon-host>/neondb?sslmode=require"
.\scripts\backup.ps1
```

Both scripts:
1. Execute `pg_dump -Fc --no-owner --no-acl` into `./storage/backups/<UTC_TIMESTAMP>/`.
2. Verify dump readability with `pg_restore --list`.
3. Archive local `storage/reports` and `storage/templates` if present.
4. Generate `SHA256SUMS.txt` checksums (stripping secrets if `.env` exists).

Store the resulting timestamped folder on a secure external drive or encrypted cloud backup.

## 3. Restoring into a Separate / Recovery Database
Always test restoration into a **separate Neon branch or staging database** before touching live data:

### Linux / macOS
```bash
export DATABASE_URL="postgresql://<user>:<password>@<target-neon-host>/neondb?sslmode=require"
./scripts/restore.sh ./storage/backups/<UTC_TIMESTAMP>
```

### Windows PowerShell
```powershell
$env:DATABASE_URL = "postgresql://<user>:<password>@<target-neon-host>/neondb?sslmode=require"
.\scripts\restore.ps1 -BackupDir .\storage\backups\<UTC_TIMESTAMP>
```

## 4. Resetting to a Completely Empty Clean Database
1. Back up existing records first using Section 2.
2. On the isolated Neon target branch, run schema cleanup or reset (`alembic downgrade base` or drop/recreate `public` schema after confirmation).
3. Run `alembic upgrade head` inside `backend/`.
4. Start MachinaIQ -> only the `DEFAULT` company record and default `ApplicationSetting` rows are bootstrapped (`0` machines, `0` jobs, `0` allocations, `0` reports).
