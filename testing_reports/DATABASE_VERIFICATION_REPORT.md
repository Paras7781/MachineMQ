# MachinaIQ Database Verification Report

**Date:** 2026-12-17  
**Target Production Platform:** Neon Free PostgreSQL (`Project: MachinaIQ`, `Branch: production`, `Database: neondb`, `AWS Singapore`)  
**Live Host:** `https://machinemq.onrender.com` (`commit acfb0e0`)

## 1. Live Neon PostgreSQL & Persistence Audit
- **Alembic Migration Chain (`backend/alembic/versions/`):** `ee379cfc878a` -> `901ab4e2fe02` -> `ca93751823b7`.
- **Connectivity:** `GET /api/ready` returns HTTP `200 {"status":"ready","database":"connected"}`.
- **Persistence & Ephemeral Disk Recovery After Render Restart:** Immediately following `acfb0e0` deploy restart, `GET /api/v1/reports/download/latest?year=2026&month=12&report_format=XLSX` returned HTTP `200` (`15,605 B`) directly from Neon `generated_reports.content_bytes`.
- **Concurrent Safety Verified:**
  - `test_cross_month_setup_hours_and_concurrent_execution`: concurrent machine start race returns exact `[200, 409]` via `IntegrityError` -> `409` handling (`acfb0e0`).
  - Live concurrent report generation (`2` parallel `POST /api/v1/reports/generate`) on Render + Neon completed cleanly (`200 COMPLETED`, `5` formats each, valid `.xlsx`).

## 2. Current Live Neon Database Inventory (Verified via Read-Only API)
- **System Metadata (Preserve):** `companies` (`DEFAULT`), `application_settings` (`7` rows), `alembic_version` (`ca93751823b7`).
- **Disposable Test Data Pending Owner Backup + Cleanup:**
  - `machines`: `CNC-01` (`id=1`), `CNC-02` (`id=2`), `CNC-03` (`id=3`), `CNC-QA` (`id=4`, deactivated)
  - `machine_categories`: `GENERAL` (`id=1`), `FINISH_MACHINING` (`id=2`)
  - `tool_jobs`: `JOB-001` (`id=1`), `JOB-002` (`id=2`), `JOB-003` (`id=3`), `JOB-QA-100` (`id=4`), `URG-QA-15` (`id=5`), `JOB-QA-86239` (`id=6`), `URG-QA-86239` (`id=7`)
  - `machine_downtime`: `id=1, 2, 3` (on `CNC-QA`)
  - Associated allocations, sessions, interruptions, report rows, notifications, and audit logs.

## 3. PostgreSQL Backup, Restoration & Cleanup Status (**BLOCKED LOCALLY**)
- `pg_dump`, `pg_restore`, and `psql` are **not installed** on this Windows host, and the Neon connection string is intentionally kept outside the workspace.
- Because Section 4 mandates a verified backup before destructive cleanup, both live `pg_dump`/`pg_restore` and live Neon cleanup remain **BLOCKED** pending owner execution using the exact commands & transactional SQL in Sections 3 and 4 of [FINAL_QA_REPORT.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/FINAL_QA_REPORT.md).
