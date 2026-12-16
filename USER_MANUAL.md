# MachinaIQ User Manual

## 1. Opening the Shared Workspace
Open your MachinaIQ website URL in any modern browser. **No login is required** — every employee lands directly on the **Capacity Dashboard (`/`)** and shares the same centralized database and all **17 functional pages**:

- **Capacity Dashboard (`/`)**: Gross, Net Available, Allocated, Confirmed Productive, and Unallocated capacity; Remaining Job Workload; Planned & Actual Utilization %; Overloaded/Underutilized counts; and charts across Daily, Weekly, Monthly, or Custom date ranges.
- **Shop Overview (`/live-overview`)**: Machine cards, job distribution, and live machine status overview.
- **Machines (`/machines`)**: Add/edit machines, configure daily working hours (`0–24h`), category, specs, dimensions, and activate/deactivate machines cleanly.
- **Machine Capacity (`/machine-capacity`)**: Per-machine Gross, Maintenance, Breakdown (merged without double-counting), Net Available, Allocated, Productive, Remaining Hours, and date-by-date capacity calendar.
- **Capacity Checker (`/capacity-checker`)**: Evaluate whether a new job fits before committing it — shows compatible machines, open slots, shortages, overload risk, estimated finish date, and **Confirm & Schedule** button.
- **Tool Jobs (`/jobs`)**: Search, filter, create/edit tool jobs in hours, inspect execution history, and apply audited manual hour adjustments with mandatory reasons.
- **Production Planning (`/planning`)**: Monthly `Date × Machine` editable planning grid with overload prevention (override requires explicit checkbox + mandatory reason).
- **Gantt Schedule (`/schedule`)**: Daily, Weekly, and Monthly timeline with Planned, Running, Paused, Urgent, Completed, Holiday, and Breakdown bands plus drag-and-drop rescheduling preview.
- **Operator Workspace (`/operator`)**: Manually reported production tracking (**Start Job**, live server-authoritative `HH:MM:SS` timer, **Update Hours**, **Pause Job**, **Resume Job**, **Complete Job**, and **Report Breakdown**). MachinaIQ is software-controlled — timers never auto-complete a job or auto-confirm hours without employee action.
- **Paused Jobs (`/paused`)** & **Urgent Jobs (`/urgent`)**: Dedicated views for paused jobs and urgent interruption workflows.
- **Capacity Calendar (`/calendar`)**: Configure shifts, overnight shifts, holidays/special working days, capacity exceptions, maintenance, and breakdowns.
- **Machine Utilization (`/utilization`)**: Machine-wise and category-wise Planned vs Actual utilization across Daily/Weekly/Monthly filters.
- **Reports (`/reports`)**: Download latest/historical Excel (`Master_Schedule_YYYY_MM.xlsx`) and CSV (`Monthly_Planning`, `MultiRow`, `Utilization`, `Normalized_Allocations`) or full ZIP bundles.
- **Excel Import (`/import`)**: Strictly optional `.xlsx` preview/import tool.
- **Audit Logs (`/audit`)**: Timestamped change trail for machines, jobs, allocations, pauses, corrections, and settings.
- **Settings (`/settings`)**: Configure automatic report regeneration policy, CSV header profile (`FLATTENED` / `MULTI_ROW`), rescheduling policy, and backup retention metadata.

## 2. Standard Shop-Floor Workflow
1. **Add Machines (`/machines`)**: Click **Add Machine**, enter code, name, category, and daily working hours.
2. **Configure Shifts/Holidays if Needed (`/calendar`)**: Add shifts, holidays, overtime, or maintenance windows.
3. **Create Tool Jobs (`/jobs`)**: Enter required machining hours, compatible machines, and delivery deadline.
4. **Check Capacity & Allocate (`/capacity-checker` & `/planning`)**: Verify available capacity and assign daily planned hours.
5. **Track Production & Urgent Interruptions (`/operator`)**: Click **Start Job** to begin execution; use **Insert Urgent Job** to safely pause the active job (preserving all completed & remaining hours), complete the urgent job, and **Resume** the original job cleanly.
6. **Download Reports (`/reports`)**: Reports auto-regenerate on database changes and can also be generated/downloaded on demand anytime.
