# MachinaIQ Production Deployment & Rollback Plan (Render Free + Neon Free)

**Target Release:** `feat/client-requirements-upgrade` -> `main`  
**Current Live `main`:** `5bd6edc` (`https://machinemq.onrender.com`, running with 256-bit `SECRET_KEY`)  
**Database:** Neon Free PostgreSQL (`neondb`, AWS Singapore, live Alembic revision `d4b9f2c1a801`, `34` tables, `10` machines, `14` jobs)  
**Upgrade Migrations (`d4b9f2c1a801` -> `g7c3d4e5f601`):**
- `e5a1b2c3d401` — `machine_families` + `machines.machine_family_id`
- `f6b2c3d4e501` — `tool_jobs.job_order_no`, `item_no`, `sync_revision` + `sync_clients`, `sync_operation_logs`, `sync_conflicts`
- `g7c3d4e5f601` — `deleted_at` columns (`machine_categories`, `machines`, `tool_jobs`) + `sync_deleted_jobs` tombstones

**Completed Pre-Cutover Verifications:**
- Neon `migration-test-20261220` (`PostgreSQL 18.7`): repeatable `alembic upgrade head` -> `g7c3d4e5f601` (`39` tables, `11` new columns, `47` indexes), `8/8` production-mode PG integration checks PASSED.
- Production Backup (`2026-12-20T18:13:23Z`): independent read-only `pg_dump` (`1,262,573 bytes`) -> local PG `18.7` restore (`EXACT MATCH`, `0` diffs) & Neon `backup-prod-cutover-20261220` (`EXACT MATCH`, `0` diffs).

---

## 1. Render Free Cutover Sequence (Zero Paid Features, Zero Unprotected Setup Window)

**Why Suspend/Resume + `Auto-Deploy: Off` works cleanly on Render Free:**
- Paid Maintenance Mode is **not** needed. On Render Free, **Suspend Web Service** stops the web container cleanly (website returns suspended/unavailable; ₹0 compute; zero browser/API/SSE/sync writes reach Neon `production`).
- **Important Render Behavior:** Suspending alone does **not** disable Git auto-deploy triggers; therefore set **Auto-Deploy = Off** temporarily before pushing to `main`, or keep the service suspended while pre-migrating and only click **Resume** + **Manual Deploy -> Deploy latest commit** after all pre-checks succeed.

Execute these steps **in exact order** during the approved cutover window:

1. **Freeze Client Writes:**
   - Open `https://machinemq.onrender.com/operator` and pause any active `RUNNING` machine timer (so elapsed hours flush cleanly before downtime).
   - Click **Pause Sync** on any PC running `MachinaIQ_Sync.exe` (local changes queue safely offline).
2. **Switch Render to Free-Tier Freeze & Set Startup Passcode:**
   - In Render Dashboard (`machinemq` service -> **Settings**):
     - Temporarily change **Auto-Deploy** to **`Off`**.
     - Click **Suspend Web Service** -> confirm. *(Production HTTP/API/SSE writes are now physically impossible.)*
   - In Render Dashboard -> **Environment** (Confirm existing env vars & add **`WORKSPACE_PASSCODE`** BEFORE resuming):
     - `APP_ENV=production`
     - `OPENAPI_ENABLED=false`
     - `SECRET_KEY` *(already upgraded to 256-bit random secret)*
     - `WORKSPACE_PASSCODE` = strong organization passcode (`>= 8` chars, e.g. `12+` chars). Because `ensure_system_baseline()` applies `WORKSPACE_PASSCODE` synchronously during FastAPI `lifespan` **before** `/api/ready` succeeds or Uvicorn handles request `#1`, there is **0 ms** unprotected setup window on first startup or idle wake.
     - `DATABASE_URL`, `CORS_ORIGINS=https://machinemq.onrender.com`, `COMPANY_TIMEZONE=Asia/Kolkata`, `FRONTEND_DIST_DIR=/app/frontend_dist`, `STORAGE_ROOT=/app/storage`.
3. **Verify Production Backup Current After Write Freeze:**
   - With Render still **Suspended**, run the read-only verifier to prove zero writes landed after `backup-prod-cutover-20261220` (if any new writes occurred between `23:33 IST` and Suspend, a fresh `.dump` is captured automatically):
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\choug\.gemini\antigravity\brain\a9309a3b-4883-41bd-80d6-2e288dbb65db\scratch\Run-ProductionBackup.ps1"
     ```
   - Alternatively, compare `production_backup_verification.json` timestamps/counts against `10` machines / `14` jobs / `audit_logs=101` / `generated_reports=370`.
4. **Merge Feature Branch into `main` (Only After Owner Approval):**
   ```powershell
   git checkout main
   git pull origin main
   git merge --no-ff feat/client-requirements-upgrade
   git push origin main
   ```
5. **Run Production Alembic Migration Deterministically While Service Is Still Suspended (Recommended) OR on Boot:**
   - Running `alembic upgrade head` explicitly while Render is **Suspended** guarantees migration `d4b9f2c1a801` -> `g7c3d4e5f601` succeeds cleanly BEFORE exposing traffic (container boot `alembic upgrade head` then becomes a fast no-op!):
     ```powershell
     $sec = Read-Host "Enter DIRECT (pooling OFF) Neon PRODUCTION URL" -AsSecureString
     $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
     try {
       $env:APP_ENV = "production"; $env:OPENAPI_ENABLED = "false"
       $env:SECRET_KEY = "temp-migration-check-32plus-chars-secret"
       $env:DATABASE_URL = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr).Trim()
       Push-Location backend
       .\.venv\Scripts\alembic.exe upgrade head
       .\.venv\Scripts\alembic.exe current
       Pop-Location
     } finally {
       if ($bstr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
       foreach ($v in @("DATABASE_URL","SECRET_KEY","APP_ENV","OPENAPI_ENABLED")) { Remove-Item "Env:$v" -ErrorAction SilentlyContinue }
     }
     ```
6. **Resume Render & Deploy Upgraded `main`:**
   - In Render Dashboard: click **Resume Web Service**, set **Auto-Deploy** back to **`On Commit`** if desired, and click **Manual Deploy -> Deploy latest commit** (`main`).
   - Watch Render deploy logs until Docker build completes, `alembic current` confirms `g7c3d4e5f601`, and `/api/ready` returns `200`.

---

## 2. Post-Deploy Security & Functional Smoke Verification

7. **Verify Locked-on-Startup Protection (Unauthenticated Curl / Browser Incognito):**
   - `GET https://machinemq.onrender.com/api/health` -> `200 {"status":"ok","env":"production"}`
   - `GET https://machinemq.onrender.com/api/ready` -> `200 {"status":"ready","database":"connected"}`
   - `GET /docs`, `/redoc`, `/openapi.json` -> `404 Not Found`
   - `GET https://machinemq.onrender.com/api/v1/workspace/security` -> `200 {"passcode_enabled":true,"unlocked":false}`
   - Unauthenticated `GET /api/v1/machines`, `/api/v1/jobs`, `/api/v1/reports/download/latest`, `/api/v1/settings`, `/api/v1/events/stream`, `/api/v1/sync/clients`, `/api/v1/sync/state` -> **`401 Unauthorized`**!
8. **Unlock Workspace & Verify All `17` Pages + Preserved Data:**
   - Open `https://machinemq.onrender.com`, enter `WORKSPACE_PASSCODE` in the lock modal (`HttpOnly; SameSite=Lax; Secure` cookie issued).
   - Verify existing `10` machines and `14` jobs are preserved intact, all `17` sidebar pages load cleanly, and 9-column Excel/CSV templates download cleanly on `/reports`.
9. **Multi-Device SSE & Desktop Sync Re-Enablement:**
   - Open `/operator` on two devices and verify live SSE `Connected` + timer/status sync.
   - In `/settings`, issue scoped `X-Sync-Token` keys (`Sync Clients`), configure `MachinaIQ_Sync.exe`, click **Resume Sync**, and confirm `.xlsx` & `.csv` two-way sync succeeds cleanly.

---

## 3. Rollback Plan (If Deployment or Migration Fails)

10. **Rollback Procedures (Zero Data Loss):**
    - **Case A — App Bug Only (Schema `g7c3d4e5f601` healthy):** In Render Dashboard -> **Events** -> **Rollback** to commit `5bd6edc` (or revert merge on `main`). Run `alembic downgrade d4b9f2c1a801` if reverting permanently.
    - **Case B — Migration Failure or Bad Production Write:**
      1. **Suspend Web Service** on Render and click **Pause Sync** in `MachinaIQ_Sync.exe`.
      2. Either run `alembic downgrade d4b9f2c1a801`, **OR** promote/point Render `DATABASE_URL` to untouched Neon branch `backup-prod-cutover-20261220` (or restore `production_backup_<ts>.dump` into a new Neon branch via `pg_restore`).
      3. Roll back Render deploy to `5bd6edc` and **Resume Web Service**; verify `/api/ready` (`200`) and preserved `10` machines / `14` jobs.
