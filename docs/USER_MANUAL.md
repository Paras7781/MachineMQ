# MachinaIQ User Manual (Capacity Planning First Edition)

## 1. Logging In & Common Workspace
Open your browser to MachinaIQ (default homepage `/`) and sign in with your **Employee ID** (e.g., `EMP-001`, `EMP-002`, `EMP-003`) or **Username** and password.
All authenticated employees share a unified 13-item machine-centric sidebar:
`Capacity Dashboard`, `Machine Capacity`, `Tool Jobs`, `Capacity Checker`, `Production Planning`, `Machine Schedule`, `Capacity Calendar`, `Urgent Jobs`, `Machine Utilization`, `Live Production`, `Reports`, `Excel Import`, `Settings`.
Backend permissions continue to enforce role-based access for creating/editing schedules, overriding overloads, approving manual hour corrections, and managing users.

## 2. Capacity Dashboard & Machine Capacity
1. **Capacity Dashboard (`/`)**: Switch between **Daily**, **Weekly**, **Monthly**, and **Custom** date ranges to review Total Daily/Weekly/Monthly Capacity, Gross & Net Available Capacity, Allocated Machining Hours, Confirmed Productive Hours, Unallocated Capacity, Remaining Job Workload, Planned & Actual Utilization %, Overloaded/Underutilized counts, and machine-wise tables/charts.
2. **Machine Capacity (`/machine-capacity`)**: Inspect each machine individually (`M1`..`Mn`) including configured daily hours, working days, non-double-counted Maintenance & Breakdown deductions, Net Capacity, Allocated/Productive/Remaining Available hours, upcoming job queue, and Date-Wise Capacity Calendar.

## 3. Evaluating New Jobs (Capacity Checker)
1. Open **Capacity Checker (`/capacity-checker`)** (or click **Check New Job Capacity** on the dashboard).
2. Enter **Tool Name**, **Required Machining Hours**, **Setup Hours**, **Category / Specifications**, **Earliest Start Date**, **Delivery Deadline**, and **Priority**.
3. Click **Check Capacity & Feasibility**. MachinaIQ evaluates every compatible machine, shows available window capacity, earliest open slots, estimated finish date, any shortages or overload risks, utilization impact (`before -> after`), and highlights the **Recommended** machine without saving anything prematurely.
4. Click **Confirm & Schedule on M#** (authorized planners/supervisors/admins) only when ready to commit the job and its daily allocations.

## 4. Production Planners & Urgent Jobs
1. **Tool Jobs (`/jobs`)**: Create tool jobs using hours-driven tracking and inspect/apply supervisor manual hour corrections (with mandatory reason and audit trail).
2. **Production Planning (`/planning`)** & **Machine Schedule (`/schedule`)**: Edit the monthly `Date × Machine` grid or inspect Daily/Weekly/Monthly Gantt timelines.
3. **Urgent Job Insertion (`/urgent-jobs` or Urgent Modal)**: Select the target machine, enter urgent hours/setup and operator safe-stop confirmation, and click **Preview Schedule Impact** to review additional capacity required, 7-day date-wise impact, affected job delivery dates, and **Alternative Compatible Machines** with free capacity before clicking **Commit Urgent Insertion**.

## 5. Supporting Live Production Workspace (`/operator` & `/live-overview`)
1. Open **Live Production (`/operator`)** and select your machine (`M1`..`Mn`).
2. Click **Start Job** to begin the server-synchronized `HH:MM:SS` timer (all hours remain `Operator-Reported`, never auto-confirmed).
3. Click **Update Completed Hours** as machining progresses, **Pause Job** with a reason and safe-stop confirmation when stopping, or **Complete Job** when finished.
4. After an urgent interruption ends, click **Resume Job** and verify setup readiness to resume with preserved remaining hours.
5. Click **Report Breakdown** immediately if a fault occurs; overlap with maintenance windows is merged automatically in capacity calculations without double-counting.

## 6. Reports & Excel Imports
Open **Reports (`/reports`)** to download the synchronized **Master Schedule (.xlsx)**, **Monthly Planning (.csv)** (flattened or multi-row), **Utilization (.csv)**, **Normalized Allocations (.csv)**, or ZIP bundle, and use **Excel Import (`/imports`)** to preview/import legacy company schedules safely.

