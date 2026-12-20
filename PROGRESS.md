# MachinaIQ Development Progress

## Current Status
- **Active Phase**: **Final Master Audit & Client Handover Package Complete** on `feat/client-requirements-upgrade` (**GO** — all pre-deployment technical gates passed; awaiting explicit owner approval to run the staged `cutover_decoy` → `production` deployment sequence; `main` untouched at `5bd6edc`)
- **Reference Workbook Status**: Neither confidential client workbook is committed; anonymized synthetic test fixture committed at `backend/tests/fixtures/synthetic_client_schedule.xlsx`.

## Completed Phases
- [x] Phase 1 — Analysis and architecture (incl. client `Master_Schedule_2026_12.xlsx` inspection)
- [x] Phase 2 — Backend foundation & Machine Families / auto-generated codes (`a2fc60f`)
- [x] Phase 3 — Master data, Capacity engine, Urgent auto-resume & carry-forward rollover (`59c2e59`)
- [x] Phase 4 — Automatic & manual scheduling engine + Client 9-column Excel/CSV codec & templates (`dc2591e`)
- [x] Phase 5 — Unified 17-page shared frontend, Two-Way Sync API, `MachinaIQ_Sync.exe` & optional workspace passcode (`961ad22`)
- [x] Phase 6 — Dynamic Excel and CSV reporting (`content_bytes` DB persistence + concurrent lock + UUID temp files)
- [x] Phase 7 — Analytics, Capacity Checker, and SSE live synchronization
- [x] Phase 8 — Client Feedback Improvements, Full Audit & Two-Way `.xlsx`/`.csv` Sync + Zero-Window `WORKSPACE_PASSCODE` Bootstrap (`70/70` backend Pytest, `15/15` frontend Vitest, Vite build `12.50s`, Core Playwright E2E `1m6s`, PG `18.7` startup passcode bootstrap & 3-restart persistence PASS, `MachinaIQ_Sync.exe` `18,263,308 bytes` SHA-256 `8899E87D...`)
- [x] Phase 9 — Neon `migration-test-20261220` (`g7c3d4e5f601` x2 + `8/8` PG suite PASS), Live Production Backup (`1,262,573 B` + `backup-prod-cutover-20261220` `EXACT MATCH`), and Client Handover Package ([CLIENT_USER_MANUAL_AND_HANDOVER.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/CLIENT_USER_MANUAL_AND_HANDOVER.md), `401/404` applicable matrix `99.26%`, `0` failures, `3` cutover/client-PC blocked)

## Verified Live & Feature Branch Evidence
- Live URL (`main`): `https://machinemq.onrender.com` (`5bd6edc`; `/api/health` 200, `/api/ready` 200 `database: connected`)
- Upgrade Branch: `feat/client-requirements-upgrade`, Desktop EXE: `sync_client/dist/MachinaIQ_Sync.exe` (`18,263,308 bytes`, SHA-256 `8899E87D1E00C7AD757EBE74A3767AA6A728B97576FAF1226A5CDD0BA81DB1A3`), Client Handover: [docs/CLIENT_USER_MANUAL_AND_HANDOVER.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/CLIENT_USER_MANUAL_AND_HANDOVER.md), Non-Destructive Smoke Script: [scripts/live_cutover_verify.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/scripts/live_cutover_verify.py)
- Latest QA & Verification Reports: [testing_reports/FINAL_QA_REPORT.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/FINAL_QA_REPORT.md), [testing_reports/DATABASE_VERIFICATION_REPORT.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/DATABASE_VERIFICATION_REPORT.md), [testing_reports/PRODUCTION_READINESS_REPORT.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/PRODUCTION_READINESS_REPORT.md), [testing_reports/BUG_FIX_REPORT.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/BUG_FIX_REPORT.md), and [testing_reports/Test_Results.xlsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/Test_Results.xlsx)

## Remaining Owner Actions for Live Cutover
1. Execute the staged fail-closed cutover procedure in [docs/PRODUCTION_DEPLOYMENT_AND_ROLLBACK_PLAN.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/PRODUCTION_DEPLOYMENT_AND_ROLLBACK_PLAN.md) (`Auto-Deploy: Off`, **Suspend**, backup check, least-privilege `cutover_decoy`, `WORKSPACE_PASSCODE`, explicit `main` merge + `g7c3d4e5f601` migration, switch to `production`).
2. Run [scripts/live_cutover_verify.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/scripts/live_cutover_verify.py) and test `MachinaIQ_Sync.exe` on the client's standalone Windows PC.

## Phase 1 — Inspect and Recover (2026-12-06)
- [x] Inspected the master implementation prompt and existing project structure.
- [x] Read `README.md`, `PROGRESS.md`, environment template, backend configuration, frontend scripts, and recent live-tracking implementation files.
- [x] Verified the project is not inside a Git working tree, so no Git status or commit history was available.
- [x] Confirmed the local SQLite development database configuration in `backend/app/core/config.py`; no external Neon/cloud database configuration is active.
- [x] Baseline backend migration check: Alembic head is `901ab4e2fe02`.
- [x] Baseline backend tests: `10 passed`.
- [x] Baseline frontend build: passed.
- [x] Baseline frontend Vitest tests: `3 passed`.
- **No startup, dashboard API, or browser-test baseline failure was reproduced yet; live service verification is next.**
- **Next step:** Phase 2 — start the backend/frontend, verify health and login, and capture any runtime-only API or browser defects.

## Phase 2 — Backend Startup and API Errors (2026-12-06)
- [x] Backend started successfully with Uvicorn on `http://127.0.0.1:8000`.
- [x] Frontend started successfully with Vite on `http://127.0.0.1:5173`.
- [x] `/api/health` returned HTTP 200 and status `ok`.
- [x] `/api/ready` returned HTTP 200 and database status `connected`.
- [x] Frontend root HTML and Vite client loaded successfully.
- [x] No backend startup traceback or runtime-only startup error was found.
- **Existing active accounts:** `admin`, `planner`, `operator`, `supervisor`, and `viewer` are present. No passwords were reset or disclosed.
- **Next step:** Phase 3 — verify migration compatibility and existing local database schema.

## Phase 3 — Database Migrations (2026-12-06)
- [x] Applied `alembic upgrade head` to the local SQLite development database.
- [x] Verified migration head is `901ab4e2fe02`.
- [x] Verified `job_execution_sessions.elapsed_seconds` exists with an integer column.
- [x] Ran SQLite integrity check successfully.
- [x] Hardened `901ab4e2fe02` so existing PostgreSQL/SQLite rows receive `elapsed_seconds = 0`; PostgreSQL migration now removes the temporary server default after backfill.
- **Next step:** Phase 4 — verify authentication and role-gated dashboard/operator access.

## Phase 4 — Authentication and Operator Workspace Access (2026-12-06)
- [x] Verified existing active local accounts without resetting credentials.
- [x] Verified OPERATOR role includes `dashboard:view`, `execution:view`, `execution:operate`, and `execution:report_breakdown`.
- [x] Added a backend test proving an OPERATOR can access dashboard overview and job data.
- [x] Backend suite result: `11 passed`.
- **Next step:** complete live-timer and interruption verification, then browser/SSE testing.

## Phase 5 — Timers and Production Corrections (2026-12-06)
- [x] Verified server-authoritative live timer timestamps and elapsed-session persistence.
- [x] Verified frontend timer formatting and Vitest coverage.
- [x] Verified progress, overrun, and authorized correction behavior in backend tests.
- [x] Fixed paused-machine and awaiting-resume state tracking.
- [x] Fixed Operator Workspace refresh fallback to prefer running, paused, and awaiting-resume machines.
- **Next step:** final pause/resume, urgent interruption, breakdown, and report verification.

## Phase 6 — Pause, Resume, Urgent Jobs, and Breakdown (2026-12-06)
- [x] Verified pause/resume execution histories and elapsed_seconds persistence in backend acceptance tests.
- [x] Verified mandatory B-50/urgent-U1 pause, urgent, resume, and completion scenario.
- [x] Verified nested urgent interruptions and breakdown handling in backend tests.
- [x] Fixed manual pause, urgent interruption, and breakdown jobs to set `awaiting_resume = true`.
- [x] Preserved separate execution sessions and completed/remaining machining hours.

## Phase 7 — Live Multi-User Synchronization (2026-12-06)
- [x] Improved SSE stream headers for proxy buffering and cache behavior.
- [x] Added explicit frontend Connected/Reconnecting/Disconnected state presentation.
- [x] Added bounded Operator Workspace reconciliation fallback.
- [x] Used isolated two-browser-context Chromium verification for operator and planner sessions.
- [x] Verified live timer start, page refresh recovery, pause, reload recovery, and resume in Chromium.

## Phase 8 — Excel and CSV Report Regeneration (2026-12-06)
- [x] Verified report queue failure isolation in backend tests.
- [x] Preserved valid previous reports when regeneration fails.
- [x] Existing Excel/CSV generation tests remain in the backend suite.

## Phase 9 — Comprehensive Backend and Frontend Tests (2026-12-06)
- [x] Backend: `11 passed`.
- [x] Frontend Vitest: `3 passed`.
- [x] Frontend TypeScript/Vite production build: passed.
- [x] Backend test environment uses isolated SQLite databases.

## Phase 10 — Playwright Browser Testing (2026-12-06)
- [x] Installed Playwright Chromium runtime.
- [x] Prepared an isolated browser-test SQLite database.
- [x] Captured login, dashboard, machine, job, planning, Gantt, and Operator Workspace screenshots.
- [x] Fixed login field label association found by browser automation.
- [x] Fixed running/paused/awaiting-resume machine fallback after browser refresh.
- [x] Playwright result: login and start/refresh/pause/reload/resume workflow passed.

## Phase 11 — Windows Startup and Documentation (2026-12-06)
- [x] Added `start_machinaiq.ps1` for migration checks, duplicate-port awareness, service startup, readiness checks, and optional browser launch.
- [x] Added `stop_machinaiq.ps1` for safe listener PID shutdown.
- [ ] Documentation review remains, especially company deployment and UAT instructions.

## Phase 12 — Production Deployment Prerequisites (2026-12-06)
- [ ] Docker verification result: Docker is not available on the current PATH, so containers were not started.
- [ ] PostgreSQL production-concurrency verification remains pending.
- [ ] Production TLS/certificate installation requires company approval.

## Comprehensive QA Run (2026-12-07)
- [x] Ran `python -m pytest -v --tb=long`: 13 passed.
- [x] Ran frontend `npm run build`: passed.
- [x] Ran frontend `npm test`: 3 passed.
- [x] Added Argon2, invalid-login, unauthorized-access, role-denial, and SQL-like search security tests.
- [x] Executed existing Playwright E2E script against an isolated database; cross-browser SSE timer synchronization passed.
- [x] Existing E2E script later exposed refresh/reload instability and stale connection-text assumptions; its connection label was corrected and reload changed to DOM-ready.
- [x] Custom two-context Chromium verification passed start, refresh, pause, reload, and resume.
- [x] Preserved the original reference workbook and recorded SHA256 `CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7`.
- [x] Generated [testing_reports/Test_Results.xlsx](/C:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/Test_Results.xlsx) and QA Markdown reports.
- [ ] PostgreSQL-specific TC-285 and deployment cases remain BLOCKED.
- [ ] Docker and container cases remain BLOCKED because Docker is unavailable.
- [ ] Physical LAN/multi-computer verification remains BLOCKED without a second LAN computer.

## Current QA status (2026-12-07)

- Full backend Pytest: 16 passed (one upstream deprecation warning).
- Frontend Vitest: 4 passed; TypeScript compilation and Vite production build passed.
- Full isolated Chromium E2E passed, including 10/10 refresh recoveries, browser-context reopen, backend restart/SSE reconnect, the 50h original + 5h urgent scenario, report downloads, utilization, audit, and logout.
- Acceptance matrix was corrected: prior PASS classifications were static and unsupported; the 315 source rows lack case-specific steps/expected results. Case counts now show PASS 0, FAIL 0, BLOCKED 20, NOT RUN 295, N/A 0 until traceable definitions are supplied.
- PostgreSQL, Docker, LAN/TLS/company approval, and production deployment remain unverified. Local demonstration only; production is not ready.
- Reference workbook SHA-256 is unchanged: CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7.

## Capacity-Planning-First Architecture & Live Verification (2026-12-07)
- [x] Redesigned default homepage (`/`) to **Capacity Dashboard** (`CapacityDashboardPage.tsx`) with Daily/Weekly/Monthly/Custom filters and full capacity & utilization KPIs.
- [x] Upgraded `backend/app/scheduling/calculations.py` with interval-union downtime merging (`_merge_intervals_minutes`) preventing double-counting across overlapping maintenance/breakdown/holiday intervals, and safe zero-capacity handling.
- [x] Implemented **New Job Capacity Checker** (`backend/app/scheduling/capacity_checker.py`, `/api/v1/capacity/checker/evaluate` & `/accept`, `CapacityCheckerPage.tsx`) evaluating compatible machines, open slots, completion dates, shortages, overload risks, and recommendations before confirmation.
- [x] Implemented **Machine Capacity** page (`MachineCapacityPage.tsx`) showing per-machine gross/maintenance/breakdown/net/allocated/productive/remaining hours, utilization, upcoming jobs, and date-wise capacity calendar.
- [x] Enhanced urgent interruption preview (`_build_reschedule_preview`, `UrgentInsertModal.tsx`) with additional capacity required, 7-day date-wise impact, impacted deadlines, and alternative compatible machines.
- [x] Unified all authenticated employees onto the 13-item Capacity-First navigation (`COMMON_VIEW_PERMISSIONS`) while preserving strict backend mutation/correction RBAC and `HH:MM:SS` SSE live timer tracking on `Live Production` (`/operator`) and `/live-overview`.
- [x] Verified **Backend Pytest**: `19 passed, 1 warning` (`backend/.venv/Scripts/pytest.exe -v`, including `test_capacity_first.py`).
- [x] Verified **Frontend Build & Vitest**: `tsc -b && vite build` passed (`dist/` updated) and `npm test` passed (`2` test files, `4 passed`).
- [x] Verified **Multi-Session Playwright E2E** (`scripts/e2e_browser_verify.py` against isolated E2E SQLite DB on ports `8011`/`5179`): passed cross-browser SSE live sync, page reload timer persistence, duplicate start `409`, backend restart SSE recovery, pause/resume/complete, logout, and captured verified screenshots (`01_capacity_dashboard.png` .. `05_monthly_planning.png`).
- [ ] **Remaining for Production Readiness**: PostgreSQL multi-user concurrency verification, Docker Compose deployment validation, verified backup/restore drill, TLS setup, and formal company UAT sign-off remain open.

## Standalone Dynamic Database & Empty-DB Onboarding (2026-12-07)
- [x] Confirmed backend startup (`main.py`, `bootstrap_service.py`) creates no sample machines, jobs, or allocations and never auto-imports the example Excel workbook.
- [x] Cleared default `REFERENCE_WORKBOOK_PATH` in `backend/app/core/config.py` and `.env.example`, and removed the `./reference:/app/reference:ro` bind mount from `docker-compose.prod.yml`.
- [x] Updated `MachineCreate`/`MachineUpdate` (`schemas/machine.py`, `api/v1/machines.py`) to accept optional `category_id` or `category_name` (auto-creating categories or defaulting to `"General"`) so new companies starting from a 0-row database can add their first machine directly.
- [x] Added Empty Database Onboarding across `CapacityDashboardPage.tsx`, `MachineCapacityPage.tsx`, `MachinesPage.tsx` (inline `+ New Category` input), `OperatorWorkspacePage.tsx` (fixed endless loading state on 0 machines), `ProductionPlanningPage.tsx` (fixed `colSpan={0}` on 0 machines), and `CapacityCheckerPage.tsx`.
- [x] Verified **Backend Pytest** (`backend/.venv/Scripts/pytest.exe -v`): **21 passed, 1 warning**, including `tests/test_standalone_dynamic.py` (0 machines + missing workbook, scaling across `1`, `5`, and `20` dynamic machines with varied names/working hours, deactivation, leap year `2028-02`, 31-day months, maintenance, custom urgent interruption, and `620`-column Excel + CSV exports).
- [x] Verified **Frontend Build & Vitest** (`npm run build && npm test`): `tsc -b && vite build` passed and Vitest **5 passed** (`2` test files, including `CapacityDashboardPage` empty-DB onboarding test).
- [x] Verified **Playwright Chromium E2E** (`scripts/e2e_browser_verify.py`): **PASSED** in 40s covering BOTH Phase 0 Empty DB Onboarding (booted only via `alembic upgrade head` + `bootstrap_admin.py` with no workbook, verified empty dashboard `06_empty_capacity_dashboard.png`, empty planning/capacity/operator views, and UI creation of `CNC-ALPHA` + `"5-Axis CNC"`) and seeded multi-session SSE/timer/restart/pause/resume/complete/logout flows.
- [ ] **Remaining for Production Readiness**: PostgreSQL multi-user concurrency verification, Docker Compose deployment validation, verified backup/restore drill, TLS setup, and formal company UAT sign-off remain open.

## Clean Manual Testing Database & Final Empty-State Verification (2026-12-07)
- [x] Traced the prefilled machines/jobs to the explicit development seed path; production startup does not invoke sample seeding or import the illustrative workbook.
- [x] Preserved the original development database and verified its pre-change backup. Created/retained a separate admin-only manual database; backed it up before removing the legacy default shift and company-level 22-hour capacity.
- [x] Hardened development seeding to require `--confirm-demo-data` and restricts it to development/testing; updated the E2E seed invocation and Windows install documentation.
- [x] Removed implicit 22-hour/shift assumptions from imported machines and company capacity defaults; new imported machines require explicit capacity/calendar configuration.
- [x] Verified the manual DB after backend restart: one administrator, zero machines/jobs/allocations/holidays/downtime/shifts/shift assignments, database connected, SQLite integrity `ok`.
- [x] Visible browser remained logged in after backend restart and refresh. Empty dashboard showed zero daily/weekly/monthly capacity, N/A planned/actual utilization, the Add Machine action, and no fabricated machine/utilization status.
- [x] Fixed Settings-page update-depth loop, misleading empty utilization state, and machine-hours label accessibility.
- [x] Full backend suite: **23 passed**, 1 upstream deprecation warning. Frontend: **8 passed**. TypeScript/Vite production build passed.
- [ ] Latest full Playwright E2E was not rerun after the latest source changes; the manually running app was visibly verified at the empty dashboard.
- [ ] Production remains **not ready**: PostgreSQL, Docker deployment, restore drill, TLS/LAN verification, formal UAT, and case-specific acceptance mapping remain open.

## Final Cleanup, Auth Removal & Render/Neon Cloud Preparation (2026-12-16)
- [x] Removed individual authentication, login/logout, user accounts, and RBAC restrictions (`auth.py`, `users.py`, `LoginPage.tsx`, `UsersRolesPage.tsx`, `useAuth.tsx`, `bootstrap_admin.py`); preserved all `17` functional pages with identical shared access across all browsers.
- [x] Preserved schema FK compatibility (`models/auth.py` metadata kept intact, zero users/roles seeded at startup).
- [x] Fixed batch N+1 SQL query overhead (`build_capacity_context`) across Capacity Dashboard, Monthly Planning, Machine Capacity, Analytics Overview, Excel Generator, and CSV Generator (`50 machines / 1,000 jobs` dashboard `0.769s`, planning `0.747s`).
- [x] Added Alembic revision `ca93751823b7_add_report_content_bytes.py` (`generated_reports.content_bytes`) and `recover_interrupted_report_jobs()` so reports survive Render Free ephemeral disk restarts/sleep.
- [x] Added root multi-stage `Dockerfile`, `.dockerignore`, `render.yaml`, normalized `postgres://` / `postgresql://` URL handling, removed unused `apscheduler`, `argon2-cffi`, `PyJWT`, `zod`, `react-hook-form`, `@hookform/resolvers` (`npm audit --omit=dev` -> `0 vulnerabilities`).
- [x] Verified **Backend Pytest**: `30 passed, 1 warning` in `141.60s`.
- [x] Verified **Frontend Build & Vitest**: `tsc -b && vite build` (`7.29s`, exit `0`) and Vitest (`7 passed`, `6.26s`).
- [x] Verified **Headless Playwright E2E** (`54s`, exit `0`) and **14-Step Visible Chrome Walkthrough** (`noauth_final_v1`, `2m 51s`, `0` JS/5xx errors across all `17` pages and side-by-side browsers).
- [x] Reference workbook SHA-256 unchanged: `CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7`.
- [ ] **Remaining Blockers before Production:** Live Neon PostgreSQL concurrency test, live Docker image build on Render, `pg_dump`/`pg_restore` drill, and company approval for public access protection remain **BLOCKED** locally; classification: **NOT READY FOR PRODUCTION** (Ready for Staging deployment).

## Comprehensive Functional Audit & Bug Fixes (`e291463`, 2026-12-18)
- [x] Enforced strict single-machine queue ownership in `_ensure_in_queue`, `update_job`, `complete_job`, `cancel_job`, `get_machine_queue`, and `get_dashboard_overview` (eliminating stale `777` entries on `okuma2`).
- [x] Ordered active queues `RUNNING > URGENT pending > URGENT paused > PAUSED > NORMAL/LOW`, added `409 Conflict` guard preventing premature resume of interrupted normal jobs while urgent jobs are active/pending, prevented simultaneous cross-machine start (`409`), and added visible **Start Urgent Job** button + disabled **Resume Job** state.
- [x] Added explicit `+Xh overrun` indicators, `Unplanned / Extra Machining` alert (`today_allocated_hours == 0`), and `POST /api/v1/jobs/{id}/revise-estimate` (**Revise Remaining Work Estimate**) preserving confirmed completed hours.
- [x] Implemented multi-day capacity-weighted progress range attribution (`work_date_start..work_date_end`), midnight overnight session splitting, and `PATCH /api/v1/jobs/{id}/progress/{entry_id}/reattribute`.
- [x] Unified frontend timestamps across workspace, dashboard overview, job history, import batches, reports, urgent modal, and audit logs to `Asia/Kolkata` (`IST`) via `frontend/src/utils/time.ts`.
- [x] Verified **Backend Pytest** (`47 passed, 1 warning in 140.17s`), **Frontend Vitest** (`11 passed in 1.73s / 13.29s`), **Frontend Build** (`tsc -b && vite build`, `11.23s`), **Playwright E2E** (`46s`, 17 routes), **Scale Benchmarks** (`50M/1000J` `257.49ms` / `645.11ms` / `40.30ms`, `4.58 MB`), and **Live Render Read-Only Verification** on `https://machinemq.onrender.com` (`e291463`).
