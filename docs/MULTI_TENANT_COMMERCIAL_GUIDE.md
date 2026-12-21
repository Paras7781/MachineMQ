# MachinaIQ — Multi-Client Commercial Licensing & Owner Admin Guide

**Branch:** `feat/multi-tenant-license-platform`  
**Alembic Migration:** `h8d4e5f6a701` (chained from `g7c3d4e5f601`)  
**Status:** Ready for owner review — **not yet merged or deployed to Render/Neon production**.

---

## 1. Architecture Overview

MachinaIQ now operates as a **multi-client, license-controlled SaaS platform** on your existing Render + Neon PostgreSQL infrastructure:

- **Authentication & Sessions:** Replaces shared-workspace access with **Argon2id password hashing** (`argon2-cffi`) and **server-authoritative opaque sessions** stored hashed in `auth_sessions` (`HttpOnly`, `SameSite=Lax`, `Secure` cookie `machinaiq_session`, plus `Authorization: Bearer` support).
- **Separate Owner Super Admin Panel (`/admin`):** Accessible exclusively to owner accounts (`is_super_admin = True`). Ordinary client logins always receive `403 Forbidden` on `/api/v1/admin/*` and are redirected to `/`.
- **Hard Tenant Isolation (`company_id`):** Every query, ID lookup, export, notification, audit log, application setting, import batch, generated report, disk path (`storage/reports/company_{id}/`), SSE stream (`RealtimeBroker` filtered by `company_id`), and desktop `X-Sync-Token` is strictly isolated per `company_id`.
- **Server-Side License Enforcement:** Evaluated on every API request, login, desktop sync call, and periodically inside live SSE streams (`license_revoked` closes expired/suspended streams immediately):
  - **Active Demo** (`ACTIVE_DEMO`) — valid for 7, 15, 30, or custom days; shows a subtle expiry badge in the header.
  - **Active Purchased** (`ACTIVE_PURCHASED`) — term-based or lifetime validity.
  - **Expired** (`EXPIRED`) — blocks API/login/SSE/sync with `HTTP 403` and displays a professional Expiry Screen; preserves all client data.
  - **Suspended** (`SUSPENDED`) — immediately revokes active sessions and blocks API/login/SSE/sync with `HTTP 403`; preserves all client data.
- **Backward Compatibility:** Existing `DEFAULT` company production records (machines, jobs, allocations, sessions, reports, settings, audit logs, notifications, sync tokens) are preserved intact and backfilled to `company_id = DEFAULT.id` with `license_type = 'PURCHASED'`, `license_status = 'ACTIVE'`, `is_lifetime = True`.
- **Preserved Features:** All 17 MachinaIQ pages, **In-Application Spreadsheet View** (inside each client's isolated workspace), optional legacy `MachinaIQ_Sync.exe`, and the current `ecf7136` free-text **Capacity Checker** (`Job Order *` input with searchable category/machine dropdowns). *(Note: if you want the previously reverted existing-job selector re-enabled in Capacity Checker, confirm separately before deployment.)*

---

## 2. Screenshots

### Login Page
![MachinaIQ Login Page](screenshots/multi_tenant/01_login_page.png)

### Owner Super Admin Panel & Generated Credentials
![One-Time Client Credentials Modal](screenshots/multi_tenant/02_client_credentials_modal.png)
![Owner Super Admin Panel](screenshots/multi_tenant/03_super_admin_panel.png)

### Client Demo Workspace (17 Pages + Isolated Spreadsheet View)
![Client Demo Workspace](screenshots/multi_tenant/04_client_demo_workspace.png)

### Suspended & Expired Screens (Data Preserved)
![Suspended Workspace Screen](screenshots/multi_tenant/05_suspended_screen.png)
![Expired Demo Screen](screenshots/multi_tenant/06_expired_screen.png)

### Platform Audit Logs
![Platform Audit Logs](screenshots/multi_tenant/07_admin_audit_logs.png)

---

## 3. Environment Variables Required Before Production Deployment

Configure these in **Render Dashboard → Environment** (never commit credentials to Git):

| Variable | Purpose |
| --- | --- |
| `OWNER_ADMIN_USERNAME` | Owner Super Admin login username (e.g., your private owner handle) |
| `OWNER_ADMIN_PASSWORD` | Strong owner password (minimum 12+ chars, random) |
| `OWNER_ADMIN_FULL_NAME` | Optional display name (`Application Owner`) |
| `OWNER_ADMIN_EMAIL` | Optional owner email |
| `OWNER_CONTACT_INFO` | Message/email/phone shown on **Expired** / **Suspended** screens |
| `DEFAULT_CLIENT_USERNAME` | Initial login username for the existing `DEFAULT` production client |
| `DEFAULT_CLIENT_PASSWORD` | Initial strong password for the existing `DEFAULT` production client |
| `SESSION_TTL_HOURS` | Optional session lifetime in hours (default `24`) |
| `DATABASE_URL` | Existing Neon PostgreSQL connection string (keep unchanged) |
| `SECRET_KEY` | Existing strong 256-bit secret (keep unchanged) |

*(If `OWNER_ADMIN_PASSWORD` is left blank, owner login stays disabled — there is zero hardcoded default password.)*

---

## 4. Safe Production Deployment Checklist (Neon + Render)

1. **Create fresh Neon backup branch** (e.g., `backup-pre-multitenant-<date>`) from `production`.
2. **Test `alembic upgrade head` on an isolated Neon branch** (e.g., clone of `production`) first: confirm `h8d4e5f6a701` succeeds, `DEFAULT` row has `license_type='PURCHASED'`, `is_lifetime=true`, and row counts match exactly.
3. **Add the required env vars** above in Render Dashboard while keeping `AUTO_DEPLOY=OFF`.
4. **Merge `feat/multi-tenant-license-platform` into `main`**, push to GitHub, and trigger **Manual Deploy → Deploy latest commit**.
5. **Run migration (`alembic upgrade head`)** if not run automatically during container startup.
6. **Verify live:**
   - Unauthenticated `GET /api/v1/machines` → `401`
   - Owner login at `/` routes to `/admin`; sees existing `DEFAULT` workspace intact with `Active Purchased / Lifetime`.
   - `DEFAULT` client login sees all existing machines, jobs, schedules, Spreadsheet View, and reports, and receives `403` on `/admin`.
   - Create a synthetic test demo client (e.g., 7-day demo), confirm isolation, test Suspend & Reactivate, then verify `/docs`, `/redoc`, `/openapi.json` stay `404`.
