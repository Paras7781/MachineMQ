# MachinaIQ Staged Fail-Closed Production Deployment & Rollback Plan (Render Free + Neon Free)

**Target Release:** `feat/client-requirements-upgrade` -> `main`  
**Current Live `main`:** `5bd6edc` (`https://machinemq.onrender.com`, unauthenticated legacy code + 256-bit `SECRET_KEY`)  
**Database:** Neon Free PostgreSQL (`neondb`, AWS Singapore, live Alembic revision `d4b9f2c1a801`, `34` tables, `10` machines, `14` jobs)  
**Upgrade Migrations (`d4b9f2c1a801` -> `g7c3d4e5f601`):**
- `e5a1b2c3d401` — `machine_families` + `machines.machine_family_id`
- `f6b2c3d4e501` — `tool_jobs.job_order_no`, `item_no`, `sync_revision` + `sync_clients`, `sync_operation_logs`, `sync_conflicts`
- `g7c3d4e5f601` — `deleted_at` columns (`machine_categories`, `machines`, `tool_jobs`) + `sync_deleted_jobs` tombstones

**Free-Tier Compatibility Confirmed:**
- **Neon Free (`10` branches max per project):** Reuses existing isolated test branch `migration-test-20261220` (`5/10` branches used) by creating an empty logical decoy database `cutover_decoy` (`0` production rows) — uses `0` extra branches and keeps `production` + `backup-prod-cutover-20261220` strictly isolated.
- **Render Free (`Suspend` / `Resume`, `Auto-Deploy: Off`):** Paid Maintenance Mode is not required. Because resuming Render restarts the old build (`5bd6edc`), switching Render to `cutover_decoy` **while suspended** guarantees `5bd6edc` NEVER runs with `production` credentials or touches real data even for 1 millisecond.

---

## 1. Exact Staged Cutover Sequence (Zero Production Exposure)

1. **Freeze Production Writes (Dashboard / App / Desktop Sync):**
   - Pause any `RUNNING` machine timer on `https://machinemq.onrender.com/operator`.
   - Click **Pause Sync** on all PCs running `MachinaIQ_Sync.exe` (offline changes queue safely).
   - In **Render Dashboard → Settings**: set **Auto-Deploy** = **`Off`** (save), then click **Suspend Web Service** and confirm.
2. **Verify Production Backup Freshness After Freeze:**
   - With Render **Suspended**, run the read-only verifier to compare live `production` against the prior snapshot (`10` machines, `14` jobs, `audit_logs=101`, `generated_reports=370`, `1,262,573`-byte dump & `backup-prod-cutover-20261220`):
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\choug\.gemini\antigravity\brain\a9309a3b-4883-41bd-80d6-2e288dbb65db\scratch\Run-ProductionBackup.ps1"
     ```
   - **If parity changed after pausing timers:** Create a fresh Neon backup branch (`backup-prod-freeze-20261220`) from `production` in Neon Console and confirm `Run-ProductionBackup.ps1` reports **`EXACT MATCH, 0 differences`** against the fresh dump + branch before proceeding.
3. **Create Disposable Empty/Synthetic Neon Decoy DB (`cutover_decoy`) With Minimal Role Privileges:**
   - In **Neon Console → Branches → `migration-test-20261220` → Databases**: click **New database** → name: `cutover_decoy`.
   - *(Least-privilege hardening on `migration-test-20261220`, NOT `production` or `backup-*`):* Run these SQL statements on `migration-test-20261220` to create a dedicated temporary role `cutover_staging_user` owning ONLY `cutover_decoy` (`REVOKE ALL ON DATABASE neondb FROM cutover_staging_user`):
     ```sql
     CREATE ROLE cutover_staging_user WITH LOGIN PASSWORD '<STRONG_TEMP_PASSWORD>';
     REVOKE ALL ON DATABASE neondb FROM PUBLIC, cutover_staging_user;
     ALTER DATABASE cutover_decoy OWNER TO cutover_staging_user;
     ```
   - Construct the decoy URL using `cutover_staging_user` and `/cutover_decoy` on the `migration-test-20261220` host (`0` confidential production rows, cannot read `neondb`, and cannot access `production` or backups; existing production desktop sync tokens also fail `401` automatically because `cutover_decoy.sync_clients` is empty).
4. **Render Dashboard — Stage Decoy DB & `WORKSPACE_PASSCODE` While Suspended:**
   - Open **Render Dashboard → Environment**:
     - Save/copy your real Neon `production` `DATABASE_URL` securely offline first.
     - Set `DATABASE_URL` to the **`cutover_decoy`** Neon connection string.
     - Add **`WORKSPACE_PASSCODE`** = `<strong shared organization passcode, >= 8-12+ chars>`.
     - Retain 256-bit `SECRET_KEY`, `APP_ENV=production`, `OPENAPI_ENABLED=false`, `COMPANY_TIMEZONE=Asia/Kolkata`, `CORS_ORIGINS=https://machinemq.onrender.com`, `FRONTEND_DIST_DIR=/app/frontend_dist`, `STORAGE_ROOT=/app/storage`.
     - Click **Save only** *(keeps service suspended)*.
5. **Resume Render Against Disposable `cutover_decoy`:**
   - Click **Resume Web Service** on Render (`5bd6edc` boots ONLY against empty `cutover_decoy` — zero production exposure).
6. **Merge & Deploy Upgraded App Against `cutover_decoy` (Only After Explicit Owner Approval):**
   *(With `Auto-Deploy = Off`, pushing `main` does not trigger unintended builds.)*
   ```powershell
   git checkout main
   git pull origin main
   git merge --no-ff feat/client-requirements-upgrade
   git push origin main
   ```
   - Then in **Render Dashboard → Deploys**: click **Manual Deploy → Deploy latest commit** (`main`).
7. **Verify Upgraded Commit, Readiness & Locked Auth on Live Render (Still Against `cutover_decoy`):**
   - Confirm Render **Deploys** shows the new `main` merge commit live (not `5bd6edc`).
   - Run unauthenticated checks against `https://machinemq.onrender.com`:
     - `GET /api/health` -> `200 {"status":"ok","env":"production"}`
     - `GET /api/ready` -> `200 {"status":"ready","database":"connected"}`
     - `GET /docs`, `/redoc`, `/openapi.json` -> **`404 Not Found`**
     - `GET /api/v1/workspace/security` -> **`200 {"passcode_enabled":true,"unlocked":false}`** *(note: `5bd6edc` returns `404` on this endpoint, proving the upgraded build is live!)*
     - Unauthenticated `GET /api/v1/machines`, `/jobs`, `/reports/download/latest`, `/settings`, `/events/stream`, `/sync/clients`, `/sync/state`, and `POST /sync/push` -> **`401 Unauthorized`**.
   - *(Optional: unlock in browser with `WORKSPACE_PASSCODE`, create/delete one synthetic `SYNTH-M1` machine cleanly on `cutover_decoy`, then click Lock).*
8. **Switch `DATABASE_URL` Back to Verified `production` (Upgraded Build Already Active!):**
   - Because the live running build is NOW the upgraded `WORKSPACE_PASSCODE`-protected image (never `5bd6edc`), optional pre-migration or startup migration executes safely against `production`:
     - *(Recommended deterministic pre-migration while writes are still frozen:)* Run masked `alembic upgrade head` (`d4b9f2c1a801` -> `g7c3d4e5f601`) against direct Neon `production` URL and confirm `alembic current` prints `g7c3d4e5f601 (head)` (or let the upgraded container's `Dockerfile` `CMD` run `alembic upgrade head` automatically on boot).
   - In **Render Dashboard → Environment**: replace `cutover_decoy` `DATABASE_URL` with the real Neon **`production`** `DATABASE_URL` (retaining `WORKSPACE_PASSCODE` and `SECRET_KEY`), and click **Save and deploy** (or **Save, rebuild, and deploy**).
   - On startup, `ensure_system_baseline()` locks `production` synchronously with `WORKSPACE_PASSCODE` BEFORE `/api/ready` returns `200`.
9. **Verify Production Data Preservation, Startup Lock & Live Functionality:**
   - Immediately before unlocking: verify `/api/v1/workspace/security` -> `{"passcode_enabled":true,"unlocked":false}` and `/api/v1/machines` -> **`401`**.
   - Unlock via `https://machinemq.onrender.com`, confirm all `10` machines / `14` jobs / existing history intact, verify all `17` routes, download reports/templates, verify 2-device SSE, issue scoped `X-Sync-Token` keys in `/settings`, and click **Resume Sync** in `MachinaIQ_Sync.exe`.
10. **Finalize & Re-Enable Auto-Deploy (Only After Step 9 Passes):**
    - In **Render Dashboard → Settings**: set **Auto-Deploy** = **`On Commit`** (or leave `Off` for manual deploys).
    - Drop temporary `cutover_decoy` database on `migration-test-20261220`.

---

## 2. Non-Exposing & Data-Preserving Rollback Plan

11. **Mandatory Safeguards:**
    - **NEVER leave unauthenticated `5bd6edc` running online:** Any rollback involving `5bd6edc` must immediately click **Suspend Web Service** (`0` public traffic) while shipping a passcode-protected fix.
    - **NEVER overwrite legitimate post-cutover production records:** Always run `Run-ProductionBackup.ps1` (read-only) first and check `tool_jobs`, `job_execution_sessions`, `job_progress_entries`, `audit_logs`, and `sync_operation_logs`. If new production records exist, keep Render **Suspended** and **fix forward** on `main`; only consider `alembic downgrade d4b9f2c1a801` or promoting `backup-prod-cutover-20261220` (`backup-prod-freeze-20261220`) if zero post-cutover records exist AND the site remains **Suspended** (`0` unauthenticated exposure).
