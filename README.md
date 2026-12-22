# MachinaIQ — Machine Shop Capacity Planning & Production Scheduling System

MachinaIQ is a centralized, web-based **Machine Capacity Calculation and Production Planning System** for mechanical manufacturing companies. Built with HTML5, CSS3, JavaScript (ES6+), React.js, Vite, FastAPI, SQLAlchemy, Alembic, and PostgreSQL, it replaces manual Excel capacity spreadsheets with real-time shared planning and automated Excel/CSV report generation.

## Core Capabilities

- **Zero-Login Shared Workspace**: Opening MachinaIQ navigates directly to the Capacity Dashboard (`/`). Every employee views and works against the exact same centralized database and 17 functional views (no individual accounts, roles, or separate dashboards).
- **Standalone Dynamic Empty Database**: Starts with **0 machines**, **0 jobs**, **0 allocations**, and **no Excel dependency**. Add any number of machines with custom working hours, calendars, and shifts directly in the browser.
- **Capacity Calculation Engine**: Interval-union downtime calculations prevent double-counting across overlapping maintenance, breakdowns, and holidays, distinguishing Gross Capacity, Net Available Capacity, Allocated Hours, Confirmed Productive Hours, Unallocated Capacity, Remaining Workload, Planned Utilization %, and Actual Utilization %.
- **New Job Capacity Checker (`/capacity-checker`)**: Evaluates compatible machines, earliest available slots, estimated completion dates, shortages, and overload risk before committing a new job.
- **Urgent Job Interruption Workflow (`/urgent` & `/operator`)**: Safely pauses an active job (preserving confirmed hours and remaining workload), schedules/runs urgent work with setup time, and resumes the original job cleanly with full execution history.
- **Production Planning, Gantt & Calendar (`/planning`, `/schedule`, `/calendar`)**: Interactive `Date × Machine` monthly grid with overload protection, Gantt timeline, holidays, shifts, and downtime resolution.
- **Automatic Excel & CSV Generation (`/reports`)**: Generates `Master_Schedule_YYYY_MM.xlsx`, `Monthly_Planning_YYYY_MM.csv` (Flattened & Multi-Row profiles), `Utilization_YYYY_MM.csv`, and `Normalized_Allocations_YYYY_MM.csv` from database state, storing report blobs in PostgreSQL (`generated_reports.content_bytes`) so downloads survive ephemeral container restarts. Excel import (`/import`) remains strictly optional.
- **Real-Time Multi-Browser Synchronization**: Server-Sent Events (`/api/v1/events/stream`) push database changes across open browsers with automatic reconnect replay (`Last-Event-ID`).

## Preserved Application Pages (17 Routes)

1. Capacity Dashboard (`/`)
2. Shop Overview (`/live-overview`)
3. Machines (`/machines`)
4. Machine Capacity (`/machine-capacity`)
5. Capacity Checker (`/capacity-checker`)
6. Tool Jobs (`/jobs`)
7. Production Planning (`/planning`)
8. Gantt Schedule (`/schedule`)
9. Operator Workspace (`/operator`)
10. Paused Jobs (`/paused`)
11. Urgent Jobs (`/urgent`)
12. Capacity Calendar (`/calendar`)
13. Machine Utilization (`/utilization`)
14. Reports (`/reports`)
15. Excel Import (`/import`)
16. Audit Logs (`/audit`)
17. Settings (`/settings`)

> **Important Security Notice:** Because individual authentication and user roles were intentionally removed per project specification, anyone who has the deployed URL can view and modify production data, and individual user attribution is unavailable (actions are logged under `"workspace"`). Do not host confidential company data on a public unauthenticated URL without adding access protection (e.g., Render IP/basic auth proxy or VPN/reverse-proxy restriction).

## Local Quick Start (Windows PowerShell)

```powershell
.\start_machinaiq.ps1
```

Stop local background processes (`8000` / `5173`):

```powershell
.\stop_machinaiq.ps1
```

### Manual Local Development & Test Commands

```powershell
# Backend database migrations
cd backend
.\.venv\Scripts\alembic.exe upgrade head

# Backend Pytest suite (30 tests)
.\.venv\Scripts\pytest.exe -v

# Start backend dev server
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload

# Frontend build & unit tests (in another terminal)
cd ..\frontend
npm run build
npm test
npm run dev
```

## Documentation & QA Reports

- Deployment Guide (Render Free + Neon Free PostgreSQL): [FREE_DEPLOYMENT_GUIDE.md](file:///C:/Users/choug/OneDrive/Desktop/MachinaIQ/FREE_DEPLOYMENT_GUIDE.md)
- User Manual: [USER_MANUAL.md](file:///C:/Users/choug/OneDrive/Desktop/MachinaIQ/USER_MANUAL.md)
- Database Backup & Restore: [DATABASE_BACKUP_RESTORE.md](file:///C:/Users/choug/OneDrive/Desktop/MachinaIQ/DATABASE_BACKUP_RESTORE.md)
- Development Progress: [PROGRESS.md](file:///C:/Users/choug/OneDrive/Desktop/MachinaIQ/PROGRESS.md)
- QA & Readiness Reports: `testing_reports/` (`FINAL_QA_REPORT.md`, `DATABASE_VERIFICATION_REPORT.md`, `PRODUCTION_READINESS_REPORT.md`, `DEPLOYMENT_CHECKLIST.md`, `KNOWN_ISSUES.md`, `CLEANUP_REPORT.md`, `Test_Results.xlsx`)
- Technical References: `docs/` (`WORKBOOK_ANALYSIS.md`, `DATABASE_DESIGN.md`, `SCHEDULING_ENGINE.md`, `REPORT_FORMAT.md`, `CSV_SCHEMA.md`, `ARCHITECTURE.md`, `API_DOCUMENTATION.md`)
