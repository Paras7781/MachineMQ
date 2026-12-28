# MachinaIQ Production Deployment & Rollback Plan (Render Free + Neon Free)

## 0. Current Feature Release: Client Privacy & 3-Role RBAC Upgrade (`feat/client-privacy-rbac`)

**Migration:** `h8d4e5f6a701` -> `i9e5f6a7b801` (non-destructive, idempotent; preserves all existing companies, machines, jobs, schedules, reports, and active user accounts!).
- Existing `is_super_admin = true` accounts backfill to `role = 'SUPER_ADMIN'`, `activation_status = 'ACTIVE'`.
- Existing client accounts backfill to `role = 'CLIENT_ADMIN'`, `activation_status = 'ACTIVE'`.
- Adds `account_tokens` table (stores **SHA-256 salted hashes only** — never plaintext tokens).
- Adds `audit_logs.audit_scope` (`PLATFORM` vs `CLIENT`) and backfills existing rows accurately.

**Required Render Environment Variables for Email Delivery (SMTP):**
> **Important:** Until SMTP is configured, onboarding & forgot-password flows honestly report `EMAIL_NOT_CONFIGURED` and never display passwords or tokens to the platform owner. **Note:** Render Free blocks outbound port `25` only — standard TLS/SSL SMTP ports **`587`** and **`465`** work reliably.

**Simplest Secure SMTP Setup on Render Free (Choose One):**
1. **Option A — Brevo (Sendinblue) Free Tier *(Recommended — no personal email exposure, 300 free emails/day)*:**
   - Create a free account at `https://www.brevo.com`, verify your sender email address under **Senders & IP**, then generate an **SMTP Key** under **SMTP & API**.
   - In **Render Dashboard → Environment**, set:
     - `APP_PUBLIC_URL=https://machinemq.onrender.com`
     - `SMTP_HOST=smtp-relay.brevo.com`
     - `SMTP_PORT=587`
     - `SMTP_USERNAME=<your Brevo SMTP login>`
     - `SMTP_PASSWORD=<your Brevo SMTP key>` *(mark secret)*
     - `SMTP_USE_TLS=true`
     - `SMTP_USE_SSL=false`
     - `SMTP_FROM_EMAIL=<verified sender email>`
     - `SMTP_FROM_NAME=MachinaIQ`
2. **Option B — Google Workspace / Gmail App Password *(Fastest for small pilot, requires 2-Step Verification)*:**
   - Enable 2-Step Verification on the sender Google account → **Security → App passwords** → generate a 16-character App Password (never use your real Gmail password).
   - Set `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USE_TLS=true`, `SMTP_USE_SSL=false`, `SMTP_USERNAME=<sender@gmail.com>`, `SMTP_PASSWORD=<16-char app password>`, `SMTP_FROM_EMAIL=<sender@gmail.com>`.
3. **Option C — Resend SMTP *(Simple transactional option, 100 free emails/day)*:**
   - Verify domain at `https://resend.com`, set `SMTP_HOST=smtp.resend.com`, `SMTP_PORT=465`, `SMTP_USE_TLS=false`, `SMTP_USE_SSL=true`, `SMTP_USERNAME=resend`, `SMTP_PASSWORD=<API key>`.

| Variable | Example / Description |
| :--- | :--- |
| `APP_PUBLIC_URL` | `https://machinemq.onrender.com` |
| `SMTP_HOST` | e.g., `smtp-relay.brevo.com` / `smtp.gmail.com` |
| `SMTP_PORT` | `587` (STARTTLS) or `465` (SSL) |
| `SMTP_USERNAME` | SMTP login username |
| `SMTP_PASSWORD` | SMTP password / API key / app password (**secret**) |
| `SMTP_USE_TLS` | `true` (for port `587`) |
| `SMTP_USE_SSL` | `false` (`true` for port `465`) |
| `SMTP_FROM_EMAIL` | Verified sender email address |
| `SMTP_FROM_NAME` | `MachinaIQ` |

**Optional Token TTL Overrides (defaults shown):**
- `ACTIVATION_TOKEN_TTL_HOURS=48`
- `PASSWORD_RESET_TOKEN_TTL_MINUTES=60`
- `EMAIL_VERIFY_TOKEN_TTL_HOURS=24`

**Hardening Confirmed on Release Candidate (`feat/client-privacy-rbac`):**
- `POST /api/v1/admin/clients/{company_id}/users` returns **`403 Forbidden`** (audited as `ADMIN_CLIENT_USER_CREATE_DENIED`); owners cannot add admins or operators to existing client workspaces or redirect activation emails.
- `PATCH /api/v1/admin/clients/{company_id}/users/{user_id}` accepts only `is_active` and ignores injected `email`, `role`, or `password` fields.
- `POST /api/v1/admin/clients/{company_id}/users/{user_id}/resend-activation` accepts no email parameter, sends strictly to `user.email`, and fails `400` once activated.
- `GET /api/v1/admin/audit-logs` enforces both `audit_scope == 'PLATFORM'` **and** an explicit platform-action allowlist plus metadata-safe `updated_values` key filtering; `i9e5f6a7b801` no longer marks arbitrary `company_id IS NULL` rows as `PLATFORM`.
- Zero impersonation endpoints exist anywhere in `backend/app/api/`.
- `ensure_system_baseline()` in `bootstrap_service.py` never overwrites existing `password_hash`, `email`, `activation_status`, or `is_active` on restarts.

**Private Password Rotation Procedure for Existing Clients (Zero Owner Exposure):**
1. Do **not** ask clients for their new passwords or reset them from Super Admin (blocked `403`).
2. After deploying `i9e5f6a7b801` and configuring SMTP on Render, ask each existing client administrator (including `DEFAULT`):
   - Sign in with their existing password **once**.
   - Open **Settings → My Account & Security → Change Password**: enter current password, choose a new strong private password (8+ chars, letters & numbers), confirm, and click **Update Password** *(automatically signs out all other active devices)*.
   - Open **Settings → My Account & Security → Update Recovery Email (Verified)**: enter current password + their own company email, then click the verification link delivered to that inbox.
   - Verify future self-service recovery works via **Forgot password?** on `/login`.
3. Optionally **revoke and regenerate** any legacy desktop `MachinaIQ_Sync.exe` tokens under **Settings → Windows Desktop Two-Way Sync**.
4. **Once rotated, Render restart will NOT revert the password** — even if `DEFAULT_CLIENT_PASSWORD` still exists in Render env vars (and removing `DEFAULT_CLIENT_PASSWORD` from Render env after rotation is recommended for cleanliness).

**Safe Cutover Steps (ONLY after explicit owner approval — not yet deployed):**
1. Take a fresh Neon branch backup of `production` and run read-only `pg_dump` parity check.
2. Set the SMTP environment variables above in **Render Dashboard → Environment** (or accept `EMAIL_NOT_CONFIGURED` until SMTP credentials are ready). Keep `Auto-Deploy = Off`.
3. Merge `feat/client-privacy-rbac` into `main` and trigger **Manual Deploy → Deploy latest commit**.
4. Container startup runs `alembic upgrade head` (`h8d4e5f6a701` -> `i9e5f6a7b801`). Verify `/api/health` (`200`), `/api/ready` (`200`), `/docs` (`404`).
5. **Private Legacy Credential Rotation (Post-Deploy):**
   - Existing `DEFAULT` client logs in once with its prior password, immediately changes it under **Settings → My Account & Security → Change Password**, and sets/verifies a registered recovery email.
   - Revoke and re-issue any legacy desktop `MachinaIQ_Sync.exe` tokens from **Settings → Windows Desktop Two-Way Sync**.
6. **Verify Privacy & RBAC Live:**
   - Super Admin sees **no `ZIP` button**, **no password input**, **no password reset**, `403` on `/api/v1/machines`, `/jobs`, `/admin/clients/{id}/export`, `/admin/clients/{id}/users/{uid}/reset-password`, and only `PLATFORM` scope in `/api/v1/admin/audit-logs`.
   - Client Admin sees all 17 pages + `Settings → Team & Employee Accounts` + `Export Company Data (ZIP)`.
   - Operator sees 5 sidebar links and receives `403` on management/planning/reports/settings/export/admin endpoints.
7. **Rollback Plan:**
   - Revert deployment on Render to `ac3eadc` (keeping `Auto-Deploy = Off`).
   - Only run `alembic downgrade h8d4e5f6a701` if zero new `account_tokens` or `OPERATOR` accounts need to be preserved; otherwise **fix forward** so no customer data or account audit history is lost.
8. **Infrastructure Privacy Disclosure:**
   - Application-level RBAC prevents platform owners from accessing client data, passwords, or exports **inside MachinaIQ**. However, anyone holding direct **Neon PostgreSQL owner credentials**, **Render Dashboard access**, raw database backups, or SMTP provider logs still possesses infrastructure-level access. Client-held encryption keys are not implemented without separate approval.

---

## Historical Cutover Record: Initial Release (`5bd6edc` -> `g7c3d4e5f601`)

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
