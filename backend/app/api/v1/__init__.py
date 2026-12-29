from fastapi import APIRouter

from app.api.v1 import (
    admin,
    analytics,
    auth,
    calendar,
    capacity,
    jobs,
    machines,
    planning,
    reports,
    spreadsheet,
    sync,
    system,
    tools_catalog,
    workspace,
)

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(auth.router)
api_v1_router.include_router(admin.router)
api_v1_router.include_router(workspace.router)
api_v1_router.include_router(machines.router)
api_v1_router.include_router(spreadsheet.router)
api_v1_router.include_router(jobs.router)
api_v1_router.include_router(planning.router)
api_v1_router.include_router(calendar.router)
api_v1_router.include_router(capacity.router)
api_v1_router.include_router(tools_catalog.router)
api_v1_router.include_router(analytics.router)
api_v1_router.include_router(reports.router)
api_v1_router.include_router(sync.router)
api_v1_router.include_router(system.router)
