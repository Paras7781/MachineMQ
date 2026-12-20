# MachinaIQ — Client Handover Package & User Guide

**Application Name:** MachinaIQ (Machine Capacity Planning & Production Scheduling System)  
**Company Timezone:** `Asia/Kolkata` (`IST`)  
**Website URL:** `https://machinemq.onrender.com`  
**Desktop Companion:** `MachinaIQ_Sync.exe` (`18,263,308 bytes`, SHA-256 `8899E87D1E00C7AD757EBE74A3767AA6A728B97576FAF1226A5CDD0BA81DB1A3`)  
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
5. **Capacity Checker (`/capacity-checker`):** Enter **Job Order**, **Required Specifications (Category)** dropdown, **Available Machines** dropdown, hours, setup hours, earliest start, and delivery deadline to simulate feasibility and estimated completion before saving. Explicitly warns when a deadline cannot be met (`Best Available — Deadline Not Met`) and requires late-delivery confirmation before saving.
6. **Tool Jobs (`/jobs`):** Create, search, filter, assign, revise estimates, complete, pause/resume, archive, or safely delete jobs; clearly shows required, completed, balance, and `+Xh overrun` hours.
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

### B. Job Management, Capacity Checker & Planning
1. Open **Capacity Checker**, enter **Job Order**, select **Required Specifications (Category)**, choose **All Eligible** or a specific **Available Machine**, enter required/setup hours and dates, and click **Check Capacity**.
2. Review recommended machines, available slots, shortfall, and estimated completion date (nothing is saved to the database until you click **Confirm & Schedule**). If the deadline cannot be met, check the late-delivery acknowledgment box before confirming.
3. Monitor missed/unallocated work in **Production Planning** under **Future Planned Hours** and **Unallocated Hours**. Completed hours are never lost or doubled when rescheduling, and overruns (`completed > required`) stop extra future scheduling while preserving actual logged hours.

### C. Urgent Job Interruption & Automatic Resume
1. Suppose Job A (`100h` required) has `30h` completed (`70h` remaining) and is running on Machine M1.
2. Insert a `20h` **Urgent Job** via **Urgent Jobs** (or Operator Workspace): Job A safely pauses with `30h` completed and `70h` remaining preserved, and the urgent job moves to the top of M1's queue.
3. Run and **Complete** the urgent job on M1.
4. Confirm physical machine readiness (`physical_readiness_confirmed`): Job A automatically resumes/unlocks for execution with its exact **`70h` remaining**, and **Production Planning** recalculates M1's future schedule around both jobs.

### D. Reports & Exports
- Open **Reports** to regenerate or download:
  - Client 9-column Excel (`.xlsx`) & CSV (`.csv`) schedules (`Sr no`, `Job order no`, `Item description`, `Item no`, `Required hr`, `Completed hrs`, `Balance Hrs`, `Work status`, `Machine name`)
  - Detailed monthly planning `.xlsx`, `.csv` (Flattened / Multi-Row), Utilization `.csv`, or full `.zip` bundle
- Reports regenerate automatically when production/planning data changes and are cached durably in PostgreSQL so they remain downloadable after server restarts.

---

## 4. `MachinaIQ_Sync.exe` — Windows Desktop Installation & Setup (No Developer Tools Needed)

### System Requirements
- **Operating System:** Windows 10 (64-bit) or Windows 11 (64-bit `x86_64`)
- **Prerequisites:** **None** (no Python, Node.js, PostgreSQL, Git, source code, or Administrator privileges required). Microsoft Excel is optional for `.xlsx` editing; `.csv` files work with or without Excel.

### Installation Steps
1. Create a normal folder in your user profile, e.g., `%LOCALAPPDATA%\Programs\MachinaIQ_Sync\` (press `Win+R`, type `%LOCALAPPDATA%\Programs`, click **OK**, create folder `MachinaIQ_Sync`).
2. Copy `MachinaIQ_Sync.exe` (`18,263,308 bytes`) into that folder. *(If Windows SmartScreen shows "Windows protected your PC" on first unsigned launch, click **More info** -> check publisher/file checksum -> **Run anyway**; do not disable Windows Defender.)*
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
