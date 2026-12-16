# MachinaIQ Deployment Checklist (Render Free + Neon Free PostgreSQL)

## Pre-Deployment (Completed in Repository)
- [x] Multi-stage production `Dockerfile` configured at repository root (builds Vite frontend + serves static SPA + FastAPI/SSE on `0.0.0.0:${PORT:-8000}`).
- [x] `render.yaml` Blueprint configured (`machinaiq`, `docker`, `free`, `singapore`, `main`, `/api/ready`).
- [x] `.dockerignore` and `.gitignore` exclude `.venv`, `node_modules`, `.env`, SQLite `.db`, logs, screenshots, and runtime reports.
- [x] `DATABASE_URL` auto-normalization (`postgres://` / `postgresql://` -> `postgresql+psycopg://`) + Alembic `env.py` escaping.
- [x] Production `Settings` validator rejects SQLite and `OPENAPI_ENABLED=true` when `APP_ENV=production`.
- [x] Report binary fallback (`content_bytes` in `generated_reports`) and startup interrupted-job recovery implemented.
- [x] LF (`\n`) line endings verified on `scripts/backup.sh` and `scripts/restore.sh`.
- [x] Zero secrets, `.env`, or sample databases in Git working tree or history.

## Remaining Steps on Neon & Render (Manual Owner Actions)
- [ ] In **Render Dashboard**, configure New Web Service from `https://github.com/Paras7781/MachineMQ` (`main`, `Singapore`, `Docker`, `Free`) per [FREE_DEPLOYMENT_GUIDE.md](file:///C:/Users/choug/OneDrive/Desktop/MachinaIQ/FREE_DEPLOYMENT_GUIDE.md).
- [ ] Copy direct Neon `postgresql://...?sslmode=require` connection string into Render `DATABASE_URL` secret env var (never commit to Git).
- [ ] Set `APP_ENV=production`, `OPENAPI_ENABLED=false`, `CORS_ORIGINS=https://<your-service>.onrender.com`, `FRONTEND_DIST_DIR=/app/frontend_dist`, `STORAGE_ROOT=/app/storage`.
- [ ] Trigger deploy and verify `GET /api/health` and `GET /api/ready` return HTTP 200.
- [ ] Open website root `/` -> confirm empty Capacity Dashboard (`0` machines, `0` jobs), add a test machine & job, confirm PostgreSQL persistence across browser refresh and container restart, run Neon `pg_dump`/`pg_restore` drill, then clear test data if needed before shop-floor use.
- [ ] Add Render/proxy access protection if confidential company data will be stored.
