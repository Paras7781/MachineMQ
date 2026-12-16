# Multi-stage production Dockerfile for Render Free Web Service (512 MB RAM, 0.1 CPU)
# Serves both FastAPI API + SSE + compiled React SPA from a single origin on 0.0.0.0:${PORT:-8000}

FROM node:20-alpine AS frontend-builder
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    OPENAPI_ENABLED=false \
    FRONTEND_DIST_DIR=/app/frontend_dist \
    STORAGE_ROOT=/app/storage \
    PORT=8000

RUN apt-get update && apt-get install -y --no-install-recommends \
    postgresql-client \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./
COPY scripts/backup.sh scripts/restore.sh /app/scripts/
COPY --from=frontend-builder /src/frontend/dist /app/frontend_dist

RUN chmod +x /app/scripts/backup.sh /app/scripts/restore.sh && \
    mkdir -p /app/storage/reports /app/storage/templates /app/storage/backups

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/api/health" || exit 1

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
