# MachinaIQ_Sync — Windows Desktop Two-Way Excel Synchronizer Guide

## 1. Overview

`MachinaIQ_Sync` is a lightweight Windows desktop companion application that keeps a local Microsoft Excel (`.xlsx`) or CSV (`.csv`) Master Schedule synchronized two-way with MachinaIQ (`https://machinemq.onrender.com` or a local server) without exposing PostgreSQL credentials.

## 2. Features Implemented

- **Two-Way File Synchronization**: Detects saved local Excel/CSV edits via `watchdog` + configurable polling and pushes validated changes to `/api/v1/sync/push`; pulls web/operator updates automatically back into the local spreadsheet.
- **Exact 9-Column Client Layout**: Preserves `Sheet1` Row 2 headers (`Sr no `, `Job order no`, `Item description`, `Item no `, `Required hr`, `Completed hrs`, `Balance Hrs`, `Work status`, `Machine name `), live Excel `Balance Hrs` formula (`=MAX(0,E{r}-F{r})`), and active machine/status dropdowns (`_Lists`).
- **Excel Lock Detection & Safe Atomic Writes**: Checks `~$filename` lock files and OS exclusive file locks so unsaved open Excel workbooks are never overwritten. Writes atomically via temporary sibling file replacement.
- **Automatic Backups**: Saves timestamped backups under `MachinaIQ_Sync_Backups/` next to your workbook (keeps latest 20 copies).
- **Offline Retry Queue & Exponential Backoff**: Stores unsent sync payloads in `%LOCALAPPDATA%\MachinaIQ_Sync\sync_state.db` with idempotency keys (`sync_operation_logs`) so network outages or Render free-tier sleep recovery never duplicate or lose changes.
- **Conflict Detection & Active Timer Protection**: Never overwrites active `RUNNING` timer records or silently drops conflicting website edits; creates explicit `Sync Conflicts` resolvable in **Settings** (`Keep Server` / `Apply Local Excel`).
- **Safe Row Deletion Policy**: Removing a row in Excel never deletes a database job automatically; instead, `MachinaIQ_Sync` highlights the missing job and requires explicit confirmation before cancelling.
- **Revocable Tokens & Optional Windows Autostart**: Uses hashed `X-Sync-Token` credentials (revocable anytime from **Settings**) and optional `HKCU\...\Run` startup launch (`--minimized` to system tray).

## 3. Building `MachinaIQ_Sync.exe` (PyInstaller)

From the repository root on Windows 10/11 (Python 3.11+):

```powershell
python -m venv sync_client\.venv
.\sync_client\.venv\Scripts\pip.exe install -r sync_client\requirements.txt
.\sync_client\.venv\Scripts\python.exe sync_client\build_exe.py
```

The standalone executable is generated at (`18,271,271 bytes`, SHA-256 `9FD48C9FA784E76BF3AC914B6E52E28BF7084F0B166BEF9E965569708F895FCA`, Windows 10/11 64-bit `x86_64`):

`sync_client\dist\MachinaIQ_Sync.exe`

Smoke verify without launching the tray GUI:

```powershell
.\sync_client\dist\MachinaIQ_Sync.exe --check
```

## 4. Setup on Shop Floor / Planning Windows PC

1. Open MachinaIQ in your browser and go to **Settings** -> **Windows Desktop Two-Way Sync**.
2. Enter a client label (e.g. `Planning Desk PC`) and click **Generate Sync Token**. Copy the token immediately (it is displayed once).
3. Copy `MachinaIQ_Sync.exe` to a permanent user-writable folder such as `%LOCALAPPDATA%\Programs\MachinaIQ_Sync\MachinaIQ_Sync.exe` (no Windows Administrator privileges required) or a dedicated folder in Documents.
4. Launch `MachinaIQ_Sync.exe`:
   - **Server URL**: `https://machinemq.onrender.com` (or your LAN URL)
   - **Sync Token**: Paste the copied `miq_sync_...` token
   - **Local Excel/CSV**: Browse to your local `Master_Schedule_2026_12.xlsx` (or pick a new path and click **Sync Now** to pull the initial live workbook from MachinaIQ)
   - **Sync Interval (sec)**: Default `15` seconds
   - Optionally check **Start automatically with Windows**
5. Click **Save Config**, then **Sync Now**, then **Minimize to Tray** to run silently in the Windows notification tray.

## 5. Daily Operator & Planner Workflow

- Edit required hours, descriptions, machines, or add new jobs in Microsoft Excel and press `Ctrl+S` (**Save**). When Excel releases its save lock, `MachinaIQ_Sync` validates and uploads the changes.
- When operators record machining progress or pause/complete urgent jobs on the web workspace, those updates sync back to your local workbook automatically once Excel does not hold an unsaved write lock.
- To resolve two-sided edits, open **Settings -> Pending Two-Way Sync Conflicts** in the web browser and choose **Keep Server** or **Apply Local Excel**.
