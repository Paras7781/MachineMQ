# MachinaIQ Software Requirements Specification

## 1. Purpose
MachinaIQ replaces manual Excel-based machine shop scheduling with a centralized, multi-user, real-time web application backed by PostgreSQL, providing deterministic machining-hour tracking, urgent interruption workflows, capacity planning, utilization analytics, and automated Excel/CSV master schedule generation.

## 2. Core Functional Requirements

### FR-1: Master Data & Configuration
- Dynamic machine management (`M1..Mn`), categories, specifications, dimensions, supported operations, daily capacity, location, operational status (`IDLE`, `RUNNING`, `SETUP`, `MAINTENANCE`, `BREAKDOWN`, `OFFLINE`), and soft deactivation.
- Tool/Job master with unique job numbers, serial numbers, tool names/numbers, operation types, required/completed/remaining hours (in integer minutes), compatible machines, priority (`LOW`, `NORMAL`, `HIGH`, `URGENT`), status (`PENDING`, `SCHEDULED`, `RUNNING`, `PAUSED`, `COMPLETED`, `CANCELLED`), deadlines, setup hours, and extensible `job_operations`.

### FR-2: Capacity Calendar & Shifts
- Configurable shifts (including overnight shifts and break deductions), company/public holidays, special working days, planned maintenance windows, and capacity exceptions.
- Authoritative capacity formulas:
  - `Remaining = max(0, Required - Completed)`
  - `Daily Planned Load = sum(planned allocations for machine on date)`
  - `Available Capacity = working shift capacity adjusted by holidays, maintenance, exceptions`
  - `Balance Capacity = Available Capacity - Daily Planned Load` (negative = `OVERLOAD`)
  - `Planned Utilization = (Planned Load / Available Capacity) * 100` (uncapped; `N/A` if capacity == 0)
  - `Actual Utilization = (Actual Productive Machining / Available Capacity) * 100`
  - Monthly utilization computed from monthly totals (`total_hours / total_available_capacity * 100`).

### FR-3: Manual Production Scheduling & Queue Management
- Planners assign jobs to compatible machines, reorder machine queues, allocate daily planned hours, and view an interactive machine-wise Gantt chart (Daily/Weekly/Monthly views, zoom, planned vs actual, drag/reposition with preview).
- Automatic conflict detection: machine compatibility, overlapping execution, holiday/maintenance windows, missed deadline warnings, overload detection.

### FR-4: Job Execution, Pause, Urgent Interruption & Resume
- Atomic state machine supporting `Start`, `Update Progress`, `Pause` (requires safe-stop confirmation + reason), `Insert Urgent Job` (with setup/changeover, preview of downstream shifts, multiple/nested interruptions), `Resume` (preserving prior completed/remaining hours), `Complete`, `Report Breakdown`, and `Cancel`.
- Independent `job_execution_sessions` and `job_interruptions` records preventing duplicate hour counting.
- Database-level locking and constraints preventing simultaneous active execution on the same machine.

### FR-5: Role-Based Access Control & Audit Trail
- Five core roles: `Administrator`, `Production Planner`, `Machine Operator`, `Supervisor`, `Management / Viewer`.
- Backend enforcement on all endpoints.
- Immutable `audit_logs` capturing actor, action, entity, before/after JSON snapshots, reason, approval, and correlation ID (excluding secrets).

### FR-6: Automated Excel, CSV & Analytical Reporting
- Automatic asynchronous generation via durable DB outbox (`report_generation_jobs`) with debouncing, atomic replacement, versioned history (`storage/reports/YYYY/MM/latest` and `history`), and error isolation.
- Excel (`Monthly Planning`, `UTILIZATION`), CSV (`Monthly_Planning_YYYY_MM.csv`, `Utilization_YYYY_MM.csv`, normalized allocation CSV), ZIP bundle, and operational analytics reports.
- Excel import wizard with dry-run preview, validation errors, duplicate detection, and transactional commit.

### FR-7: Real-Time Synchronization & Notifications
- Server-Sent Events (SSE) / WebSockets broadcasting job, schedule, machine, and report events across connected company PCs.
- Persistent in-app notifications for urgent jobs, paused jobs awaiting resume, overloads, missed deadlines, breakdowns, conflicts, and report status.

