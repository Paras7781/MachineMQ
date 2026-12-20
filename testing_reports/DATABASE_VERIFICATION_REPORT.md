# MachinaIQ Database Verification Report

**Date:** 2026-12-20  
**Target Production Platform:** Neon Free PostgreSQL (`Project: MachinaIQ`, `Branch: production`, `Database: neondb`, `AWS Singapore`)  
**Live Host:** `https://machinemq.onrender.com` (`main` at `e291463`; Phase 8 Upgrade ready on `feat/client-requirements-upgrade`)

## 1. Live Neon PostgreSQL & Persistence Audit
- **Alembic Migration Chain (`backend/alembic/versions/`):** `ee379cfc878a` -> `901ab4e2fe02` -> `ca93751823b7` -> `d4b9f2c1a801` *(live Neon)* -> `e5a1b2c3d401` (`machine_families`) -> `f6b2c3d4e501` (`job_order_no`, `item_no`, `sync_revision`, `sync_clients`, `sync_operation_logs`, `sync_conflicts`) -> `g7c3d4e5f601` (`deleted_at` on `machine_categories`/`machines`/`tool_jobs`, `sync_deleted_jobs` tombstones) *(verified upgrade/downgrade/upgrade on SQLite + clean transactional PostgreSQL DDL emitted via `alembic upgrade f6b2c3d4e501:g7c3d4e5f601 --sql`; `g7c3d4e5f601` must be run on `migration-test-20261220` before merging to `main`)*.
- **Connectivity:** `GET /api/ready` returns HTTP `200 {"status":"ready","database":"connected"}`.
- **Persistence & Ephemeral Disk Recovery After Render Restart:** Reports and DB state survive Render container restarts cleanly via PostgreSQL `generated_reports.content_bytes` and `neondb` ACID persistence.
- **Concurrent Safety & Queue Exclusivity Verified:**
  - `test_reports_export_reflects_overrun_remaining_and_concurrent_start_safe` and `test_cross_month_setup_hours_and_concurrent_execution`: concurrent machine start race returns exact `[200, 409]` via `IntegrityError` -> `409` handling (`e291463`).
  - Single active queue per `assigned_machine_id` and blocked non-urgent resume while urgent job active/pending verified locally & read-only on Neon.

## 2. Current Live Neon Database State (Verified via Read-Only API, Untouched)
- **System Metadata (Preserve):** `companies` (`DEFAULT`), `application_settings`, `alembic_version` (`d4b9f2c1a801`).
- **Existing Live Neon Records Observed Read-Only (Preserved Intact):**
  - `machines`: `okuma 1` (`id=5`), `okuma2` (`id=6`), `snk` (`id=7`)
  - `tool_jobs`: `d321` (`id=8`, `100h/30h/70h`, `PAUSED`), `d322` (`id=9`, `50h/66h/0h/+16h overrun`, `RUNNING`), `777` (`id=10`, `20h/0h/20h`, `URGENT SCHEDULED` on `okuma 1`)

## 3. PostgreSQL Backup, Restoration & Cleanup Status (**BLOCKED LOCALLY**)
- `pg_dump`, `pg_restore`, and `psql` are **not installed** on this Windows host, and the Neon connection string is intentionally kept outside the workspace.
- Because Section 4 mandates a verified backup before destructive cleanup, both live `pg_dump`/`pg_restore` and live Neon cleanup remain **BLOCKED** pending owner execution using the exact commands & transactional SQL in Sections 3 and 4 of [FINAL_QA_REPORT.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/FINAL_QA_REPORT.md).
