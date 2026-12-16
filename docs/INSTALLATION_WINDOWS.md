# Windows Installation & Local Development Guide

## 1. Prerequisites
- **Windows 10/11 Pro or Windows Server 2022**
- **Python 3.13** (or `uv`)
- **Node.js 22+ LTS** (`npm`)
- **Docker Desktop for Windows** (for containerized PostgreSQL + Nginx production/staging; *note: commercial Docker Desktop use by organizations with >250 employees or >\$10M annual revenue requires a paid Docker subscription; alternatively deploy on Ubuntu Server with free Docker Engine CE*).

## 2. Local Development Setup (PowerShell)
```powershell
cd C:\path\to\MachinaIQ
copy .env.example .env

# 1. Initialize Backend Virtual Environment
cd backend
uv venv .venv --python 3.13
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
cd ..

# 2. Create First-Run Administrator
.\backend\.venv\Scripts\python.exe .\scripts\bootstrap_admin.py --username admin --employee-id EMP-001 --full-name "System Administrator"

# 3. Optional Development Sample Data (NEVER run in production)
.\backend\.venv\Scripts\python.exe .\scripts\seed_dev.py --confirm-demo-data

# 4. Install & Build Frontend
cd frontend
npm install
npm run build
```

## 3. Running Locally
```powershell
# Terminal 1: Backend API + Report Worker
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload

# Terminal 2: Frontend Dev Server
cd frontend
npm run dev
```
Open `http://localhost:5173`.

## 4. Docker Production Deployment on Windows
```powershell
copy .env.example .env
# Edit .env: set APP_ENV=production, strong SECRET_KEY, strong POSTGRES_PASSWORD
docker compose -f docker-compose.prod.yml up -d --build
docker exec -it machinaiq-prod-backend python /app/scripts/bootstrap_admin.py
```
Production starts with an empty capacity dashboard (`0` machines, `0` jobs) and requires no Excel workbook; add actual company machines, working calendars, and jobs through the UI (Excel Import remains optional).

