# MachinaIQ Fail-Closed Production Deployment & Rollback Plan (Render Free + Neon Free)

**Target Release:** `feat/client-requirements-upgrade` -> `main`  
**Current Live `main`:** `5bd6edc` (`https://machinemq.onrender.com`, unauthenticated legacy code + 256-bit `SECRET_KEY`)  
**Database:** Neon Free PostgreSQL (`neondb`, AWS Singapore, live Alembic revision `d4b9f2c1a801`, `34` tables, `10` machines, `14` jobs)  
**Upgrade Migrations (`d4b9f2c1a801` -> `g7c3d4e5f601`):**
- `e5a1b2c3d401` — `machine_families` + `machines.machine_family_id`
- `f6b2c3d4e501` — `tool_jobs.job_order_no`, `item_no`, `sync_revision` + `sync_clients`, `sync_operation_logs`, `sync_conflicts`
- `g7c3d4e5f601` — `deleted_at` columns (`machine_categories`, `machines`, `tool_jobs`) + `sync_deleted_jobs` tombstones

**Verified Pre-Cutover Gates:**
- Neon `migration-test-20261220` (`PG 18.7`): repeatable `alembic upgrade head` -> `g7c3d4e5f601` (`39` tables, `11` new columns, `47` indexes), `8/8` PG integration checks PASSED.
- Production Backup (`2026-12-20T18:13:23Z`): `pg_dump` (`1,262,573 bytes`) -> local `PG 18.7` restore (`EXACT MATCH`) & `backup-prod-cutover-20261220` (`EXACT MATCH`).
- PostgreSQL `18.7` + Uvicorn Production Startup Auth Drill (`APP_ENV=production`, `OPENAPI_ENABLED=false`): `WORKSPACE_PASSCODE` locked from request `#1` across `d4b9f2c1a801` -> `g7c3d4e5f601` and 3 restarts (`Boot1=LOCKED`, `Boot2(env)=LOCKED+CookieOK`, `Boot3(PG-persisted)=LOCKED`, `PreExistingData=INTACT`, `Docs=404`).

---

## 1. Critical Render Free Behavior & Fail-Closed Design

- **Resuming a suspended Render service restarts its previous active build (`5bd6edc`):** Render Resume does **not** automatically build/deploy newer commits, and `5bd6edc` lacks `WORKSPACE_PASSCODE` enforcement.
- **How we guarantee `5bd6edc` NEVER runs publicly against the migrated DB:**
  1. While Render is **Suspended**, set `DATABASE_URL` to a disconnected localhost placeholder (`postgresql://blocked:blocked@127.0.0.1:59999/blocked?sslmode=disable`) and set `WORKSPACE_PASSCODE` using **Save only**.
  2. When you click **Resume**, `5bd6edc` immediately exits inside `Dockerfile`'s `alembic upgrade head` before `uvicorn` starts (cannot pass `/api/ready`, cannot touch Neon, serves zero `/api/v1/*` endpoints).
  3. Immediately open **Environment**, restore the real Neon `production` `DATABASE_URL` (with `WORKSPACE_PASSCODE` and `SECRET_KEY` already in place), and click **Save, rebuild, and deploy** — Render builds the newly merged `main` Docker image cleanly and only exposes it after `/api/ready` succeeds (at which point `ensure_system_baseline()` has already locked the workspace).
- **Keep `Auto-Deploy` = `Off`** throughout cutover and re-enable it **only after** live acceptance verification completes.

---

## 2. Exact Safe Cutover Execution Sequence

1. **Freeze Active Writes (Manual UI + Sync Clients):**
   - Pause any `RUNNING` machine timer on `https://machinemq.onrender.com/operator`.
   - Click **Pause Sync** on all PCs running `MachinaIQ_Sync.exe` (offline edits queue safely).
2. **Render Dashboard — Turn `Auto-Deploy` Off & Suspend Service (Manual Render Action):**
   - Open `machinemq` service -> **Settings** -> set **Auto-Deploy** = **`Off`** (save).
   - Click **Suspend Web Service** -> confirm. *(Traffic is now stopped at ₹0 cost.)*
3. **Verify Post-Freeze Backup Freshness (Conditional Fresh Snapshot):**
   - With Render **Suspended**, run the read-only verifier to check whether any writes happened between `23:33 IST` and Suspend:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\choug\.gemini\antigravity\brain\a9309a3b-4883-41bd-80d6-2e288dbb65db\scratch\Run-ProductionBackup.ps1"
     ```
   - Compare row counts (`10` machines, `14` jobs, `audit_logs=101`, `generated_reports=370`, `machines.digest_sha256`, `jobs.digest_sha256`) against the prior baseline (`2026-12-20T18:13:23Z`).
   - **If ANY parity difference exists:** Also create a fresh Neon branch (e.g. `backup-prod-freeze-20261220`) from `production` in Neon Console and verify `Run-ProductionBackup.ps1` reports **`EXACT MATCH, 0 differences`** against the fresh dump + branch before continuing.
4. **Render Dashboard — Pre-Stage Fail-Closed Environment Variables (Manual Render Action):**
   - While still **Suspended**, open **Environment** on Render:
     - **Record / copy your current real `DATABASE_URL` safely in clipboard/password manager first.**
     - Change `DATABASE_URL` to `postgresql://blocked:blocked@127.0.0.1:59999/blocked?sslmode=disable`.
     - Add `WORKSPACE_PASSCODE` = `<strong shared organization passcode, >= 8-12+ chars>`.
     - Confirm `APP_ENV=production`, `OPENAPI_ENABLED=false`, 256-bit `SECRET_KEY`, `COMPANY_TIMEZONE=Asia/Kolkata`, `CORS_ORIGINS=https://machinemq.onrender.com`, `FRONTEND_DIST_DIR=/app/frontend_dist`, `STORAGE_ROOT=/app/storage`.
     - Click **Save only** *(not deploy)*.
5. **Merge `feat/client-requirements-upgrade` into `main` (Only After Explicit Owner Approval):**
   *(With `Auto-Deploy = Off` and Render **Suspended**, pushing to `main` triggers zero deploy yet.)*
   ```powershell
   git checkout main
   git pull origin main
   git merge --no-ff feat/client-requirements-upgrade
   git push origin main
   ```
6. **Execute Deterministic Production Alembic Migration While Suspended:**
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
   - Confirm output ends cleanly at `g7c3d4e5f601 (head)`.
7. **Render Dashboard — Fail-Closed Resume + Atomic New-Build Deploy (Manual Render Action):**
   - Click **Resume Web Service** *(because `DATABASE_URL` is `127.0.0.1:59999/blocked`, old build `5bd6edc` exits before `uvicorn` and serves `0` requests against Neon)*.
   - Immediately open **Environment** -> restore real Neon `production` `DATABASE_URL` -> verify `WORKSPACE_PASSCODE` and `SECRET_KEY` -> select **Save, rebuild, and deploy**!
   - Watch **Logs**: Render builds the new `main` image cleanly, `alembic upgrade head` sees `g7c3d4e5f601` already applied, `ensure_system_baseline()` commits the active `WORKSPACE_PASSCODE` lock, and `/api/ready` returns `200`.

---

## 3. Live Acceptance & Re-Enabling Auto-Deploy

8. **Verify Fail-Closed Startup & Locked Endpoints (Before Unlocking):**
   - `GET /api/health` -> `200 {"status":"ok","env":"production"}`
   - `GET /api/ready` -> `200 {"status":"ready","database":"connected"}`
   - `GET /docs`, `/redoc`, `/openapi.json` -> `404 Not Found`
   - `GET /api/v1/workspace/security` -> `200 {"passcode_enabled":true,"unlocked":false}`
   - Unauthenticated `GET /api/v1/machines`, `/jobs`, `/reports/download/latest`, `/settings`, `/events/stream`, `/sync/clients`, `/sync/state`, and `POST /sync/push` -> **`401 Unauthorized`**.
9. **Unlock & Complete Live Acceptance Verification:**
   - Open `https://machinemq.onrender.com`, unlock using `WORKSPACE_PASSCODE`, confirm preserved `10` machines / `14` jobs, all `17` routes, reports, multi-device SSE, and `MachinaIQ_Sync.exe` (`X-Sync-Token` + **Resume Sync**).
10. **Render Dashboard — Re-Enable `Auto-Deploy` (Manual Render Action):**
    - Only AFTER live acceptance testing passes cleanly, open **Settings** -> set **Auto-Deploy** back to **`On Commit`** (or leave `Off` if preferring manual releases).

---

## 4. Fail-Closed & Data-Preserving Rollback Plan

11. **Mandatory Pre-Rollback Safeguards:**
    - **NEVER expose unauthenticated `5bd6edc` online:** Because `5bd6edc` has no `WORKSPACE_PASSCODE` protection, you must **NEVER** leave `5bd6edc` running and resumed against production data.
    - **NEVER downgrade DB or restore older backup if legitimate new post-cutover production records exist:** Always run a fresh read-only `Run-ProductionBackup.ps1` backup first and check `tool_jobs`, `job_execution_sessions`, `job_progress_entries`, `audit_logs`, and `sync_operation_logs` for new shop-floor data before any schema or restore decision.
12. **Rollback Execution Cases:**
    - **Case A — Bug Discovered After Cutover (New Production Data Exists or Unknown):**
      1. In Render Dashboard: **Suspend Web Service** and set **Auto-Deploy** = **`Off`**; click **Pause Sync** in `MachinaIQ_Sync.exe`.
      2. Take a fresh read-only `pg_dump` via `Run-ProductionBackup.ps1`.
      3. **Fix forward** on `main` (preserving all new production rows AND keeping `WORKSPACE_PASSCODE` active), deploy via **Save, rebuild, and deploy**, verify, then resume shop use.
    - **Case B — Cutover Smoke Failure Immediately Before Any Legitimate New Writes (0 Post-Cutover Records):**
      1. **Suspend Web Service** on Render (`0` public traffic; **do NOT leave `5bd6edc` online**).
      2. Confirm read-only check shows `0` new legitimate post-cutover records; take a safety `pg_dump` first.
      3. Either run `alembic downgrade d4b9f2c1a801` against `production` OR promote `backup-prod-cutover-20261220` (`backup-prod-freeze-20261220` if created) in Neon while investigating fixes on `feat/client-requirements-upgrade`.
      4. Keep Render **Suspended** (or protected by Cloudflare Zero Trust behind a custom domain) until a passcode-protected image is ready to **Save, rebuild, and deploy**.
