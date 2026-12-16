# System Assumptions and Open Decisions

## 1. Operational & Scheduling Assumptions
1. **Default Timezone**: `Asia/Kolkata` (IST, UTC+05:30), configurable per company in `companies.timezone` and `application_settings`.
2. **Default Working Schedule**: Monday through Saturday = 22.00 available machining hours per day (1,320 minutes); Sunday = 0.00 hours (holiday). Configurable per machine via shift assignments, holidays, and capacity exceptions.
3. **Time Precision**: All machining durations, planned allocations, setup durations, and completed progress are stored internally as **integer minutes** (`*_minutes`) to eliminate IEEE-754 floating-point drift, and exposed in APIs/UI as decimal hours (rounded to 2 decimal places) alongside exact minutes where needed.
4. **Single Active Execution Session per Machine**: A machine can have at most **one** `RUNNING` (or `SETUP`) execution session at any instant, enforced at both the application transaction layer (row-level locking) and database schema layer (unique partial index).
5. **Planner-Approved Rescheduling Default**: When inserting an urgent job or reordering a machine queue, the scheduling engine computes a non-destructive preview of impacted segments and daily allocations and requires explicit planner/supervisor confirmation before committing schedule shifts.
6. **Overload Policy**: Controlled overload planning (`planned_load > available_capacity`) is blocked by default unless the user explicitly checks `allow_overload` (requiring Planner/Supervisor/Admin role) and provides a non-empty reason recorded in the audit log.
7. **Partially Completed Imports**: Imported jobs where `0 < completed < required` are imported as `PAUSED` (if prior progress exists) or `SCHEDULED`, **never** automatically `RUNNING`, because active machine execution requires live operator confirmation.
8. **Overruns**: If an operator records actual machining hours exceeding estimated required hours, the system preserves the actual completed minutes, sets `remaining_minutes = 0`, marks `is_overrun = True` with `overrun_minutes = completed - required`, and logs an audit/notification event rather than truncating actual work.

## 2. Technical & Deployment Assumptions
1. **Reference Workbook Pending**: `reference/Master schedule for machine shop 20261118.xlsx` was absent at build time. Excel generation uses the verified specification layout and supports drop-in template mapping once provided.
2. **Single Company per Deployment (Extensible)**: Initial deployment uses one default company record (`companies` table), while keeping `company_id` foreign keys on core entities for future multi-site/multi-company expansion.
3. **Zero Internet Dependency**: All frontend fonts, icons, styles, and scripts are bundled in the Vite production build; no external CDNs or paid APIs are called.
4. **Local Network Deployment**: Production runs behind Nginx on Docker Compose (Linux Ubuntu Server or Windows Docker Desktop / WSL2), serving HTTP/HTTPS on LAN (e.g., `https://machinaiq.company.local`).

