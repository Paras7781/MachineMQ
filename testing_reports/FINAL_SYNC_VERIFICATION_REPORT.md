# MachinaIQ — Final Two-Way Excel/CSV Synchronization Verification Report

**Date:** 2026-12-21 (IST)  
**Verified Production URL:** `https://machinemq.onrender.com`  
**Verified Desktop Executable:** `sync_client\dist\MachinaIQ_Sync.exe`  
**Executable Size:** `19,639,757` bytes  
**Executable SHA-256:** `E3312B3BA52134A968C446BCA9777805E6116B334A0C49D1F74948C93F967CCC`  
**Client Handover Folder:** `offline_bundle\MachinaIQ_Client_Handover\`

---

## 1. Root Causes Identified & Fixed

1. **Whole-sheet push with stale base revisions (`sync_client/sync_engine.py`, `sync_client/local_store.py`, new `sync_client/merge.py`)**
   - **Root Cause:** Previously, any file checksum change (including Excel re-saving an untouched workbook) caused `SyncEngine` to push **every row** with its old `base_revisions`. Whenever the website had edited a row (e.g., `DEMO-261221-001` changed `40h -> 100h`), the next Excel re-save sent `40h` with stale revision and re-created a `PENDING` conflict (reproduced live: conflict ID `2`), blocking website-to-Excel updates even after conflict resolution.
   - **Fix:** Added a persistent `row_snapshots` SQLite table in `local_store.py` and a pure three-way per-row, per-field merge module (`sync_client/merge.py`). Untouched Excel rows never push stale values, simultaneous edits to **different fields** on the same row merge cleanly without conflict, locally deleted rows stay hidden until deletion is confirmed (never silently resurrected), and resolved conflicts never reappear on subsequent `Ctrl+S` re-saves.
2. **Legacy pre-upgrade conflict deadlock (`sync_client/merge.py`)**
   - **Root Cause:** Conflicts recorded before `conflict_local_vals_json` existed in `sync_state.db` could keep a row permanently protected after the user clicked **Keep Server** on the website.
   - **Fix:** When `server_pending_conflicts == 0` and a row key is listed in `pending_conflict_keys_json`, missing `conflict_local_vals` no longer blocks pulling the resolved server value.
3. **Stale cached `assigned_machine` echo (`backend/app/services/sync_service.py`)**
   - **Root Cause:** Reassigning a job's machine via Excel/CSV updated `existing_job.assigned_machine_id` without refreshing `existing_job.assigned_machine` before `get_sync_state()` flushed inside the same SQLAlchemy session, returning the old machine name (`Okoma 1` instead of `Okoma 2`) in the immediate push response.
   - **Fix:** Assigned `existing_job.assigned_machine = matched_machine` (and `job.assigned_machine = target_machine` in `resolve_sync_conflict`) immediately alongside `assigned_machine_id`. *(2-line backend fix; no DB migration required. Optional Render deploy when convenient.)*
4. **Forced "Sync Now" left backed-off offline queue items waiting (`sync_client/local_store.py`, `sync_client/sync_engine.py`)**
   - **Root Cause:** `next_due_queue_item()` always filtered on `next_retry_at <= now`, so clicking **Sync Now** (`force=True`) after an HTTP `429` or offline outage left queued edits un-flushed until backoff expired.
   - **Fix:** Added `ignore_backoff=force` so manual **Sync Now** flushes recovered queued items immediately.

---

## 2. Verification Evidence Executed

| Verification Suite | Result | Details |
| :--- | :---: | :--- |
| **Backend + Sync Pytest (`backend/tests`)** | **PASS** | `80 passed, 0 failed, 1 warning` (upstream Starlette `BlockingPortal` `DeprecationWarning`) in `210.61s` |
| **Frontend Vitest & Production Build (`frontend`)** | **PASS** | `15 passed` (`1.11s` tests / `9.32s` total); `tsc -b && vite build` `0 errors` (`4.75s`) |
| **Standalone EXE (`PATH` stripped of dev tools)** | **PASS** | `MachinaIQ_Sync.exe --check` with `PATH=C:\Windows\System32;C:\Windows` -> `rc=0`, `MachinaIQ_Sync OK` |
| **Real Microsoft Excel `16.0` + Compiled EXE E2E** | **PASS (10/10)** | Verified open Excel live `Required hr` (`40->65h`, `wb.Saved=True`), re-save after website edit (`80h`, 0 conflicts), unsaved edit guard (`wb.Saved=False`), `DEMO-261221-001` conflict + unrelated `DEMO-261221-002` pull (`58h`), `KEEP_SERVER` + no reappearance after `Ctrl+S`, machine reassignment (`SNK`) with no stale echo, Excel reopen persistence (formulas/dropdowns/banner/extra tab), and compiled-EXE two-way CSV (`42h` push + `48h` pull) |
| **Live Production (`https://machinemq.onrender.com`) Read-Only & Open Excel Check** | **PASS** | `/api/health` -> `ok` (`production`); `/api/ready` -> `connected`; `/api/v1/workspace/security` -> `passcode_enabled: true`; invalid `X-Sync-Token` -> `401`; unauthenticated `/api/v1/machines` -> `401`; `If-None-Match` -> `304 Not Modified`; running rebuilt `MachinaIQ_Sync.exe` (`PID 28372`) cleared `server_pull_pending` to `false`, populated `row_snapshots` (`8` rows), kept `offline_queue=0`, and safely preserved `DEMO-261221-001` at `40h` while website holds `100h` (`pending_conflicts_count=1`) |
| **Live Website Passcode-Gated Mutations (`PATCH /jobs`, conflict resolve UI, Render sleep cycle)** | **BLOCKED** | Workspace passcode protection is enabled on live production (`unlocked: false`), and production credentials/data were preserved without bypassing auth. All equivalent flows passed against the identical codebase locally with real Microsoft Excel `16.0` + compiled `MachinaIQ_Sync.exe`. |

---

## 3. Remaining Limitations & Honest Notes

- **Live Conflict Awaiting User Click:** `DEMO-261221-001` currently has `1` genuine pending conflict on `https://machinemq.onrender.com` (Excel: `40h`, Website: `100h`, `conflict_id: 2`). Unlock the website with your passcode and choose **Keep Website (100h)** or **Apply Excel (40h)** in **Settings → Sync Conflicts**; the running EXE will converge Excel immediately.
- **2-Line Backend Patch (`sync_service.py`):** Prevents stale cached machine name echo immediately inside the `POST /api/v1/sync/push` response when reassigning a machine from Excel/CSV. No schema migration or credential change is involved; deploy at your convenience (Render manual deploy).
- **Excel Activation Dialog on This Test PC:** On machines where Microsoft Office displays an activation popup (`NUIDialog`), Excel rejects COM calls (`-2147418111`) until the dialog is dismissed; `MachinaIQ_Sync.exe` detects this gracefully, protects unsaved work, and resumes live updates once Excel is interactive.
- **Physical Windows Reboot:** Autostart registry key (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run\MachinaIQ_Sync`) is configured as `"...\MachinaIQ_Sync.exe" --minimized`, and process restart persistence is verified, but a full Windows OS reboot was not triggered during this session.

---

## 4. Client Handover Verdict

**VERDICT: READY FOR CLIENT HANDOVER** (after resolving the existing `DEMO-261221-001` conflict on `https://machinemq.onrender.com` and optionally deploying the 2-line `sync_service.py` cache refresh patch).

- **Package Location:** `C:\Users\choug\OneDrive\Desktop\MachinaIQ\offline_bundle\MachinaIQ_Client_Handover\`
  - `MachinaIQ_Sync.exe` (`19,639,757` bytes, SHA-256 `E3312B3BA52134A968C446BCA9777805E6116B334A0C49D1F74948C93F967CCC`)
  - `Master_Schedule_Template.xlsx` (`6,345` bytes)
  - `Master_Schedule_Template.csv` (`111` bytes)
  - `HOW_TO_INSTALL_AND_USE.txt` (`5,770` bytes)
- **Backups Created Safely:** `C:\Users\choug\Downloads\MachinaIQ_test_backups\` (`Master_Schedule_Client_Demo_20261221_092456.xlsx`, `sync_state_20261221_092456.db`, `config_20261221_092456.json`).
