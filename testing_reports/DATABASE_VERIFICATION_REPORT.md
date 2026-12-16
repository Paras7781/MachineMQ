# MachinaIQ Database Verification Report

**Date:** 2026-12-16
**Target Production Platform:** Neon Free PostgreSQL (`Project: MachinaIQ`, `Branch: production`, `Database: neondb`, `AWS Singapore`)

## 1. Migration & Schema Audit
- **Alembic Migration Chain (`backend/alembic/versions/`):**
  1. `ee379cfc878a_initial_schema.py`
  2. `901ab4e2fe02_add_session_elapsed_seconds.py`
  3. `ca93751823b7_add_report_content_bytes.py` (adds `generated_reports.content_bytes` `LargeBinary` column for durable report persistence across ephemeral Render container restarts).
- **Schema Integrity Verified (`test_db_schema_constraints_indexes_and_rollback`):**
  - Confirmed core tables exist (`companies`, `machines`, `machine_categories`, `tool_jobs`, `daily_machine_allocations`, `job_execution_sessions`, `job_interruptions`, `job_status_history`, `job_progress_entries`, `shifts`, `holidays`, `capacity_exceptions`, `machine_downtime`, `report_generation_jobs`, `generated_reports`, `audit_logs`, `application_settings`).
  - Historical `users`/`roles`/`permissions` table definitions remain intact in schema metadata so existing foreign-key references (`audit_logs`, `job_execution_sessions`, etc.) never break.
  - Verified unique constraint enforcement (`machine_code`) triggers `IntegrityError` and rolls back cleanly without orphan state.
  - Configured `backend/app/alembic/env.py` percent escaping and `backend/app/core/config.py` `postgres://` / `postgresql://` -> `postgresql+psycopg://` normalization, plus PostgreSQL pool sizing (`pool_size=5, max_overflow=5, pool_pre_ping=True, pool_recycle=300`) in `backend/app/core/database.py`.

## 2. Persistence & Ephemeral Container Recovery Verified (SQLite Harness)
- **Ephemeral Disk Wipe Recovery (`test_ephemeral_disk_report_recovery_and_interrupted_worker_resume`):** Deleted generated `.xlsx` and history files from disk and confirmed `/api/v1/reports/download/latest` and `/reports/download/{id}` serve identical verified bytes from `generated_reports.content_bytes`.
- **Worker Wake Recovery:** Confirmed `recover_interrupted_report_jobs()` re-queues interrupted `RUNNING` jobs to `PENDING` on startup and completes regeneration automatically.
- **Browser & Backend Restart Persistence:** Both headless E2E and visible Chrome demo confirmed machines, jobs, live timers, pause/urgent/resume progress, and net capacity survive browser reload, session close/reopen, and backend restart.

## 3. Clean Empty Database State Verification
- All disposable automated/demo SQLite files were removed.
- Fresh database startup (`alembic upgrade head` + `ensure_system_baseline`) creates only `Company(code='DEFAULT')` and `7` `ApplicationSetting` rows: `0` machines, `0` jobs, `0` allocations, `0` execution sessions, `0` breakdowns, `0` reports, `0` users.

## 4. PostgreSQL / Neon Checks Currently BLOCKED Locally
Because `psql`, `pg_dump`, `pg_restore`, and `docker` are not installed on this Windows host and Neon credentials were intentionally kept outside the workspace:
- **Live Neon `alembic upgrade head` against `neondb`:** BLOCKED (runs automatically at first Render deploy startup `CMD`).
- **Live PostgreSQL multi-user `FOR UPDATE` row-locking concurrency test:** BLOCKED locally (verified against SQLite `_lock_machine` path; PostgreSQL `SELECT ... FOR UPDATE` syntax requires live PostgreSQL verification).
- **Live `pg_dump` -> `pg_restore` drill:** BLOCKED locally (scripts `scripts/backup.sh`, `scripts/restore.sh`, `scripts/backup.ps1`, `scripts/restore.ps1` updated for `DATABASE_URL` and ready to execute once PostgreSQL tools + Neon URL are present).
