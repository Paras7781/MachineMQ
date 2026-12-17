# MachinaIQ Database Verification Report

**Date:** 2026-12-17  
**Target Production Platform:** Neon Free PostgreSQL (`Project: MachinaIQ`, `Branch: production`, `Database: neondb`, `AWS Singapore`)  
**Live Host:** `https://machinemq.onrender.com` (`commit 28a350e`)

## 1. Migration & Live Neon Schema Verification
- **Alembic Migration Chain (`backend/alembic/versions/`):** `ee379cfc878a` -> `901ab4e2fe02` -> `ca93751823b7`.
- **Live Neon Connectivity Verified:** `GET /api/ready` returned HTTP `200 {"status":"ready","database":"connected"}` (`160.0 ms`).
- **Live Neon Read/Write Persistence Verified (`28a350e`):**
  - Auto-scheduled `JOB-001..003` (`DailyMachineAllocation` + `JobScheduleSegment` rows persisted cleanly in Neon).
  - Created & executed `CNC-QA` (`id=4`) + `JOB-QA-100` (`id=4`, `id=6`) + `URG-QA-15` (`id=5`, `id=7`) + overlapping downtimes (`id=1..3`), verifying cross-browser reload persistence and report `content_bytes` storage (`15,046 B` `.xlsx` served live).
- **Schema Integrity & Constraints Verified (`backend/tests/test_free_tier_and_db_audit.py`):** Unique `machine_code`, partial unique active session constraint, `IntegrityError` rollback cleanliness, and `postgres://` -> `postgresql+psycopg://` pooling config (`pool_size=5, max_overflow=5, pool_pre_ping=True, pool_recycle=300`).

## 2. Persistence & Ephemeral Container Recovery
- **Ephemeral Render Disk Recovery:** Verified in pytest (`test_ephemeral_disk_report_recovery_and_interrupted_worker_resume`) and live Render `/reports/download/latest` (`15,046 B` Excel, Flattened CSV, Utilization CSV).
- **Worker Wake Recovery:** `recover_interrupted_report_jobs()` re-queues interrupted jobs cleanly after restart.

## 3. Remaining Database Verification Item
- **Live Neon `pg_dump` / `pg_restore` Drill:** **NOT VERIFIED / BLOCKED locally** (`pg_dump`/`pg_restore` binaries unavailable on local host). Must be executed against a separate Neon branch before full production sign-off.
- **Neon Inventory & Cleanup SQL:** Documented in Section I of [FINAL_QA_REPORT.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/FINAL_QA_REPORT.md).
