# MachinaIQ Final QA, Production Audit & Deployment Report

**Audit Date:** 2026-12-17  
**Audited Commit:** `28a350e` (`main`)  
**Live Website:** `https://machinemq.onrender.com`  
**Overall Classification:** **CLOUD STAGING VERIFIED — CONDITIONALLY READY** *(Core scheduling, capacity calculations, reporting, Neon DB & 17-page UI all pass; live `pg_dump`/`pg_restore` drill and public unauthenticated access control sign-off remain open)*

---

## Section A — Executive Summary

MachinaIQ (`https://machinemq.onrender.com`) was audited end-to-end against all project requirements, local automated suites, and live cloud runtime behavior on Render Free Docker (Singapore) + Neon Free PostgreSQL (`neondb`, AWS Singapore). Critical defects discovered in initial live inspection—specifically missing date-wise automatic scheduling, premature `SCHEDULED` status assignment without daily allocations, silent Save Machine button disabling on empty Daily Available Hours, setup-hour allocation cap mismatches, urgent allocation non-rebalancing, and leftover RBAC strings—were fixed in commit `28a350e`, verified locally (`31/31` backend Pytest, `7/7` frontend Vitest, production Vite build, Playwright E2E, scale benchmarks), deployed to Render, and verified end-to-end live via Playwright Chromium against the real deployed HTTPS website and Neon database.

---

## Section B — Requirements Traceability Matrix

| Requirement ID | Requirement | Implementation | Relevant Files | Test Case | Expected Result | Actual Result | Status | Fix Required |
|---|---|---|---|---|---|---|---|---|
| `REQ-01` | Zero individual auth/roles; identical 17-page shared workspace & single Neon DB | Auth/RBAC removed; unified `AppLayout` & direct open APIs | [App.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/App.tsx), [AppLayout.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/layouts/AppLayout.tsx), [security.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/core/security.py) | `PYTEST-24, 31`, `VITEST-01`, Live 17-route crawl | All 17 routes open directly without login; RBAC UI text absent | `17/17` routes rendered cleanly on `https://machinemq.onrender.com`; `/users` redirects to `/` | **PASS** | Fixed leftover RBAC strings (`OperatorWorkspacePage`, `ExcelImportPage`, `SettingsPage`) |
| `REQ-02` | Standalone startup without Excel dependency & empty DB onboarding | `ensure_system_baseline` seeds company & settings only (`0` machines/jobs) | [bootstrap_service.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/services/bootstrap_service.py) | `PYTEST-26`, `E2E-LOCAL`, `VITEST-04` | `0` machines, `0` jobs, Utilization `N/A`, Add Machine CTA rendered | Verified across Pytest, Vitest, and empty-DB Playwright startup | **PASS** | None |
| `REQ-03` | Machine CRUD, 0–24h validation, input trimming & soft deactivation | Pydantic whitespace trimming + `MachinesPage` inline error messages | [machine.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/schemas/machine.py), [MachinesPage.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/pages/MachinesPage.tsx) | `PYTEST-25`, `VITEST-05`, Live validation | Empty Daily Hours triggers explicit inline error; tabs stripped | Verified live on `https://machinemq.onrender.com/machines` | **PASS** | Fixed silently disabled Save Machine button & schema trimming |
| `REQ-04` | Accurate capacity formulas & interval-union downtime deduplication | Minute integer arithmetic + interval merge + zero-div protection | [calculations.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/scheduling/calculations.py) | `PYTEST-01, 02, 07`, Live Dec 28 union | Exact Gross/Net/Unallocated/Utilization; Dec 28 `4h+4h` overlap = `6h` deducted (`16h` net) | Verified `1620h`, `450h`, `1170h`, `27.78%` & Dec 28 `16.0h` net on Neon | **PASS** | None |
| `REQ-05` | Correct `PENDING` vs `SCHEDULED` semantics & automatic date-wise scheduling | Jobs remain `PENDING` until allocated; `auto_schedule_job` & `auto_schedule_batch` + preview UI | [engine.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/scheduling/engine.py), [jobs.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/api/v1/jobs.py), [planning.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/api/v1/planning.py), [JobsPage.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/pages/JobsPage.tsx) | `PYTEST-24` (`test_section9...`), Live Dec 2026 | `JOB-001` (`100h`, start `Dec 17`, Sun off) -> `22,22,22,0,22,12h`, completes `2026-12-22`; `450h / 1620h = 27.78%` | Verified exact allocation preview & post-confirm live Neon totals across UI/API/Reports | **PASS** | Fixed premature `SCHEDULED` status & implemented auto-schedule engine |
| `REQ-06` | New job Capacity Checker without auto-saving | Evaluates compatible machines, earliest finish, overload shortage | [capacity_checker.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/scheduling/capacity_checker.py), [CapacityCheckerPage.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/pages/CapacityCheckerPage.tsx) | `PYTEST-03, 07`, Live Capacity Checker | `40h` feasible (`True`), `600h` shortage flagged (`False`) | Verified on live Render API & `/capacity-checker` UI | **PASS** | None |
| `REQ-07` | Date-wise Planning matrix, Gantt & HTTP `409` overload guard | Click-to-edit matrix, batch auto-schedule, overload authorization | [ProductionPlanningPage.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/pages/ProductionPlanningPage.tsx), [GanttSchedulePage.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/pages/GanttSchedulePage.tsx) | `PYTEST-04, 23`, `E2E-LOCAL`, Live routes | Daily overload returns `409` unless overload authorized with reason | Verified `409` guard & live rendering | **PASS** | Fixed `409` overload vs `400` cap check order |
| `REQ-08` | Server-authoritative `HH:MM:SS` LiveTimer + SSE cross-browser sync | UTC timestamps + post-commit SSE event broadcast + auto-reconnect | [realtime_service.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/services/realtime_service.py), [LiveTimer.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/components/ui/LiveTimer.tsx) | `PYTEST-13, 14`, `E2E-LOCAL`, Live 2-browser | Start in B1 streams timer to B2 without refresh; reload/restart preserves elapsed | Verified on both local restart E2E and live Render 2-browser Playwright | **PASS** | None |
| `REQ-09` | Safe urgent job interruption, allocation rebalancing & progress resume | Pauses active job safely, places urgent job, rebalances displaced future allocations | [engine.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/scheduling/engine.py), [UrgentInsertModal.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/components/ui/UrgentInsertModal.tsx) | `PYTEST-08, 19, 24`, Live `100h+15h` | `50+5=55h` (local) & `100h->30h + 15h urgent -> 100+15=115h` (live Neon); no lost progress | Passed both pytest & live Neon verification | **PASS** | Enhanced urgent insertion to rebalance future daily allocations |
| `REQ-10` | Dynamic Excel/CSV reporting persisted in PostgreSQL | OpenPyXL XLSX + CSV (Flattened, Multi-Row, Utilization) saved to `content_bytes` | [excel_generator.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/reporting/excel_generator.py), [csv_generator.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/reporting/csv_generator.py) | `PYTEST-10, 15`, Live Report downloads | Live `.xlsx` (`15,046 B`) & `.csv` contain `CNC-01..03`, `Test Tool A..C`, `27.78%` | Downloaded via Playwright UI buttons on Render & parsed contents cleanly | **PASS** | None |
| `REQ-11` | Optional Excel import validation & invalid-file rejection | Dry-run preview, formula-error check, `.xlsx` extension guard | [excel_importer.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/importing/excel_importer.py), [ExcelImportPage.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/pages/ExcelImportPage.tsx) | `PYTEST-17, 28`, Live `.txt` upload test | Non-`.xlsx` upload rejected HTTP `400`; invalid sheets do not mutate DB | Live `.txt` upload returned HTTP `400 ("Only .xlsx workbooks are supported")` | **PASS** | None |
| `REQ-12` | Neon PostgreSQL + Render Free deployment + backup/restore & access security | Multi-stage `Dockerfile`, psycopg v3 pool, health/ready probes | [Dockerfile](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/Dockerfile), [database.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/core/database.py) | Live `/health`, `/ready`, Benchmarks | Live endpoints `<250ms`; `50M/1000J <=540ms`; live `pg_dump` drill + auth boundary open | Render & Neon live; `pg_dump`/`pg_restore` drill unexecuted; public access risk documented | **PARTIAL** | Live backup/restore drill & company access-control decision pending |

---

## Section C — All 17 Functional Pages Live Verification Table (`https://machinemq.onrender.com`)

Executed in headless Chrome (`1440×900` desktop + `390×844` mobile check) against deployed commit `28a350e`: **0 browser console errors, 0 uncaught page errors, 0 HTTP 5xx responses**.

| # | Route | Nav Label | Verified Heading | Text Length | Interactive / Data Check | Live Status |
|---|---|---|---|---:|---|---|
| 1 | `/` | Capacity Dashboard | Machine Capacity & Utilization Dashboard | 2383 | Dec 2026: `1620h` net, `450h` alloc, `1170h` unalloc, `27.78%` planned | **PASS** |
| 2 | `/live-overview` | Shop Overview | Production Control Dashboard | 2674 | Company-wide machine cards & KPI counters loaded | **PASS** |
| 3 | `/machines` | Machines | Machine Master | 883 | Add Machine empty daily hours validation error shown inline | **PASS** |
| 4 | `/machine-capacity` | Machine Capacity | Machine-Wise Capacity Planning | 2512 | `CNC-01..03` daily hrs, working days, net, alloc, planned % verified | **PASS** |
| 5 | `/capacity-checker` | Capacity Checker | New Job Capacity Checker | 909 | `40h` feasible + `600h` capacity shortage verified | **PASS** |
| 6 | `/jobs` | Tool Jobs | Tool / Job Master | 1397 | Row `Schedule` modal previewed Dec 17–22 & confirmed `JOB-001..003` | **PASS** |
| 7 | `/planning` | Production Planning | Monthly Production Planning | 4282 | Date × machine grid populated with `JOB-001..003` allocations + Batch button | **PASS** |
| 8 | `/schedule` | Gantt Schedule | Interactive Machine Schedule (Gantt) | 1256 | Timeline segments & machine rows rendered cleanly | **PASS** |
| 9 | `/operator` | Operator Workspace | Live Production | 951 | 2-browser SSE live timer sync, refresh recovery & Start/Progress/Resume verified | **PASS** |
| 10 | `/paused` | Paused Jobs | Paused Jobs | 709 | Filtered paused-job table loaded cleanly | **PASS** |
| 11 | `/urgent` | Urgent Jobs | Urgent Jobs | 1066 | Urgent interruption banner, modal trigger & table loaded | **PASS** |
| 12 | `/calendar` | Capacity Calendar | Capacity Calendar, Shifts & Downtime | 1322 | Shifts, holidays & `CNC-QA` Dec 28 union downtime verified | **PASS** |
| 13 | `/utilization` | Machine Utilization | Machine & Category Utilization | 1292 | Daily/weekly/monthly filter & utilization breakdown rendered | **PASS** |
| 14 | `/reports` | Reports | Reports & Master Schedule Exports | 9118 | `Regenerate Now`, `.xlsx`, Flattened CSV & Utilization CSV downloaded & parsed | **PASS** |
| 15 | `/import` | Excel Import | Excel Master Schedule Import Wizard | 733 | Dry-run UI loaded; non-`.xlsx` upload rejected with HTTP `400` | **PASS** |
| 16 | `/audit` | Audit Logs | Immutable Audit Logs | 6306 | Live audit entries (`AUTO_SCHEDULE`, `MACHINE_CREATE`, `JOB_COMPLETE`, etc.) shown | **PASS** |
| 17 | `/settings` | Settings | Application & Report Policy Settings | 1162 | All settings keys rendered & editable | **PASS** |

---

## Section D — Bug Report (Bugs Discovered & Fixed in This Audit)

| Bug ID | Severity | Symptom Observed | Root Cause | Fix Applied (`28a350e`) | Verification |
|---|---|---|---|---|---|
| `BUG-01` | **Critical** | Assigning machines to `JOB-001..003` produced `0h` allocated and `0%` planned utilization in Planning/Dashboard. | Application lacked an automatic date-wise scheduling engine to distribute job hours across available working days. | Added `auto_schedule_job`, `auto_schedule_batch`, `POST /api/v1/planning/auto-schedule(-batch)`, `Schedule` preview/confirm modal on `JobsPage.tsx`, and `Auto-Schedule Jobs` modal on `ProductionPlanningPage.tsx`. | Verified by `test_section9_auto_scheduling_status_semantics_and_urgent_rebalance` and live `https://machinemq.onrender.com`. |
| `BUG-02` | **High** | Newly created jobs with an assigned machine but zero date allocations showed status `SCHEDULED`. | `create_job` and `update_job` set `status="SCHEDULED"` solely from `assigned_machine_id`. | Jobs now start `PENDING` until real `DailyMachineAllocation` rows exist (`_sync_job_schedule_metadata`), and revert to `PENDING` if allocations reach `0`. | Verified in pytest & live API/UI. |
| `BUG-03` | **Medium** | `upsert_daily_allocation` blocked full `required + setup` allocation manually when `setup_minutes > 0`. | Checked `projected_job_planned > job.remaining_minutes` while `capacity_checker` scheduled `remaining + setup`. | Updated cap check in `engine.py` to `job.remaining_minutes + (job.setup_minutes if job.completed_minutes == 0 else 0)`. | Verified by `backend/tests/`. |
| `BUG-04` | **High** | Inserting an urgent job only created Gantt segments and did not rebalance existing `DailyMachineAllocation` rows on the interrupted machine. | `insert_urgent_job` left stale future `DailyMachineAllocation` rows intact for displaced/interrupted jobs. | `insert_urgent_job` now writes urgent allocations starting today and rebalances displaced future allocations sequentially in queue order. | Verified in `test_section9...` & live `CNC-QA` `100h + 15h = 115h`. |
| `BUG-05` | **High** | Clicking `Save Machine` appeared unresponsive when Daily Available Hours was blank; raw tabs like `\tCNC-100` were persisted. | `MachinesPage.tsx` used `disabled={!dailyHours.trim()}` without inline validation; Pydantic schemas didn't strip whitespace. | Removed `!dailyHours.trim()` button lock, added explicit inline validation + trimming in `MachinesPage.tsx`, `JobsPage.tsx`, and Pydantic field validators in `machine.py`/`job.py`. | Tested in `VITEST-05` and live `https://machinemq.onrender.com/machines`. |
| `BUG-06` | **Low** | Leftover RBAC/permission strings remained in `OperatorWorkspacePage.tsx`, `ExcelImportPage.tsx`, and `SettingsPage.tsx`. | Dead `canOperate` / `canExecuteImport` / `canManage` JSX remnants from pre-auth-removal cleanup. | Removed dead RBAC flags and permission tooltip strings across all three files. | Frontend TypeScript build + 17-route audit clean. |
| `BUG-07` | **Medium** | Manual daily allocation of `23h` on a machine with `22h` daily capacity returned `400` instead of `409 Conflict` when tested in a past month (`Nov 2026`). | Job-remaining-hours check (`400`) ran before daily capacity overload check (`409`). | Moved machine daily capacity & `409` overload validation before job remaining-hours check in `upsert_daily_allocation`. | Verified by `test_mandatory_capacity_tests_a_to_f`. |

---

## Section E — Acceptance Scenarios & Automated Suite Summary

- **Backend Pytest (`backend/.venv/Scripts/pytest.exe -v`):** **`31 passed, 0 failed`** (`1` upstream Starlette deprecation warning) in `84.06s` (after final edit). Includes:
  - **Capacity Tests A–F:** `X=22h, Y=20h, Z=18h` over 25 days = `60h/d`, `1,500h/mo`; `450h` allocated (`30%`); `+80h` -> `530h` (`35.33%`); `550h` cap vs `600h` -> `50h` shortage (`109.09%`, `409` overload guard); `22h - 4h` breakdown = `18h`; empty DB `0` / `N/A`.
  - **Section 9 Live Auto-Schedule Acceptance (on Live Neon + Local Pytest):**
    - `JOB-001` (`100h`, `0h` setup, `CNC-01 22h/d`, start `2026-12-17`, Sun `Dec 20` off): `Dec 17: 22h`, `Dec 18: 22h`, `Dec 19: 22h`, `Dec 20: 0h`, `Dec 21: 22h`, `Dec 22: 12h` -> Est. Completion `2026-12-22`.
    - Live December 2026 Shop Totals (`CNC-01..03` active): Net Capacity **`1,620.0h`**, Allocated **`450.0h`**, Unallocated **`1,170.0h`**, Remaining Workload **`450.0h`**, Planned Utilization **`27.78%`**, Actual Utilization **`0.0%`**.
    - Per-Machine Live December 2026: `CNC-01`: `100.0h / 494.0h free (16.84%)`; `CNC-02`: `150.0h / 390.0h free (27.78%)`; `CNC-03`: `200.0h / 286.0h free (41.15%)`.
  - **Urgent Job Scenarios:** Both `50h->30h + 5h = 55h` (`X, Y, Z`) locally and `100h->30h + 15h = 115h` on live Neon (`CNC-QA`) completed cleanly with zero lost progress.
  - **Downtime Union Deduplication:** `Dec 28` (`08:00–12:00` breakdown + `10:00–14:00` maintenance on `22h/d` `CNC-QA`) -> exact `6.0h` union deducted = **`16.0h` net capacity** live on Neon.
- **Frontend Production Build & Vitest:** `npm run build` (`4.33s`, 0 TS errors) + Vitest **`7 passed`** in `3.89s`.
- **Local Playwright E2E (`scripts/e2e_browser_verify.py`):** **PASS** in `33s` (empty DB onboarding, two-browser SSE sync, refresh, `409` duplicate rejection, backend restart SSE timer recovery `00:00:02 -> 00:00:05`, pause/resume/complete).
- **Reports & Content Verification (Live Render):** Downloaded real `live_master_schedule_2026_12.xlsx` (`15,046 B`), `live_monthly_planning_2026_12_flat.csv` (`11` rows), and `live_utilization_2026_12.csv` (`444 B`); verified `CNC-01..03`, `Test Tool A..C`, and `27.78%` totals programmatically.

---

## Section F — Live Deployment & Infrastructure Evidence

| Check | Result | Measured Output / Notes |
|---|---|---|
| Live HTTPS Health Probe (`/api/health`) | **PASS** | HTTP `200` in `162.8 ms` (`{"status":"ok","service":"MachinaIQ","env":"production"}`) |
| Live Neon DB Readiness (`/api/ready`) | **PASS** | HTTP `200` in `160.0 ms` (`{"status":"ready","database":"connected"}`) |
| Multi-stage Docker Container on Render | **PASS** | Built & serving commit `28a350e` cleanly (`POST /api/v1/planning/auto-schedule` live) |
| Live Dashboard / Machine / Job / Downtime APIs | **PASS** | Warm latency `119.6 ms – 214.9 ms` (`https://machinemq.onrender.com`) |
| Upload Security Guard (`bad.txt` -> `/imports/preview`) | **PASS** | HTTP `400 ("Only .xlsx workbooks are supported")` |
| Neon `pg_dump` / `pg_restore` Recovery Drill | **NOT VERIFIED / BLOCKED** | Not yet executed against a separate Neon branch (`pg_dump`/`pg_restore` unavailable locally) |

---

## Section G — Performance Results

| Scenario | Environment | Dashboard API | Planning Matrix API | Paginated Jobs API | Peak Traced Memory |
|---|---|---:|---:|---:|---:|
| `5 machines / 100 jobs` | Local SQLite benchmark | `137.69 ms` | `93.61 ms` | `69.68 ms` | `2.37 MB` |
| `20 machines / 100 jobs` | Local SQLite benchmark | `109.90 ms` | `206.91 ms` | `57.08 ms` | `1.24 MB` |
| `50 machines / 1,000 jobs` | Local SQLite benchmark | `301.89 ms` | `540.35 ms` | `35.75 ms` | `4.29 MB` |
| Live Fleet (`3 active / 1 inactive`) | Render Free + Neon Singapore | `214.9 ms` | N/A | `131.9 ms` | Managed within Render `512 MB` |

*Note:* Previously benchmarked `20 machines / 10,000 jobs` synchronous full-matrix `.xlsx` export exceeded `>120s` and Render Free's single-request timeout ceiling.

---

## Section H — Repository Cleanup & Secret Audit

- **Tracked Files Scan:** Audited `git ls-files` against Neon/Postgres connection string & secret patterns (`neondb_owner`, `npg_`, `SECRET_KEY=...`); `0` matches found in tracked files.
- **Uncommitted Verification Artifacts:** All disposable live-verification scripts, downloaded exports, and screenshots reside strictly outside Git in `<appDataDir>/brain/<conversation-id>/scratch/` and `live_render_evidence/`.
- **Reference Workbook:** `reference/Master schedule for machine shop 20261118.xlsx` remains untouched (`SHA-256: CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7`).

---

## Section I — Database Cleanup Plan (Neon Production Database Untouched)

Per policy, **no Neon records were wiped or deleted**. Below is the exact inventory currently inside Neon `neondb`:

1. **User's Pre-Existing Test Machines & Jobs (Scheduled Dec 17–22 for Section 9):**
   - `machines`: `id=1 CNC-01` (`22h`, note `model="\tCNC-100"` & `location="\tBay A2"` from pre-fix entry), `id=2 CNC-02` (`20h`), `id=3 CNC-03` (`18h`).
   - `tool_jobs`: `id=1 JOB-001` (`100h`, `CNC-01`, `SCHEDULED`), `id=2 JOB-002` (`150h`, `CNC-02`, `SCHEDULED`), `id=3 JOB-003` (`200h`, `CNC-03`, `SCHEDULED`).
2. **Disposable QA Verification Records Created During Live Playwright Testing (already deactivated from active capacity):**
   - `machines`: `id=4 CNC-QA` (`is_active=false`, `22h`).
   - `tool_jobs`: `id=4 JOB-QA-100`, `id=5 URG-QA-15`, `id=6 JOB-QA-86239`, `id=7 URG-QA-86239` (all `COMPLETED` on `CNC-QA`).
   - `machine_downtime`: `id=1, 2, 3` on `machine_id=4` (`CNC-QA`).

**Recommended Cleanup Options (run in Neon SQL Editor after owner confirmation):**
- **Option 1 — Remove only `CNC-QA` (`id=4`) & its QA jobs (`id=4..7`), preserving `CNC-01..03` & `JOB-001..003`:**
  ```sql
  BEGIN;
  DELETE FROM job_status_history WHERE job_id IN (4, 5, 6, 7);
  DELETE FROM job_progress_entries WHERE job_id IN (4, 5, 6, 7);
  DELETE FROM job_schedule_segments WHERE job_id IN (4, 5, 6, 7);
  DELETE FROM job_execution_sessions WHERE job_id IN (4, 5, 6, 7);
  DELETE FROM job_interruptions WHERE interrupted_job_id IN (4, 5, 6, 7) OR interrupting_job_id IN (4, 5, 6, 7);
  DELETE FROM daily_machine_allocations WHERE job_id IN (4, 5, 6, 7);
  DELETE FROM machine_job_queue WHERE machine_id = 4;
  DELETE FROM machine_downtime WHERE machine_id = 4;
  DELETE FROM tool_jobs WHERE id IN (4, 5, 6, 7);
  DELETE FROM machines WHERE id = 4;
  COMMIT;
  ```
- **Option 2 — Full Factory Reset to Blank State Before Real Company Onboarding (`0` machines, `0` jobs):**
  ```sql
  TRUNCATE TABLE
    job_status_history, job_progress_entries, job_schedule_segments,
    job_execution_sessions, job_interruptions, daily_machine_allocations,
    machine_job_queue, job_machine_compatibility, machine_downtime,
    capacity_exceptions, machine_capabilities, holidays,
    machine_shift_assignments, tool_jobs, machines, machine_categories,
    generated_reports, report_generation_jobs, import_batches,
    notifications, audit_logs
  RESTART IDENTITY CASCADE;
  ```

---

## Section J — Individual Final Verdicts

| Area | Verdict | Basis |
|---|---|---|
| 1. Core Capacity Calculation Accuracy | **PASS** | `31/31` backend tests + live Neon exact match (`1620h`, `450h`, `1170h`, `27.78%`, Dec 28 union `16h`) |
| 2. Automatic & Manual Scheduling Engine | **PASS** | `auto_schedule_job` (`22,22,22,0,22,12h`, `2026-12-22`), urgent rebalance (`100+15`), `409` guard |
| 3. Live Timer, Urgent Jobs & SSE Multi-Browser Sync | **PASS** | Two-browser live Render test + reload recovery + local server-restart E2E (`00:00:02->00:00:05`) |
| 4. Dynamic Excel & CSV Reporting + DB Persistence | **PASS** | Real `.xlsx` & `.csv` files downloaded from Render & verified (`content_bytes` persisted) |
| 5. All 17 Functional Pages & Validation UI | **PASS** | `17/17` routes verified live on `https://machinemq.onrender.com` (`0` console errors, `0` 5xx) |
| 6. Standalone Empty DB & Optional Excel Import | **PASS** | Empty DB boot verified in pytest, Vitest, E2E; invalid `.txt` import rejected HTTP `400` |
| 7. Cloud Infrastructure (Render Free + Neon Singapore) | **PASS** | Live `/api/health` (`162.8ms`), `/api/ready` (`160ms`), commit `28a350e` active |
| 8. Security for Unauthenticated Public Access | **NOT VERIFIED / CONDITIONAL** | Input/SQLi/upload guards PASS; however, no-auth public URL exposes read/write production data unless network/access protection is approved & added |
| 9. PostgreSQL Backup & Restore Recovery Drill | **NOT VERIFIED / BLOCKED** | `pg_dump` / `pg_restore` drill not executed against a Neon branch yet |
| 10. Overall Production Launch Sign-Off | **CONDITIONAL / STAGING VERIFIED** | Ready for pilot/staging immediately; run Section I DB cleanup, Neon backup/restore drill, and confirm access policy before full confidential production cutover |
