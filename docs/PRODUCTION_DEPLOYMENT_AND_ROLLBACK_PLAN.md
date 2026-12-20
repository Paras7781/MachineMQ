# MachinaIQ Production Deployment & Rollback Plan

**Target Release:** `feat/client-requirements-upgrade` -> `main`  
**Current Live `main`:** `e291463` (`https://machinemq.onrender.com`)  
**Database:** Neon Free PostgreSQL (`neondb`, AWS Singapore, current live Alembic revision `d4b9f2c1a801`)  
**Upgrade Migrations (`d4b9f2c1a801` -> `g7c3d4e5f601`):**
- `e5a1b2c3d401` — `machine_families` + `machines.machine_family_id`
- `f6b2c3d4e501` — `tool_jobs.job_order_no`, `item_no`, `sync_revision` + `sync_clients`, `sync_operation_logs`, `sync_conflicts`
- `g7c3d4e5f601` — `deleted_at` columns (`machine_categories`, `machines`, `tool_jobs`) + `sync_deleted_jobs` tombstones

**Already Completed Pre-Deployment Gate:** `migration-test-20261220` (`PostgreSQL 18.7`) passed `pg_dump`/`pg_restore` (`1,135,622 bytes`), repeatable `alembic upgrade head` -> `g7c3d4e5f601` (2/2 passes, `39` tables, `11` new columns, `47` indexes, 100% baseline intact), and `8/8` production-mode PostgreSQL integration tests ([DATABASE_VERIFICATION_REPORT.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/DATABASE_VERIFICATION_REPORT.md)).

---

## 1. Pre-Deployment Production Checklist (Execute Before Merging `main`)

1. **Fresh Production Neon Backup Branch:**
   - Open Neon Console -> **Branches** -> create a fresh branch directly from `production` (e.g., `backup-prod-cutover-YYYYMMDD-HHMM`) right before deployment.
   - Keep this branch untouched until post-deploy verification finishes.
2. **Independent Production `pg_dump` Backup (Masked Input, Outside Repo):**
   ```powershell
   $sec = Read-Host "Enter Neon PRODUCTION direct URL" -AsSecureString
   $prodUrl = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
   $backupDir = "$env:LOCALAPPDATA\MachinaIQ\pg_backups"
   New-Item -ItemType Directory -Force $backupDir | Out-Null
   $dumpFile = "$backupDir\production_pre_cutover_$(Get-Date -Format 'yyyyMMdd_HHmmss').dump"
   & "$env:LOCALAPPDATA\MachinaIQ\pg18\pgsql\bin\pg_dump.exe" $prodUrl --format=custom --no-owner --no-acl --file $dumpFile
   Get-FileHash $dumpFile -Algorithm SHA256
   $prodUrl = $null; $sec = $null
   ```
   *(Optional: if resetting QA records before client data entry, verify dump non-empty first, then run the transactional cleanup SQL in Section 4 of [FINAL_QA_REPORT.md](file:///c:/Users/choug/OneDrive/Desktop/MachinaIQ/testing_reports/FINAL_QA_REPORT.md) — **never** run cleanup without a verified backup.)*
3. **Verify Render Environment Variables (`render.yaml` / Render Dashboard):**
   - `APP_ENV=production`
   - `OPENAPI_ENABLED=false` *(verify `/docs`, `/redoc`, `/openapi.json` return `404`)*
   - `DATABASE_URL` *(production Neon pooled/direct connection string, `sslmode=require`)*
   - `COMPANY_TIMEZONE=Asia/Kolkata`
   - `FRONTEND_DIST_DIR=/app/frontend_dist`, `STORAGE_ROOT=/app/storage`
   - `CORS_ORIGINS` matches live origin (`https://machinemq.onrender.com`)
4. **Configure Strong Cryptographic `SECRET_KEY` on Render:**
   - Generate a `32+` byte cryptographically random secret (`python -c "import secrets; print(secrets.token_urlsafe(48))"`).
   - Ensure Render's `SECRET_KEY` is NOT the development fallback (`machinaiq-internal-config-no-individual-auth`) so `HttpOnly` workspace passcode cookies cannot be forged.
5. **Merge Feature Branch into `main` (Only After Owner Approval):**
   ```powershell
   git checkout main
   git pull origin main
   git merge --no-ff feat/client-requirements-upgrade
   git push origin main
   ```
6. **Production Alembic Migration (`g7c3d4e5f601`):**
   - `Dockerfile` runs `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}` automatically on container boot.
   - To make cutover deterministic (or pre-migrate right before Render boots), you can also run `alembic upgrade head` explicitly against the production URL using the same temporary env block (`APP_ENV=production`, `OPENAPI_ENABLED=false`) and confirm `alembic current` reports `g7c3d4e5f601 (head)`.
7. **Render Deployment Monitoring:**
   - Watch Render deploy logs for Docker build, `alembic upgrade head` success, Uvicorn startup, and `/api/ready` returning `200`.

---

## 2. Post-Deploy Security & Functional Smoke Verification

8. **Activate Shared Workspace Password Protection:**
   - Open `https://machinemq.onrender.com/settings`.
   - Set an organization **Shared Workspace Passcode** (`>= 4` chars, recommended `12+` chars; zero per-user roles) **OR** verify Cloudflare Zero Trust Access / proxy protection is active before entering confidential schedules.
   - Verify unauthenticated calls to `/api/v1/machines` return locked/`401` when passcode is enabled, `/docs` & `/openapi.json` return `404`, and unlocking via `/workspace/unlock` sets `HttpOnly; SameSite=Lax; Secure` cookie `machinaiq_ws_access`.
9. **Live Website Smoke Testing:**
   - `GET https://machinemq.onrender.com/api/health` -> `200 {"status":"ok","env":"production"}`
   - `GET https://machinemq.onrender.com/api/ready` -> `200 {"status":"ready","database":"connected"}`
   - Verify existing machines/jobs preserved intact (`d321`, `d322`, etc. unless intentionally cleaned).
   - Check all core views (`/`, `/machines`, `/capacity-checker`, `/jobs`, `/planning`, `/operator`, `/urgent`, `/calendar`, `/reports`, `/settings`), test adding & deleting a disposable test machine/job (`DELETE` confirms & leaves `Audit Logs`), and verify report download + 9-column template downloads (`/reports/templates/client-schedule?format=xlsx|csv`).
10. **Multi-Device Real-Time Synchronization Testing:**
    - Open `https://machinemq.onrender.com/operator` on Device/Browser A and Device/Browser B simultaneously.
    - Verify SSE shows **Connected**, start/pause a disposable test job on A, verify live timer and status update immediately on B without manual refresh, reload both pages, and clean up the test job cleanly.
11. **Live Excel (`.xlsx`) & CSV (`.csv`) Two-Way Synchronization (`MachinaIQ_Sync.exe`):**
    - On the Windows workstation, in **Settings**, generate a new scoped sync token (`X-Sync-Token`) and configure `MachinaIQ_Sync.exe` (`sync_client/dist/MachinaIQ_Sync.exe`) pointing to `https://machinemq.onrender.com`.
    - Test with a `.xlsx` copy: edit a row in Excel, save & close, verify website updates and `Balance Hrs` formula refreshes; edit on website, verify Excel refreshes cleanly.
    - Test with a `.csv` copy: verify all 9 headers, quoted descriptions, offline queue + reconnect, and deletion tombstone protection.

---

## 3. Rollback Plan (If Deployment or Migration Fails)

12. **Rollback Procedures:**
    - **Case A — Application Code Issue (Schema `g7c3d4e5f601` OK):**
      1. In Render Dashboard -> **Events** -> **Rollback** to commit `e291463` (or `git revert -m 1 <merge_commit>` on `main` and push). Note: if you rollback code to `e291463`, also downgrade DB schema to `d4b9f2c1a801` if any `e5a1b2c3d401..g7c3d4e5f601` incompatibilities occur (actually `e5a1..g7c3` only add new tables/nullable columns, except `sync_clients`/UI features won't exist in `e291463`).
    - **Case B — Schema Migration Issue or Bad Production Write:**
      1. Pause writes / put Render service in maintenance or instruct users running `MachinaIQ_Sync.exe` to click **Pause Sync**.
      2. Either run transactional schema downgrade:
         ```powershell
         Push-Location backend
         .\.venv\Scripts\alembic.exe downgrade d4b9f2c1a801
         Pop-Location
         ```
         **OR** immediately restore/promote Neon branch `backup-prod-cutover-YYYYMMDD-HHMM` (or `pg_restore` `production_pre_cutover_*.dump` onto a clean recovery branch and point Render `DATABASE_URL` to it).
      3. Roll back Render deploy to `e291463`, confirm `GET /api/health` + `GET /api/ready` (`200`), and click **Sync Now** once healthy.
