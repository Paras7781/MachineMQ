from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.v1 import api_v1_router
from app.core.config import get_settings
from app.core.database import Base, get_engine, get_session_factory
from app.core.logging import configure_logging, set_correlation_id
from app.core.security import (
    extract_session_token,
    is_operator_route_allowed,
    resolve_session_actor,
    write_rate_limiter,
)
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
        from app.scheduling.engine import reconcile_overdue_schedules
        reconcile_overdue_schedules(db, account_elapsed_today=False, trigger_reason="startup_reconciliation", commit=False)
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
    allow_headers=["Authorization", "Content-Type", "X-Correlation-ID", "X-Sync-Token", "X-Workspace-Access"],
)


@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    cid = set_correlation_id(request.headers.get("X-Correlation-ID"))
    path = request.url.path
    if (
        settings.APP_ENV.lower() != "testing"
        and path.startswith("/api/v1/")
        and request.method in {"POST", "PUT", "PATCH", "DELETE"}
    ):
        forwarded_for = request.headers.get("X-Forwarded-For", "")
        client_ip = (
            forwarded_for.split(",")[0].strip()
            if forwarded_for.strip()
            else (request.client.host if request.client else "unknown")
        )
        write_rate_limiter.check(client_ip)

    if (
        path.startswith("/api/v1/")
        and request.method != "OPTIONS"
        and path not in {
            "/api/v1/auth/login",
            "/api/v1/auth/logout",
            "/api/v1/auth/me",
            "/api/v1/auth/activate",
            "/api/v1/auth/forgot-password",
            "/api/v1/auth/reset-password",
            "/api/v1/auth/verify-email",
        }
        and not path.startswith("/api/v1/admin")
        and path not in {"/api/v1/sync/state", "/api/v1/sync/push", "/api/v1/sync/confirm-delete"}
    ):
        from fastapi import HTTPException

        raw_token = extract_session_token(request)
        with get_session_factory()() as db:
            try:
                actor, _sess, _user, _company = resolve_session_actor(
                    db, raw_token, enforce_license=True, touch_activity=False
                )
                if actor.is_super_admin:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Owner accounts must use the Super Admin Panel."},
                        headers={"X-Correlation-ID": cid},
                    )
                if actor.role == "OPERATOR" and not is_operator_route_allowed(request.method, path):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Operator accounts do not have permission for this management action."},
                        headers={"X-Correlation-ID": cid},
                    )
            except HTTPException as exc:
                content = exc.detail if isinstance(exc.detail, dict) else {"detail": exc.detail}
                return JSONResponse(
                    status_code=exc.status_code,
                    content=content,
                    headers={"X-Correlation-ID": cid},
                )
    elif path.startswith("/api/v1/admin") and request.method != "OPTIONS":
        from fastapi import HTTPException

        raw_token = extract_session_token(request)
        with get_session_factory()() as db:
            try:
                actor, _sess, _user, _company = resolve_session_actor(
                    db, raw_token, enforce_license=False, touch_activity=False
                )
                if not actor.is_super_admin:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Owner administrator privileges required."},
                        headers={"X-Correlation-ID": cid},
                    )
            except HTTPException as exc:
                content = exc.detail if isinstance(exc.detail, dict) else {"detail": exc.detail}
                return JSONResponse(
                    status_code=exc.status_code,
                    content=content,
                    headers={"X-Correlation-ID": cid},
                )
    elif path in {"/api/v1/sync/state", "/api/v1/sync/push", "/api/v1/sync/confirm-delete"} and request.method != "OPTIONS":
        from fastapi import HTTPException
        from app.services.sync_service import authenticate_sync_token

        sync_token = request.headers.get("X-Sync-Token")
        with get_session_factory()() as db:
            try:
                authenticate_sync_token(db, sync_token)
            except HTTPException as exc:
                content = exc.detail if isinstance(exc.detail, dict) else {"detail": exc.detail}
                return JSONResponse(
                    status_code=exc.status_code,
                    content=content,
                    headers={"X-Correlation-ID": cid},
                )

    response = await call_next(request)
    response.headers["X-Correlation-ID"] = cid
    if request.url.path.startswith("/api/v1/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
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


@app.api_route(
    "/api/{full_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
def api_not_found(full_path: str):
    return JSONResponse(status_code=404, content={"detail": "API endpoint not found"})


def _resolve_frontend_dist() -> Path | None:
    if settings.FRONTEND_DIST_DIR:
        candidate = Path(settings.FRONTEND_DIST_DIR).resolve()
        if (candidate / "index.html").is_file():
            return candidate
    for candidate in (
        Path("/app/frontend_dist"),
        Path(__file__).resolve().parents[2] / "frontend" / "dist",
    ):
        if (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


_frontend_dist = _resolve_frontend_dist()
if _frontend_dist is not None:
    assets_dir = _frontend_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        normalized = full_path.strip("/")
        if (
            normalized == "api"
            or normalized.startswith("api/")
            or normalized in {"docs", "docs/oauth2-redirect", "redoc", "openapi.json"}
        ):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        if full_path:
            target = (_frontend_dist / full_path).resolve()
            if target.is_relative_to(_frontend_dist) and target.is_file():
                return FileResponse(str(target))
        return FileResponse(str(_frontend_dist / "index.html"))


