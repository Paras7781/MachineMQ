# MachinaIQ Free Cloud Deployment Guide (Render + Neon PostgreSQL)

**Target Monthly Cost:** ₹0 (Free Tier)

## Architecture Summary
- **Web Service:** Single Render Free Docker container (`512 MB RAM`, `0.1 CPU`, Singapore region, free `.onrender.com` HTTPS subdomain).
  - Multi-stage `Dockerfile` compiles React/Vite static assets and embeds them into the FastAPI runtime (`/app/frontend_dist`), serving frontend UI, `/api/v1/*` JSON endpoints, and `/api/v1/events/stream` SSE from a **single HTTPS origin**.
  - On startup (`CMD`), the container runs `alembic upgrade head` automatically before launching `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}`.
  - Report outputs (`.xlsx` and `.csv`) are saved to `generated_reports.content_bytes` in PostgreSQL so downloads remain available across Render Free container sleeps and restarts without a paid disk.
- **Database:** Neon Free PostgreSQL (`Project: MachinaIQ`, `Branch: production`, `Database: neondb`, `Region: AWS Singapore`).

> **Security Warning:** Individual authentication has been removed. Any visitor to your Render URL can read or alter data. Use this unauthenticated deployment only for evaluation, staging, or until the company approves appropriate access restrictions.

---

## Exact Render New Web Service Configuration

Enter these exact values in the Render Dashboard when creating the Web Service:

| Render Field | Exact Value |
|---|---|
| **Repository** | `https://github.com/Paras7781/MachineMQ` |
| **Name** | `machinaiq` |
| **Language** | `Docker` |
| **Branch** | `main` |
| **Region** | `Singapore` |
| **Root Directory** | `.` *(leave blank / repository root)* |
| **Instance Type** | `Free` *(₹0/month, 512 MB RAM, 0.1 CPU)* |
| **Docker Build Context Directory** | `.` |
| **Dockerfile Path** | `./Dockerfile` |
| **Docker Command** | *(Leave blank — uses `CMD` in `Dockerfile`: `sh -c "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"`)* |
| **Health Check Path** | `/api/ready` |
| **Auto-Deploy** | `Yes` *(on push to `main`)* |

---

## Exact Environment Variables on Render

Add these keys in Render **Environment -> Environment Variables**:

| Variable | Required Value / Instructions |
|---|---|
| `APP_ENV` | `production` |
| `OPENAPI_ENABLED` | `false` *(required by `Settings` validator when `APP_ENV=production`)* |
| `COMPANY_NAME` | `Precision Mechanical Works` *(or your company name)* |
| `COMPANY_TIMEZONE` | `Asia/Kolkata` |
| `DATABASE_URL` | **Secret:** Paste your Neon direct connection string from the Neon Console (`postgresql://<user>:<password>@<neon-host>/neondb?sslmode=require`). Avoid the `-pooler` suffix so Alembic transactional DDL migrations and session state behave consistently; SSL must stay `sslmode=require`. Never commit this value to Git. |
| `CORS_ORIGINS` | `https://machinaiq.onrender.com` *(update to your exact Render URL if different)* |
| `LOG_LEVEL` | `INFO` |
| `REPORT_AUTO_REGENERATE_DEFAULT` | `true` |
| `REPORT_DEBOUNCE_SECONDS` | `2` |
| `FRONTEND_DIST_DIR` | `/app/frontend_dist` |
| `STORAGE_ROOT` | `/app/storage` |

---

## Free-Tier Behaviour & Limitations

1. **Cold Starts / Sleep:** Render Free spins down after ~15 minutes of inactivity. First request after sleep takes ~30–60 seconds while Render wakes the container and Neon wakes its PostgreSQL compute.
2. **Background Report Worker:** Runs inside the FastAPI lifespan (`ReportWorkerThread`). While Render is asleep, pending `ReportGenerationJob` rows pause in PostgreSQL; on wake (`recover_interrupted_report_jobs()`), interrupted/pending jobs automatically resume. Clicking any Download button also generates fresh files from PostgreSQL on demand if missing.
3. **Workload Bounds (512 MB RAM / 0.1 CPU):** Measured smoothly up to `50 machines / 1,000 jobs` (`<1s` API responses, `~25.5 MB` traced Python allocation), whereas exporting massive full-matrix `20 machines × 10,000 jobs` synchronously exceeds single-request timeout limits (>120s).
4. **No Sample Data Inserted:** Container startup executes `alembic upgrade head` and `ensure_system_baseline()` (default company record + `ApplicationSetting` keys only). Zero machines, jobs, or workbook records are inserted.

---

## Post-Deploy Smoke Verification

After clicking **Deploy Web Service**:
1. Check `GET https://<your-service>.onrender.com/api/health` -> `{"status":"ok","service":"MachinaIQ","env":"production"}`
2. Check `GET https://<your-service>.onrender.com/api/ready` -> `{"status":"ready","database":"connected"}`
3. Open `https://<your-service>.onrender.com/` directly in Chrome -> Capacity Dashboard opens with `0` machines and `0` jobs and **Add Machine** CTA.
4. Hard-refresh `/planning` in the browser to verify SPA fallback routing works without 404 errors.
