# MachinaIQ Database Verification Report

**Date:** 2026-12-20  
**Target Production Platform:** Neon Free PostgreSQL (`Project: MachinaIQ`, `Branch: production`, `Database: neondb`, `AWS Singapore`)  
**Verified Migration Test Branch:** Neon `migration-test-20261220` (`PostgreSQL 18.7`, endpoint hash `3fbafa06`, pooling OFF)  
**Live Host:** `https://machinemq.onrender.com` (`main` at `e291463`; `feat/client-requirements-upgrade` verified and awaiting owner approval)

---

## 1. Migration Chain & Schema Verification (`migration-test-20261220`)

- **Alembic Revision Upgrade Path:** `ee379cfc878a` -> `901ab4e2fe02` -> `ca93751823b7` -> `d4b9f2c1a801` *(production baseline)* -> `e5a1b2c3d401` (`machine_families`) -> `f6b2c3d4e501` (`job_order_no`, `item_no`, `sync_revision`, `sync_clients`, `sync_operation_logs`, `sync_conflicts`) -> `g7c3d4e5f601` (`deleted_at` on `machine_categories`/`machines`/`tool_jobs`, `sync_deleted_jobs` tombstones).
- **Repeatability:** Executed `alembic upgrade head` twice on `migration-test-20261220` — both executions exited `0` cleanly (`upgrade_1_exit: 0`, `upgrade_2_exit: 0`, `repeatability_verified: true`), ending cleanly at head `g7c3d4e5f601`.
- **Verified Schema Counts:**
  - **Tables:** `39`
  - **New Columns Verified (`11/11`):** `machine_categories.deleted_at`, `machines.deleted_at`, `machines.machine_family_id`, `sync_clients.token_hash`, `sync_deleted_jobs.deleted_at`, `sync_deleted_jobs.item_no`, `sync_deleted_jobs.job_order_no`, `tool_jobs.deleted_at`, `tool_jobs.item_no`, `tool_jobs.job_order_no`, `tool_jobs.sync_revision`
  - **Indexes Verified:** `47`
- **Production Branch Status:** `production` and backup branches (`backup-before-cleanup`, `backup-pre-client-upgrade-20261220`) remain completely unmodified.

---

## 2. Independent Backup & Restoration Drill (`pg_dump` / `pg_restore` / `psql`)

- **Tools Used:** Portable PostgreSQL `18.7` client utilities (`pg_dump`, `pg_restore`, `psql`).
- **Backup Artifact (`C:\Users\choug\AppData\Local\MachinaIQ\pg_backups\migration-test-20261220_20261220T162453Z.dump`):**
  - Size: **`1,135,622 bytes`**
  - SHA-256: `9d3d8fe0a0a20458369a8d0f32717eaf5b0d6355e79c8427c4a232677ee6537e`
- **Isolated Restoration Parity (`pg_restore` -> disposable DB -> `psql`):** **EXACT MATCH**
  - `machines`: `7` -> `7`
  - `tool_jobs`: `8` -> `8`
  - `completed_minutes`: `11520` -> `11520`
  - `daily_allocations`: `14` -> `14`

---

## 3. Baseline Data Preservation on `migration-test-20261220`

Verified `100%` data integrity before and after Alembic upgrade `d4b9f2c1a801` -> `g7c3d4e5f601`:
- **`machines` (`7`):** `id=5..11` (`okuma 1`, `okuma2`, `snk`, `N.C`, `SNK`, `NC`, `hd1`) — intact
- **`tool_jobs` (`8`):** `21,000` required minutes, `11,520` completed minutes, `11,400` remaining minutes (`PAUSED: 3`, `SCHEDULED: 3`, `RUNNING: 1`, `COMPLETED: 1`) — intact
- **`daily_machine_allocations`:** `14` — intact
- **`job_execution_sessions`:** `4` — intact
- **`audit_logs`:** `64` — intact
- **`generated_reports`:** `315` — intact
- **`application_settings`:** `7` — intact

---

## 4. Production-Mode PostgreSQL Integration Suite (`8/8` Checks PASSED)

Executed on an isolated disposable Neon database (`machinaiq_pg_itest_48d5a4cd`, cleanly dropped afterwards; `remaining_temp_dbs: []`) with `APP_ENV=production` and `OPENAPI_ENABLED=false`:
1. **`health_and_docs` (`638.0ms`) — PASS:** `/api/health` 200, `/api/ready` 200, all 8 documentation paths (`/docs`, `/docs/`, `/docs/oauth2-redirect`, `/redoc`, `/openapi.json`, `/api/docs`, `/api/redoc`, `/api/openapi.json`) returned `404`.
2. **`machine_families_and_concurrency` (`7543.65ms`) — PASS:** Concurrent family creation generated sequential unique codes `["OKUMA-01", "OKUMA-02", "OKUMA-03"]`.
3. **`capacity_checker_and_concurrent_scheduling` (`35733.06ms`) — PASS:** Late-delivery rejection/confirmation and concurrent scheduling race protection (`409 Conflict` with zero orphan `ToolJob`).
4. **`realtime_delivery_and_persistence` (`10049.54ms`) — PASS:** Verified `job.started` SSE event (`matched_event_id: 19`, `seen_count: 3`) amidst background `report.generated` noise and DB event persistence.
5. **`concurrent_start_and_urgent_auto_resume` (`44056.69ms`) — PASS:** Verified concurrent machine start exclusivity (`[200, 409]`), `100h -> 30h comp -> 20h urgent -> complete w/ readiness -> RUNNING` auto-resume preserving `70.0h` remaining.
6. **`safe_archival_and_machine_deletion` (`12022.87ms`) — PASS:** Historical jobs archived (`job_archive_mode: "archived"`) preserving sessions/hours; unused machine deleted cleanly (`deleted_machine_id: 3`).
7. **`excel_csv_sync_tombstones_offline_and_conflicts` (`30096.25ms`) — PASS:** Two-way `.xlsx` & `.csv` sync, offline recovery (`csv_offline_ok: true`), deleted-job tombstone conflict detection (`tombstone_conflict_ok: true`), and `KEEP_SERVER` / `APPLY_LOCAL` conflict resolution (`xlsx_conflict_resolved: true`).
8. **`fk_unique_constraints_and_rollback` (`975.89ms`) — PASS:** Verified unique code constraint (`unique_guard: true`), FK constraint (`fk_guard: true`), and transactional rollback integrity.

---

## 5. Remaining Cutover Action

- Before merging `feat/client-requirements-upgrade` into `main`, create a fresh backup branch + portable `pg_dump` from Neon `production` as specified in [PRODUCTION_DEPLOYMENT_AND_ROLLBACK_PLAN.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/PRODUCTION_DEPLOYMENT_AND_ROLLBACK_PLAN.md).
