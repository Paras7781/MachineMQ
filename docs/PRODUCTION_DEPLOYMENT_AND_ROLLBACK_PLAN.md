# MachinaIQ Production Deployment & Rollback Plan

**Target Release:** `feat/client-requirements-upgrade` -> `main`  
**Current Live `main`:** `e291463` (`https://machinemq.onrender.com`)  
**Database:** Neon Free PostgreSQL (`neondb`, AWS Singapore, current live Alembic revision `d4b9f2c1a801`)  
**New Migrations:** `e5a1b2c3d401` (`machine_families`) -> `f6b2c3d4e501` (`job_order_no`, `item_no`, `sync_revision`, `sync_clients`, `sync_operation_logs`, `sync_conflicts`) -> `g7c3d4e5f601` (`deleted_at` columns + `sync_deleted_jobs` tombstones)

---

## 1. Pre-Deployment Gates (Execute Before Merging to `main`)

1. **Create a Fresh Neon Backup Branch (Mandatory):**
   - In Neon Console -> **Branches** -> **Create branch** from `production` named `backup-pre-client-upgrade-20261220`.
   - Record its branch ID & timestamp. Keep this branch untouched until post-deploy verification succeeds.
2. **Create a Separate Migration Test Branch & Verify Migrations on Real PostgreSQL:**
   - Create branch `migration-test-20261220` from `production`.
   - Run migrations ONLY against the test branch:
     ```powershell
     $env:DATABASE_URL = "postgresql+psycopg://<user>:<password>@<test-branch-host>/neondb?sslmode=require"
     Push-Location backend
     .\.venv\Scripts\alembic.exe upgrade head
     .\.venv\Scripts\alembic.exe current
     Pop-Location
     ```
   - Expected head: `f6b2c3d4e501`. Confirm existing `machines`, `tool_jobs`, `daily_machine_allocations`, and `job_progress_entries` rows remain intact (`sync_revision = 1`, `machine_family_id = NULL`, `job_order_no = NULL`).
   - Run downgrade/re-upgrade smoke check on the test branch if desired:
     ```powershell
     Push-Location backend
     .\.venv\Scripts\alembic.exe downgrade d4b9f2c1a801
     .\.venv\Scripts\alembic.exe upgrade head
     Pop-Location
     ```
3. **Create Independent `pg_dump` Backup & Isolated `pg_restore` Verification:**
   ```powershell
   $env:NEON_PROD_URL = "postgresql://<user>:<password>@<neon-prod-host>/neondb?sslmode=require"
   New-Item -ItemType Directory -Force "$env:USERPROFILE\machinaiq_secure_backups" | Out-Null
   pg_dump "$env:NEON_PROD_URL" --format=custom --no-owner --no-acl --file "$env:USERPROFILE\machinaiq_secure_backups\neondb_pre_client_upgrade.dump"

   $env:NEON_RESTORE_URL = "postgresql://<user>:<password>@<restore-test-branch-host>/neondb?sslmode=require"
   pg_restore --clean --if-exists --no-owner --no-acl --dbname="$env:NEON_RESTORE_URL" "$env:USERPROFILE\machinaiq_secure_backups\neondb_pre_client_upgrade.dump"
   ```
   Verify table counts match across `production` and `restore-test-branch`.

---

## 2. Deployment Steps (Only After Explicit Owner Approval)

1. Confirm `SECRET_KEY` on Render is a strong random secret (not the development default) so HMAC workspace passcode cookies cannot be forged.
2. Confirm `OPENAPI_ENABLED=false` and `APP_ENV=production` on Render.
3. Merge `feat/client-requirements-upgrade` into `main` and push to GitHub:
   ```powershell
   git checkout main
   git merge --no-ff feat/client-requirements-upgrade
   git push origin main
   ```
4. Wait for Render Docker build & deploy to finish (startup runs `alembic upgrade head` automatically inside container entrypoint, or run it manually if entrypoint delegates migrations).
5. Post-deploy smoke verification:
   - `GET https://machinemq.onrender.com/api/health` -> `200 {"status":"ok"}`
   - `GET https://machinemq.onrender.com/api/ready` -> `200 {"status":"ready","database":"connected"}`
   - Open `/machines`, verify existing machines preserved and `+ New Machine Type` dropdown works.
   - Open `/planning`, verify `Future Planned Hours` and `Unallocated Hours` render correctly.
   - Open `/reports`, download Client Schedule `.xlsx` and `.csv` formats.
   - Open `/settings`:
     - **Strongly Recommended:** Enable the **Optional Shared Workspace Passcode** (or keep Cloudflare Zero Trust Access enabled).
     - Issue a revocable `MachinaIQ_Sync.exe` token for the client Windows PC.

---

## 3. Rollback Plan

### Scenario A: Application Bug (No Data Loss / Migrations Backward Compatible)
Both new migrations (`e5a1b2c3d401`, `f6b2c3d4e501`) are strictly additive (new tables + nullable/defaulted columns).
1. Roll back Render service to the previous healthy deploy (`e291463`) via **Render Dashboard -> Events -> Rollback**, OR revert merge commit on `main` and push.
2. Keep existing database tables intact (old code ignores new tables/columns safely).

### Scenario B: Schema Migration Issue or Bad Production Write
1. Switch Render to maintenance / pause service.
2. Either downgrade schema cleanly on Neon:
   ```powershell
   Push-Location backend
   .\.venv\Scripts\alembic.exe downgrade d4b9f2c1a801
   Pop-Location
   ```
   **OR** perform instant point-in-time recovery by promoting/pointing Render `DATABASE_URL` to `backup-pre-client-upgrade-20261220` (or restoring `neondb_pre_client_upgrade.dump` onto a fresh recovery branch).
3. Roll back Render deploy to `e291463` and verify `/api/health` and `/api/ready`.
4. Notify shop-floor PCs running `MachinaIQ_Sync.exe` to click **Pause Sync** during rollback, then **Sync Now** once restored.
