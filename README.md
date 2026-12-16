# MachinaIQ — Machine Shop Capacity Planning and Production Scheduling System

MachinaIQ is an on-premise, multi-user **Machine Shop Capacity Planning and Production Scheduling System** built around a **Capacity-Planning-First Architecture** for mechanical manufacturing companies.

## Key Capabilities
- **Capacity Dashboard (Default Homepage)**: Centralized view of Daily, Weekly, Monthly, and Custom date-range machine capacity (`Gross Capacity`, `Net Available Capacity`, `Allocated Machining Hours`, `Confirmed Productive Hours`, `Unallocated Capacity`, `Remaining Job Workload`, `Planned & Actual Utilization %`, `Overloaded / Underutilized` machines, and upcoming job completion dates).
- **Machine-Wise Capacity Engine**: Interval-union downtime calculation preventing double-counting across overlapping maintenance, breakdowns, and holidays, plus per-machine date-wise capacity calendars (`Daily`, `Weekly`, `Monthly`, `Custom`, safe zero-capacity handling).
- **New Job Capacity Checker**: Pre-commitment feasibility evaluator checking compatible machines, earliest open slots, estimated completion dates, shortages, overload risk, and recommended machine assignment before confirmation.
- **Common Machine-Centric Navigation**: All authenticated employees share the unified 13-item navigation (`Capacity Dashboard`, `Machine Capacity`, `Tool Jobs`, `Capacity Checker`, `Production Planning`, `Machine Schedule`, `Capacity Calendar`, `Urgent Jobs`, `Machine Utilization`, `Live Production`, `Reports`, `Excel Import`, `Settings`), while backend RBAC strictly enforces write/admin/correction/approval permissions.
- **Urgent Interruption & Capacity Adjustment Preview**: Safely pause active jobs, inspect affected machines, date-wise capacity impact, impacted deadlines, and ranked **alternative compatible machines** to avoid unnecessary delays.
- **Supporting Live Production Workspace (`HH:MM:SS`)**: Server-authoritative timer and SSE multi-PC sync for operator-reported execution tracking (never auto-confirms productive hours or auto-completes jobs).
- **Automated Excel & CSV Generation**: Reproduces the company's workbook format (`Master_Schedule_YYYY_MM.xlsx`) plus `Monthly_Planning_YYYY_MM.csv`, `Monthly_Planning_YYYY_MM_MultiRow.csv`, `Utilization_YYYY_MM.csv`, and `Normalized_Allocations_YYYY_MM.csv`.

## Quick Start (Local Development — Windows PowerShell)

### Simple Windows startup
From the project root:
```powershell
.\start_machinaiq.ps1
```
This checks migrations and ports, starts the backend and frontend, verifies backend readiness, and opens the browser.
To stop processes started on ports 8000 and 5173:
```powershell
.\stop_machinaiq.ps1
```

### 1. Backend Setup & Database Migrations
```powershell
cd backend
.\.venv\Scripts\alembic.exe upgrade head
cd ..
```

### 2. Create First-Run Administrator & Optional Dev Seed Data
```powershell
# Interactive Administrator setup
.\backend\.venv\Scripts\python.exe .\scripts\bootstrap_admin.py --username admin --employee-id EMP-001 --full-name "System Administrator"

# Optional, explicitly confirmed development-only sample machines (M1-M5) & jobs (A-J)
.\backend\.venv\Scripts\python.exe .\scripts\seed_dev.py --confirm-demo-data
```

### 3. Start Backend & Frontend
```powershell
# Terminal 1 (Backend API + Report Worker)
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload

# Terminal 2 (Frontend Vite Dev Server)
cd frontend
npm run dev
```

### 4. Run Automated Tests
```powershell
# Backend tests (Pytest)
cd backend
.\.venv\Scripts\pytest.exe -v

# Frontend build & unit tests
cd ..\frontend
npm run build
npm test
```

## Documentation Index
See `docs/` for complete specifications, installation manuals (Windows & Ubuntu Linux), backup/restore runbooks, security guidelines, and user/admin guides.

