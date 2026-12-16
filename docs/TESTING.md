# MachinaIQ Testing & Verification Guide

## 1. Running Backend Tests (Pytest)
```powershell
cd backend
.\.venv\Scripts\pytest.exe -v
```
Covered scenarios in `backend/tests/`:
- **Standalone & Empty-DB Dynamic Scaling (`test_standalone_dynamic.py`)**: Completely empty database (`0` machines, `0` categories, `0` jobs) with no Excel workbook on disk; dynamic category creation & machine onboarding scaling from `1`, `5`, to `20` machines with distinct codes/names and varied working hours (`8h`–`20h`), machine deactivation, leap-year (`2028-02`) and 31-day months (`2027-01`, `2027-03`), maintenance/breakdowns, urgent interruption on custom machines, and dynamic `20`-machine (`620` date columns) Excel + CSV report generation.
- **Capacity-First Calculation & Reconciliation (`test_capacity_first.py`)**: Interval-union downtime merging (no double-counting overlapping maintenance + breakdown windows), zero-capacity (`M6`) safe `N/A` handling without division by zero, full/overload/underutilized machine status, distinct remaining job workload vs unallocated capacity, cross-month custom date ranges, Excel (`Master_Schedule`) and CSV (`Utilization`) reconciliation, New Job Capacity Checker dry-run evaluation vs confirmed scheduling, urgent alternative machine recommendations, and RBAC read/write boundaries for operators vs planners.
- **Mandatory Acceptance Scenario (`test_scheduling_and_acceptance.py`)**: 50h job on `M2` → 30h completed → paused → 5h urgent job → urgent completed → original resumed with 30h completed & 20h remaining preserved, separate execution sessions, and automatic report regeneration.
- **Concurrency & Overlap Prevention**: API `409 Conflict` and SQLite/PostgreSQL partial unique index `uq_active_session_per_machine`.
- **Nested Urgent Interruptions & Breakdowns**: Multi-level interruption chain and machine breakdown handling.
- **Overrun Preservation & Authorized Corrections**: Overruns preserved without truncation; operator negative adjustments blocked; supervisor corrections require reason.
- **Capacity, Compatibility, Holidays, Leap Year & Overnight Shifts**: Validates Feb 29 (leap year), Sunday 0h, holiday overrides, and RBAC permission boundaries.
- **Excel, CSV & Import (`test_reporting_and_import.py`)**: Verifies `Monthly Planning` + `UTILIZATION` sheets, dynamic machines (`M6`), UTF-8 BOM, flattened `YYYY-MM-DD_M#` headers, formula-injection neutralization, stale report `409` protection, dry-run Excel import with `#REF!` rejection, and actual company workbook import.
- **Dashboard, SSE & Security (`test_dashboard_and_resilience.py`, `test_realtime_broker.py`, `test_security.py`)**: Argon2 hashing, invalid logins, role denials, search escaping, SSE commit-after-publish broker tests, and report failure resilience.

## 2. Running Frontend Build & Tests
```powershell
cd frontend
npm run build
npm test
```
Verifies strict TypeScript compilation (`tsc -b`), Vite production bundling (`dist/`), and Vitest + React Testing Library component checks.

## 3. Running Multi-Session Playwright Browser E2E Verification
Run outside the sandbox (local port binding on `8011` and `5179` using an isolated SQLite database `storage/machinaiq_e2e_browser.db`):
```powershell
.\backend\.venv\Scripts\python.exe -u .\scripts\e2e_browser_verify.py
```
Verifies common Capacity-First navigation across independent Operator and Planner Chrome contexts, Capacity Dashboard KPIs, Machine Capacity calendar, New Job Capacity Checker evaluation, Monthly Planning table, cross-browser SSE live timer sync (`HH:MM:SS`), page reload recovery, duplicate start `409` rejection, backend restart SSE recovery, pause/resume/complete workflow, and logout.

