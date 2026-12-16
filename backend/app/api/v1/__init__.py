from fastapi import APIRouter

from app.api.v1 import analytics, auth, calendar, capacity, jobs, machines, planning, reports, system, users

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(auth.router)
api_v1_router.include_router(users.router)
api_v1_router.include_router(machines.router)
api_v1_router.include_router(jobs.router)
api_v1_router.include_router(planning.router)
api_v1_router.include_router(calendar.router)
api_v1_router.include_router(capacity.router)
api_v1_router.include_router(analytics.router)
api_v1_router.include_router(reports.router)
api_v1_router.include_router(system.router)

