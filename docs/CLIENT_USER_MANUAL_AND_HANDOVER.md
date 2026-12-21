# MachinaIQ — Client Handover Package & User Guide

**Application Name:** MachinaIQ (Machine Capacity Planning & Production Scheduling System)  
**Company Timezone:** `Asia/Kolkata` (`IST`)  
**Website URL:** `https://machinemq.onrender.com`  
**Primary Schedule Editing:** **In-Application Spreadsheet View** *(inside **Tool Jobs -> Spreadsheet View** — works directly in any web browser with no local Excel or desktop software required)*  
**Optional Legacy Desktop Companion:** `MachinaIQ_Sync.exe` *(optional legacy tool retained for teams that still wish to edit local `.xlsx`/`.csv` files)*  
**Blank Client Schedule Templates:**
- Excel (`.xlsx`): [Master_Schedule_Client_Template.xlsx](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/templates/Master_Schedule_Client_Template.xlsx) *(also downloadable anytime from **Reports** inside MachinaIQ)*
- CSV (`.csv`): [Master_Schedule_Client_Template.csv](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/docs/templates/Master_Schedule_Client_Template.csv)

---

## 1. Access, Password Security & Shared Workspace Model

- MachinaIQ uses **one shared company workspace passcode** rather than separate employee accounts or passwords. All staff access the same 17 company-wide pages and live production state.
- **First Visit:** Open `https://machinemq.onrender.com` and enter your company **Workspace Passcode**. Your browser saves a secure encrypted `HttpOnly` session cookie.
- **Changing the Passcode:** Authorized planners can lock/unlock or update the passcode from **Settings -> Workspace Security** (minimum 4 characters; 12+ characters recommended). *(Note: If your administrator enforces `WORKSPACE_PASSCODE` from hosting settings, ask your administrator to rotate it there.)*
- **Important:** Do not share the workspace passcode or desktop Sync Tokens outside authorized shop personnel.

---

## 2. All 17 Application Pages (Quick Reference)

1. **Capacity Dashboard (`/`):** Total daily/weekly/monthly gross capacity, maintenance/holiday deductions, net capacity, allocated hours, confirmed productive hours, remaining job workload, unallocated capacity, utilization %, and machine/shortage alerts.
2. **Shop Overview (`/live-overview`):** Company-wide real-time machine & job board showing running timers, next queued jobs, completed hours, and urgent alerts across all devices.
3. **Machines (`/machines`):** Add/edit/archive/delete machines, manage **Machine Categories** & **Machine Families** (`OKUMA-01`, `OKUMA-02`, ... auto-generated sequentially), configure daily working hours & specifications.
4. **Machine Capacity (`/machine-capacity`):** Detailed per-machine gross hours, maintenance/breakdown deductions, net capacity, allocated/confirmed hours, remaining availability, and date-wise capacity calendar.
5. **Capacity Checker (`/capacity-checker`):** Pick an **existing active job** from the searchable **Job Order** dropdown (auto-fills **remaining machining hours**, item description, machine, setup hours, and avoids duplicate job creation) OR choose **`+ Create new job order`** to simulate a brand-new order. Select **Required Specifications (Category)**, **Available Machines**, dates, and click **Check Capacity & Feasibility**. Explicitly warns when a deadline cannot be met (`Best Available — Deadline Not Met`) and requires late-delivery confirmation before saving.
6. **Tool Jobs (`/jobs`):** Switch cleanly between **Job Master** and the Excel-like **Spreadsheet View** tab using the exact 9-column client format (`Sr no`, `Job order no`, `Item description`, `Item no`, `Required hr`, `Completed hrs`, `Balance Hrs`, `Work status`, `Machine name`). Supports direct cell editing, multi-cell copy/paste, keyboard navigation, undo/redo, live auto-save, conflict warnings, Excel/CSV import preview, and direct XLSX/CSV downloads.
7. **Production Planning (`/planning`):** Automatic and manual daily loading grid showing date-wise allocations, **Future Planned Hours**, **Unallocated Hours**, carry-forward recalculation, and locked allocation protection.
8. **Gantt Schedule (`/schedule`):** Visual timeline of machine segments across dates with reschedule controls.
9. **Operator Workspace (`/operator`):** Machine-by-machine queue (`RUNNING > URGENT pending > URGENT paused > PAUSED > NORMAL/LOW`), live server-authoritative `HH:MM:SS` timers synchronized across computers, safe pause confirmation, resume readiness confirmation, job completion, and breakdown reporting. *(Software tracks execution timestamps and alerts only; operators physically start/stop machines.)*
10. **Paused Jobs (`/paused`):** Filtered view of paused jobs (including jobs awaiting physical readiness confirmation after an urgent interruption).
11. **Urgent Jobs (`/urgent`):** Insert priority urgent jobs onto a machine, safely pausing any active normal job without losing completed progress, and track interrupted work.
12. **Capacity Calendar (`/calendar`):** Manage working shifts (with net break deductions and overnight validation), machine shift assignments, holidays, special working days, overtime/reduced capacity exceptions, and planned maintenance/breakdown intervals (in `IST`).
13. **Machine Utilization (`/utilization`):** Planned vs actual utilization analytics across daily, weekly, and monthly views.
14. **Reports (`/reports`):** Download Master Schedule Excel (`.xlsx`), Flattened/Multi-Row Planning CSV, Utilization CSV, ZIP bundle, Client 9-column `.xlsx`/`.csv` schedules, blank templates, and report history.
15. **Excel Import (`/import`):** Optional manual upload and preview/import of spreadsheets when migrating batches outside `MachinaIQ_Sync.exe`.
16. **Audit Logs (`/audit`):** Read-only tamper-evident audit history of creations, edits, deletions, manual hour corrections, pauses/resumes, and security updates.
17. **Settings (`/settings`):** Application preferences, shared **Workspace Security** passcode management, **Windows Desktop Two-Way Sync** client token management (`Generate Sync Token` / `Revoke`), sync conflict resolution (`Keep Server` / `Apply Local`), and sync logs.

---

## 3. Core Workflows

### A. Machine Management & Automatic Codes
1. Go to **Machines -> Add Machine**.
2. Choose an existing **Machine Family** (e.g., `Okuma`) or select **`+ New Machine Type`** to create a family.
3. MachinaIQ automatically assigns the next sequential code (e.g., `OKUMA-01`, `OKUMA-02`, `OKUMA-03`) without duplicates or altering existing codes.
4. Set **Category**, **Daily Working Hours**, and specs, then save.
5. **Deletion Safety:** Unused machines can be deleted cleanly; machines with historical production records are archived so past hours and audit history remain intact. Running/active job dependencies block unsafe deletion until resolved.

### B. In-Application Spreadsheet View (Recommended — No Local Excel Needed)
Open **Tool Jobs** and click the **Spreadsheet View** tab. Every row reads and writes directly to the central MachinaIQ database — changes appear immediately on **Production Planning**, **Capacity Dashboard**, **Gantt Schedule**, **Operator Workspace**, **Reports**, and **Audit Logs** (and edits made on those pages push back into the open spreadsheet automatically).

![In-Application Spreadsheet View](screenshots/spreadsheet/01_spreadsheet_view_grid.png)

- **Exact 9-Column Format:** `Sr no` (frozen left, automatic), `Job order no`, `Item description`, `Item no`, `Required hr`, `Completed hrs`, `Balance Hrs` (auto-calculated, displays `+Xh` badge for overruns), `Work status` (dropdown), `Machine name` (dropdown of active website machines).
- **Direct Editing & Navigation:** Click any cell to select; double-click or start typing to edit. Use `Tab`/`Shift+Tab`, `Enter`, `Escape`, and arrow keys to move like Excel. Drag column header borders to resize. Click column headers to sort; use the search bar, status dropdown, machine dropdown, or **Show cancelled** checkbox to filter.
- **Add, Copy/Paste & Undo/Redo:**
  - Click **Add Row** to insert a blank row.
  - Hold `Shift+Click` to select multiple cells, press `Ctrl+C` to copy (tab-separated values), and `Ctrl+V` to paste single or multiple rows/columns directly from Excel or another tab (extra rows are added automatically).
  - Click **Undo (`Ctrl+Z`)** or **Redo (`Ctrl+Y`)** to revert uncommitted changes.
- **Auto-Save Status Indicator (Top Right):**
  - Green **Saved at ...** — all changes persisted to the central database.
  - Blue **Saving ...** — writing to the database.
  - Red **Validation error / Failed to fetch** — failed rows are highlighted inline with the exact reason and a **Retry Save** button (failed edits are never shown as Saved).
  - Amber **Conflict detected** — another user or page modified the same job simultaneously. Choose **Use Server Version** (discard your stale edit) or **Keep My Edit** (force-overwrite when allowed).
  ![Spreadsheet Concurrent Edit Conflict Banner](screenshots/spreadsheet/02_spreadsheet_conflict_banner.png)
- **`RUNNING` Timer Safety & Deleting Rows:** Active `RUNNING` jobs cannot have their status or completed hours overwritten from the spreadsheet and cannot be deleted while running — pause or complete them first in **Operator Workspace**. Clicking the trash icon opens a confirmation dialog; unused jobs are deleted permanently and jobs with completed hours/history are safely archived.
- **Excel & CSV Import / Export:**
  - Click **Import Excel/CSV**, select an `.xlsx` or `.csv` file, click **Preview & Validate** to inspect valid rows and row-level errors before writing anything, then click **Commit Import**.
  - Click **Export XLSX** or **Export CSV** anytime to download the live 9-column schedule directly from the database.
  ![Import Preview and Validation Modal](screenshots/spreadsheet/03_spreadsheet_import_preview.png)

### C. Capacity Checker — Scheduling Existing Jobs Without Duplicates
1. Open **Capacity Checker**.
2. In the **Job Order \*** searchable dropdown, choose an existing incomplete job (`PENDING`, `SCHEDULED`, `PAUSED`, etc. — completed and cancelled jobs are automatically excluded) to auto-fill its **Remaining Machining Hours** (`Required − Completed`), item details, setup hours, priority, and machine.
3. Click **Check Capacity & Feasibility**, review recommended machines and proposed daily slots, and click **Confirm & Schedule**. MachinaIQ schedules the existing job's **remaining hours** with **zero duplicate job created**.
4. To evaluate a brand-new order instead, select **`+ Create new job order`** and type the new Job Order name.
5. Monitor missed/unallocated work in **Production Planning** under **Future Planned Hours** and **Unallocated Hours**. Completed hours are never lost or doubled when rescheduling, and overruns (`completed > required`) stop extra future scheduling while preserving actual logged hours.

![Capacity Checker Existing Job Selector](screenshots/spreadsheet/04_capacity_checker_existing_job.png)

### D. Urgent Job Interruption & Automatic Resume
1. Suppose Job A (`100h` required) has `30h` completed (`70h` remaining) and is running on Machine M1.
2. Insert a `20h` **Urgent Job** via **Urgent Jobs** (or Operator Workspace): Job A safely pauses with `30h` completed and `70h` remaining preserved, and the urgent job moves to the top of M1's queue.
3. Run and **Complete** the urgent job on M1.
4. Confirm physical machine readiness (`physical_readiness_confirmed`): Job A automatically resumes/unlocks for execution with its exact **`70h` remaining**, and **Production Planning** recalculates M1's future schedule around both jobs.

### E. Reports & Exports
- Open **Reports** to regenerate or download:
  - Client 9-column Excel (`.xlsx`) & CSV (`.csv`) schedules (`Sr no`, `Job order no`, `Item description`, `Item no`, `Required hr`, `Completed hrs`, `Balance Hrs`, `Work status`, `Machine name`)
  - Detailed monthly planning `.xlsx`, `.csv` (Flattened / Multi-Row), Utilization `.csv`, or full `.zip` bundle
- Reports regenerate automatically when production/planning data changes and are cached durably in PostgreSQL so they remain downloadable after server restarts.

---

## 4. Optional Legacy Feature: `MachinaIQ_Sync.exe` (Windows Desktop Sync)

> **Note:** With the built-in **In-Application Spreadsheet View** (**Tool Jobs -> Spreadsheet View**), clients no longer need to install `MachinaIQ_Sync.exe` or maintain local Excel/CSV files. This section is kept for teams that still wish to use the optional desktop companion.

### System Requirements
- **Operating System:** Windows 10 (64-bit) or Windows 11 (64-bit `x86_64`)
- **Prerequisites:** **None** (no Python, Node.js, PostgreSQL, Git, source code, or Administrator privileges required). Microsoft Excel is optional for `.xlsx` editing; `.csv` files work with or without Excel.

### Installation Steps
1. Create a normal folder in your user profile, e.g., `%LOCALAPPDATA%\Programs\MachinaIQ_Sync\` (press `Win+R`, type `%LOCALAPPDATA%\Programs`, click **OK**, create folder `MachinaIQ_Sync`).
2. Copy `MachinaIQ_Sync.exe` (`18,270,822 bytes`) into that folder. *(If Windows SmartScreen shows "Windows protected your PC" on first unsigned launch, click **More info** -> check publisher/file checksum -> **Run anyway**; do not disable Windows Defender.)*
3. Open `https://machinemq.onrender.com` -> **Settings** -> **Windows Desktop Two-Way Sync** -> enter a PC name -> click **Generate Sync Token**, and copy the `miq_sync_...` token immediately.
4. Double-click `MachinaIQ_Sync.exe`:
   - **Server URL:** `https://machinemq.onrender.com`
   - **Sync Token:** Paste your copied `miq_sync_...` token
   - **Local Excel/CSV:** Select your existing 9-column `.xlsx` or `.csv` workbook (or select a destination path using spaces/letters cleanly and click **Sync Now** to pull the initial file from MachinaIQ)
   - **Sync Interval:** `15` seconds (default)
   - Optionally check **Start automatically with Windows** (adds per-user HKCU Run entry with `--minimized`; requires zero admin rights).
5. Click **Save Config**, then **Sync Now**, then **Minimize to Tray**.
- **Uninstallation:** Exit `MachinaIQ_Sync` from the system tray (uncheck **Start automatically with Windows** first if enabled), then delete `MachinaIQ_Sync.exe` and optional folder `%LOCALAPPDATA%\MachinaIQ_Sync\` (settings/queue DB) and `MachinaIQ_Sync_Backups\` beside your workbook.

---

## 5. Backups, Free-Tier Behavior, Release Notes & Troubleshooting

- **Free-Tier Hosting Expectations (Render Free + Neon Free):**
  - After ~15 minutes of inactivity, Render sleeps the web container; the next visit wakes cleanly in **~30–50 seconds** (subsequent requests typically run `<250ms` for normal workloads).
  - Free tiers enforce monthly compute/data transfer quotas and do not guarantee 24/7 zero-downtime SLAs. Never run ad-hoc 10,000-job/6M-cell synchronous exports on Free tier.
- **Data Backups:** Automatic workbook rolling backups (`20` latest copies) are saved inside `MachinaIQ_Sync_Backups\` next to your Excel/CSV file; database backups use Neon snapshots and periodic `pg_dump` exports by your administrator.
- **Release Notes (v2.0 Upgrade Highlights):**
  - Shared Workspace Passcode startup protection + revocable hashed Sync Tokens
  - Machine Families & automatic sequential codes (`OKUMA-01`, `OKUMA-02`, ...)
  - Capacity Checker with **Job Order**, category/machine dropdowns, `Best Available — Deadline Not Met`, late-delivery confirmation & atomic booking
  - Urgent job interruption with readiness confirmation & automatic resume + carry-forward schedule reconciliation
  - Continuous two-way Excel (`.xlsx`) & CSV (`.csv`) synchronization via standalone `MachinaIQ_Sync.exe` with Excel lock protection, offline queue, conflict resolution, and deletion tombstones
  - Safe deletion & historical archival across machines, jobs, categories, families, calendar, reports, and notifications
- **Troubleshooting:**
  - *Excel file not updating while open in Excel:* Save (`Ctrl+S`) and close or release the Excel file lock (`~$` sidecar); `MachinaIQ_Sync` syncs automatically once Excel releases the lock.
  - *`401 Invalid or revoked sync token`:* Generate a new token in **Settings** and paste it into `MachinaIQ_Sync`.
  - *Two-sided edit conflict:* Open **Settings -> Pending Two-Way Sync Conflicts** and choose **Keep Server** or **Apply Local Excel**.
  - *Deleted job won't come back from old Excel copy:* Intentional tombstone protection; create a new Job Order if truly needed.
  - *Duplicate `MachinaIQ_Sync` warning on launch:* One background copy is already running — open it from the Windows system tray icon.

---

## 6. Client Acceptance Checklist

- [ ] Browser opens `https://machinemq.onrender.com`, prompts for **Workspace Passcode**, and blocks unauthenticated API calls.
- [ ] All pre-existing production machines & jobs appear intact after unlocking.
- [ ] All 17 sidebar pages load without errors on desktop and mobile.
- [ ] Creating a test machine from a family generates the next sequential code cleanly.
- [ ] Capacity Checker filters compatible machines by category, flags late deadlines accurately, and schedules cleanly on confirmation.
- [ ] Production Planning updates remaining hours, Future Planned Hours, and Unallocated Hours accurately.
- [ ] Operator Workspace live timer increments across two open browsers via SSE and persists on reload.
- [ ] Downloading `.xlsx` & `.csv` reports and blank 9-column templates from **Reports** succeeds.
- [ ] On the client's own Windows 10/11 PC (with no dev tools), `MachinaIQ_Sync.exe` connects via `X-Sync-Token` and completes two-way `.xlsx` and `.csv` sync + offline recovery.
