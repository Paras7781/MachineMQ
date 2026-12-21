# MachinaIQ — In-Application Spreadsheet View & Capacity Checker Verification Report

**Date:** 2026-12-21  
**Branch:** `feat/client-requirements-upgrade` (base `main` commit `121c61b`)  
**Environment Verified:** Isolated local SQLite DB + FastAPI/Uvicorn serving production `frontend/dist` + Headless Chromium (Playwright)  
**Production Status:** **NOT deployed yet** (awaiting explicit user approval before merging to `main` / deploying to Render & Neon PostgreSQL)

---

## 1. Summary of Changes

1. **In-Application Spreadsheet View (`Tool Jobs -> Spreadsheet View`)**
   - Backend API ([spreadsheet.py](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/backend/app/api/v1/spreadsheet.py)):
     - `GET /api/v1/jobs/spreadsheet?include_cancelled=false` — reads live `ToolJob` records in exact 9-column client format (`Sr no`, `Job order no`, `Item description`, `Item no`, `Required hr`, `Completed hrs`, `Balance Hrs`, `Work status`, `Machine name`), active machines, and editable statuses (excluding `RUNNING`).
     - `GET /api/v1/jobs/spreadsheet/export?format=xlsx|csv` — generates live 9-column `.xlsx`/`.csv` downloads directly from the central DB.
     - `POST /api/v1/jobs/spreadsheet/batch-save` — per-row validation, active machine checks, duplicate `(job_order_no, item_no)` guard, `RUNNING` timer lock, optimistic concurrency (`base_revision` -> `conflict` with `server_row`), scheduling rebalance, audit logging (`SPREADSHEET_JOB_CREATE`/`UPDATE`), report regeneration enqueue, and SSE realtime broadcast.
   - Frontend grid ([SpreadsheetView.tsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/frontend/src/components/jobs/SpreadsheetView.tsx)):
     - Exact 9 columns with sticky header row & frozen `Sr no` column (`sticky left-0`).
     - Direct cell editing, dropdowns for active machines and valid work statuses, resizable columns, search/filter/sort, **Show cancelled** toggle.
     - Multi-cell TSV copy/paste (`Ctrl+C`/`Ctrl+V`), keyboard navigation (`Tab`/`Shift+Tab`/`Enter`/`Escape`/Arrows), `Undo`/`Redo` (`Ctrl+Z`/`Ctrl+Y`).
     - Debounced auto-save (`600ms`) with honest status badge (`Saved`, `Saving`, `Error`, `Conflict`), inline conflict resolution (`Use Server Version` / `Keep My Edit`), validation highlights, `Retry Save` on network errors.
     - Safe `DeleteConfirmModal` (blocks deleting `RUNNING` jobs), in-modal **Import Excel/CSV** preview & validation before commit, and live **Export XLSX** / **Export CSV** buttons.
2. **Capacity Checker Existing-Job Selector (`CapacityCheckerPage.tsx` + `capacity.py`)**
   - Replaced free-text `Job Order` field with searchable `SearchableSelect` showing active incomplete jobs (with `job_order_no`, `item_no`, `tool_name`, remaining/req/done hours, status, machine) plus **`+ Create new job order`**.
   - Auto-populates remaining machining hours (`Required − Completed`) and `outstanding_setup_hours` (preventing `0.5h` default overrun on partially completed jobs).
   - Preserves historical `setup_minutes` when scheduling partially completed jobs with `setup_hours=0`, blocks reassigning `RUNNING` jobs to another machine, and schedules existing jobs without creating duplicates (`existing_job_id`).
3. **Bugs Found & Fixed During Testing**
   - **Multi-cell paste blocked after `Add Row`:** Allowed TSV paste (containing `\t` or `\n`) even while a single-cell editor is active.
   - **Stale green `Saved` badge during conflict/error:** Derived effective save badge state from `conflictRows` and `errorRows` so errors/conflicts never display as green `Saved`.
   - **Horizontal scroll hiding `Sr no`:** Froze `Sr no` column (`sticky left-0`) alongside the sticky header row.
   - **Audit Logs not refreshing live:** Added `["audit-logs"]` query invalidation to `SpreadsheetView.tsx` and `useRealtime.ts`.
   - **Commit Import enabled with 0 valid rows:** Guarded button with `importPreview.valid_rows > 0`.
   - **Existing-job setup hours overwrite & `RUNNING` reassignment:** Fixed in `backend/app/api/v1/capacity.py`.
   - **Accessibility:** Added `aria-label="New Job Order"` to the new-job text input in `CapacityCheckerPage.tsx`.

---

## 2. Test Execution Results

| Test Suite | Executed | Passed | Failed | Blocked | Notes |
| --- | --- | --- | --- | --- | --- |
| Backend unit/API (`test_in_app_spreadsheet_and_checker.py`) | 2 | 2 | 0 | 0 | CRUD, validation, optimistic concurrency, `force_overwrite`, `RUNNING` guard, XLSX/CSV export, Capacity Checker existing-job w/o duplicates |
| Frontend Vitest (`tests/app.test.tsx` + `tests/spreadsheet.test.tsx`) | 17 | 17 | 0 | 0 | Tabs, 9 columns, Add Row, Capacity Checker existing job selector, completed job exclusion, all 15 existing regression tests |
| Frontend production build (`tsc -b && vite build`) | 1 | 1 | 0 | 0 | Built cleanly in 4.41s |
| Playwright E2E real browser (`verify_spreadsheet_e2e.py`) | 23 | 23 | 0 | 0 | Exact 9 cols, sticky header, resize, keyboard nav, TSV paste, undo/redo, cross-page sync, 2-browser conflict, SSE push, `RUNNING` lock, delete confirm, XLSX/CSV import preview & commit, XLSX/CSV export, Capacity Checker w/o duplicates, urgent job visibility, network abort + retry, mobile viewport, server restart persistence, 0 unexpected console errors |
| Full backend non-regression pytest (`backend/tests`) | 82 | 82 | 0 | 0 | Completed in 705.02s (1 upstream Starlette `BlockingPortal` DeprecationWarning) |
| Live Render + Neon PostgreSQL smoke test | 0 | 0 | 0 | 1 | **BLOCKED** — awaiting explicit approval to merge & deploy to production |

---

## 3. Screenshots Captured

- [01_spreadsheet_view_grid.png](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/screenshots/spreadsheet/01_spreadsheet_view_grid.png) — 9-column grid with sticky header & frozen `Sr no`
- [02_spreadsheet_conflict_banner.png](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/screenshots/spreadsheet/02_spreadsheet_conflict_banner.png) — Two-browser optimistic concurrency conflict banner + amber badge
- [03_spreadsheet_import_preview.png](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/screenshots/spreadsheet/03_spreadsheet_import_preview.png) — Import Excel/CSV preview & validation error details
- [04_capacity_checker_existing_job.png](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/screenshots/spreadsheet/04_capacity_checker_existing_job.png) — Existing job dropdown using remaining hours (`50h`) + feasibility card
- [05_spreadsheet_network_error.png](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/screenshots/spreadsheet/05_spreadsheet_network_error.png) — Simulated network failure showing red `Failed to fetch` badge & `Retry Save`
- [06_spreadsheet_mobile.png](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/screenshots/spreadsheet/06_spreadsheet_mobile.png) — Mobile (`390x844`) responsive view with collapsed sidebar
