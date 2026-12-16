# MachinaIQ REST API Documentation (`/api/v1`)

In development (`OPENAPI_ENABLED=true`), interactive Swagger UI is available at `/api/docs` and ReDoc at `/api/redoc`. In production, `OPENAPI_ENABLED=false` restricts schema exposure.

## Health & Readiness
- `GET /api/health` — Liveness probe
- `GET /api/ready` — Database connectivity check

## Authentication
- `POST /api/v1/auth/login` — Login with username or employee ID; returns JWT + HttpOnly cookie
- `POST /api/v1/auth/refresh` — Rotate access/refresh tokens
- `POST /api/v1/auth/logout` — Clear session cookie & audit logout
- `GET /api/v1/auth/me` — Current user profile and resolved permissions
- `POST /api/v1/auth/change-password` — Authenticated password change

## Users & Roles
- `GET /api/v1/users`, `POST /api/v1/users`, `PATCH /api/v1/users/{id}`, `POST /api/v1/users/{id}/reset-password`
- `GET /api/v1/roles`, `GET /api/v1/permissions`, `PUT /api/v1/roles/{id}/permissions`

## Machines
- `GET/POST /api/v1/machines/categories`
- `GET/POST /api/v1/machines`, `PATCH /api/v1/machines/{id}`
- `GET /api/v1/machines/{id}/queue`, `GET /api/v1/machines/{id}/history`

## Tool Jobs & Shop-Floor Execution
- `GET/POST /api/v1/jobs`, `GET/PATCH /api/v1/jobs/{id}`
- `POST /api/v1/jobs/{id}/start` — Start job on machine (row-locked, single active session enforced)
- `POST /api/v1/jobs/{id}/progress` — Log completed hours or authorized supervisor correction
- `POST /api/v1/jobs/{id}/pause` — Pause with mandatory safe-stop confirmation & reason
- `POST /api/v1/jobs/{id}/resume` — Resume paused job preserving completed/remaining hours
- `POST /api/v1/jobs/{id}/complete` — Complete job & offer interrupted paused job for resume
- `POST /api/v1/jobs/{id}/cancel` — Cancel non-running job
- `POST /api/v1/jobs/urgent/insert` — Preview (`preview_only=true`) or commit urgent job interruption
- `POST /api/v1/jobs/breakdown` — Report machine breakdown/maintenance and safely pause active work
- `GET /api/v1/jobs/{id}/history` — Sessions, interruptions, progress entries, status transitions

## Planning, Gantt & Calendar
- `GET /api/v1/planning/monthly` — Dynamic monthly matrix
- `PUT /api/v1/planning/allocations`, `POST /api/v1/planning/allocations/bulk`
- `POST /api/v1/planning/queue/reorder`
- `GET /api/v1/planning/gantt`, `POST /api/v1/planning/segments/reschedule`
- `GET/POST /api/v1/calendar/shifts`, `POST /api/v1/calendar/machine-shifts`
- `GET/POST/DELETE /api/v1/calendar/holidays`, `GET/POST /api/v1/calendar/exceptions`
- `GET /api/v1/calendar/downtime`, `POST /api/v1/calendar/downtime/{id}/resolve`

## Dashboard, Utilization, Reports & Imports
- `GET /api/v1/dashboard/overview`, `GET /api/v1/utilization`, `GET /api/v1/analytics/reports`
- `POST /api/v1/reports/generate`, `GET /api/v1/reports/status`, `GET /api/v1/reports/history`
- `GET /api/v1/reports/download/latest`, `GET /api/v1/reports/download/zip`, `GET /api/v1/reports/download/{id}`
- `POST /api/v1/imports/preview`, `POST /api/v1/imports/commit`, `GET /api/v1/imports/batches`

## System & Real-Time
- `GET /api/v1/notifications`, `POST /api/v1/notifications/{id}/read`, `POST /api/v1/notifications/read-all`
- `GET /api/v1/audit-logs`, `GET/PUT /api/v1/settings`
- `GET /api/v1/events/stream` (SSE), `GET /api/v1/events/since`

