# MachinaIQ Project Cleanup Report

**Date:** 2026-12-16
**Git Pre-Cleanup Checkpoint:** `checkpoint/pre-cleanup` (`20ee300`, local branch preserved)

## 1. Deleted Obsolete Auth & Role Management Files
| File Removed | Reason |
|---|---|
| `backend/app/api/v1/auth.py` | Login, refresh, logout, and password routes removed (unauthenticated workspace) |
| `backend/app/api/v1/users.py` | Individual user & role CRUD endpoints removed |
| `backend/app/schemas/auth.py` | Obsolete login/token/user Pydantic schemas removed |
| `backend/app/core/permissions.py` | Obsolete RBAC permission constants removed |
| `frontend/src/pages/LoginPage.tsx` | Login page removed (dashboard opens directly) |
| `frontend/src/pages/UsersRolesPage.tsx` | Users & Roles management page removed |
| `frontend/src/hooks/useAuth.tsx` | React authentication context removed |
| `frontend/tests/auth.test.tsx` | Obsolete login hydration test removed |
| `scripts/bootstrap_admin.py` | Interactive admin user creation script obsolete without logins |
| `scripts/prepare_e2e_browser_db.py` | Obsolete multi-user credential E2E seed helper |
| `scripts/verify_playwright.py` | Superseded early login/role E2E script (replaced by `e2e_browser_verify.py` and `live_demo_walkthrough.py`) |

## 2. Deleted Obsolete Deployment / Duplicate Documentation Files
| File Removed | Reason |
|---|---|
| `docker-compose.prod.yml` | Superseded on-premise LAN NGINX TLS multi-container config; cloud deployment uses single-container root `Dockerfile` + `render.yaml` |
| `scripts/export_offline_images.ps1` | Obsolete air-gapped LAN image tarball bundler |
| `docs/ADMIN_MANUAL.md`, `docs/SECURITY.md` | Contradicted unauthenticated workspace design |
| `docs/BACKUP_RESTORE.md`, `docs/USER_MANUAL.md` | Consolidated into root `DATABASE_BACKUP_RESTORE.md` and `USER_MANUAL.md` |
| `docs/COMPANY_DEPLOYMENT.md`, `docs/INSTALLATION_LINUX.md`, `docs/INSTALLATION_WINDOWS.md` | Consolidated into `FREE_DEPLOYMENT_GUIDE.md` and `README.md` |
| `docs/TESTING.md`, `docs/REQUIREMENTS.md`, `docs/ASSUMPTIONS.md`, `docs/CHANGELOG.md` | Consolidated into `PROGRESS.md` and `testing_reports/*` |
| `testing_reports/BUG_REPORT.md`, `PERFORMANCE_REPORT.md`, `REGRESSION_REPORT.md`, `SECURITY_TEST_REPORT.md`, `TEST_CASES.md`, `TEST_PLAN.md`, `TEST_RESULTS.md` | Consolidated into the 7 canonical reports in `testing_reports/` |

## 3. Removed Unused Dependencies
- **`apscheduler==3.10.4`** removed from `backend/requirements.txt` (zero imports in backend; reduces container image & RAM).
- **`argon2-cffi==23.1.0` & `PyJWT==2.10.1`** removed from `backend/requirements.txt` (zero auth/JWT usage remaining).
- **`zod`, `react-hook-form`, `@hookform/resolvers`** uninstalled from `frontend/package.json` & `package-lock.json` (zero imports; also resolved the only high-severity `zod` advisory reported by `npm audit`).
- Removed unused `UserSummary` TypeScript interface from `frontend/src/types/index.ts`.

## 4. Removed Disposable Runtime Artifacts & Untracked Historical Blobs
- Deleted temporary test databases (`storage/machinaiq_e2e_*.db`, `storage/machinaiq_reference_verify.db`, `storage/machinaiq_dev.db`, `backend/storage/machinaiq_dev.db`, `storage/manual_test_*`).
- Deleted temporary screenshots, WebM demo recordings, logs, and old generated reports from `storage/` and `backend/storage/` (latest verification screenshots & downloads preserved in the external artifact directory).
- Updated `.gitignore` and `.dockerignore` and untracked legacy runtime outputs (`git rm -r --cached`) so generated reports, `.db` files, `.env*`, caches, `node_modules`, and `.venv` are never pushed to GitHub or baked into the Render Docker context.

## 5. Preserved Essential Files
- Complete backend source (`backend/app/`), scheduling/capacity engine, Excel/CSV generators, Alembic migrations (`3` revisions including `ca93751823b7`), and all `30` backend tests.
- Complete React frontend (`17` functional pages, `AppLayout`, `LiveTimer`, `UrgentInsertModal`) and `7` Vitest tests.
- Production `Dockerfile`, `.dockerignore`, `.gitignore`, `render.yaml`, `docker-compose.yml` (local dev PG), `.env.example`, backup/restore scripts (LF verified), `reference/Master schedule for machine shop 20261118.xlsx` (unchanged illustrative reference), and technical specs in `docs/` (`WORKBOOK_ANALYSIS.md`, `DATABASE_DESIGN.md`, `SCHEDULING_ENGINE.md`, `REPORT_FORMAT.md`, `CSV_SCHEMA.md`, `ARCHITECTURE.md`, `API_DOCUMENTATION.md`).
