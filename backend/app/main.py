from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.v1 import api_v1_router
from app.core.config import get_settings
from app.core.database import Base, get_engine, get_session_factory
from app.core.logging import configure_logging, set_correlation_id
from app.services.bootstrap_service import ensure_system_baseline
from app.workers.report_worker import ReportWorkerThread

settings = get_settings()
configure_logging(settings.LOG_LEVEL)
report_worker = ReportWorkerThread(poll_interval_seconds=2.0)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Ensure storage directories exist
    settings.reports_path.mkdir(parents=True, exist_ok=True)
    settings.templates_path.mkdir(parents=True, exist_ok=True)
    settings.backups_path.mkdir(parents=True, exist_ok=True)

    # Ensure tables exist in dev/test and baseline RBAC/company/shifts exist
    if settings.DATABASE_URL.startswith("sqlite"):
        Base.metadata.create_all(bind=get_engine())
    with get_session_factory()() as db:
        ensure_system_baseline(db)
        db.commit()

    report_worker.start()
    try:
        yield
    finally:
        report_worker.stop()


app = FastAPI(
    title="MachinaIQ API",
    version="1.0.0",
    description="Machine Shop Capacity Planning and Production Scheduling System",
    docs_url="/api/docs" if settings.OPENAPI_ENABLED else None,
    redoc_url="/api/redoc" if settings.OPENAPI_ENABLED else None,
    openapi_url="/api/openapi.json" if settings.OPENAPI_ENABLED else None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
)


@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    cid = set_correlation_id(request.headers.get("X-Correlation-ID"))
    response = await call_next(request)
    response.headers["X-Correlation-ID"] = cid
    if request.url.path.startswith("/api/v1/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/health", tags=["Health"])
def health_check():
    return {"status": "ok", "service": "MachinaIQ", "env": settings.APP_ENV}


@app.get("/api/ready", tags=["Health"])
def readiness_check():
    try:
        with get_session_factory()() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "connected"}
    except Exception as exc:
        return JSONResponse(status_code=503, content={"status": "not_ready", "error": str(exc)})


app.include_router(api_v1_router)

