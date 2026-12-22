# MachinaIQ System Architecture

## 1. Architectural Style
MachinaIQ uses a **modular monolithic architecture** designed for reliable on-premise deployment on a company server without internet connectivity or unnecessary microservice overhead.

```mermaid
flowchart TB
    Browser["Shop-Floor / Planner / Management Browsers (LAN)"] --> Nginx["Nginx Reverse Proxy (HTTP/HTTPS)"]
    Nginx --> Frontend["HTML5 + CSS3 + JavaScript (ES6+) + React.js SPA (Static Bundle)"]
    Nginx --> Backend["FastAPI Modular Monolith (/api/v1 + SSE)"]
    Backend --> DB["PostgreSQL 16 (Single Source of Truth)"]
    Worker["Dedicated Report & Backup Worker"] --> DB
    Backend --> Storage["Local Storage (reports/ templates/ backups/)"]
    Worker --> Storage
```

## 2. Backend Module Layout (`backend/app/`)
- `core/`: Settings (`pydantic-settings`), Argon2id hashing, JWT authentication, RBAC permission dependencies, login rate limiter, structured JSON/text logging, correlation ID middleware, database session management.
- `models/`: SQLAlchemy 2.x ORM models covering all 31 normalized domain tables.
- `schemas/`: Strict Pydantic v2 request/response DTOs.
- `scheduling/`: Deterministic integer-minute capacity engine, utilization calculator, conflict detector, job state machine, urgent job insertion & rescheduling preview/commit.
- `services/`: Business logic modules (`auth_service`, `machine_service`, `job_service`, `planning_service`, `execution_service`, `calendar_service`, `report_service`, `import_service`, `audit_service`, `notification_service`, `realtime_service`).
- `api/v1/`: Versioned FastAPI routers enforcing permission dependencies and mapping services to clean REST endpoints + SSE stream (`/api/v1/events/stream`).
- `reporting/`: OpenPyXL master schedule generator, template adapter, CSV generator (with formula-injection protection), and analytics query engine.
- `importing/`: Untrusted Excel parser, header detector, validator, dry-run diff preview, transactional importer.
- `workers/`: Durable database-backed report generation worker (debouncing, atomic replacement, retries) and automated backup/retention scheduler.

## 3. Frontend Module Layout (`frontend/src/`)
- `api/` & `services/`: Typed API client (`fetch` with credential/token refresh, correlation handling, SSE client).
- `hooks/`: TanStack Query hooks, permission hooks, SSE live invalidation hook, theme/sidebar state.
- `layouts/`: Collapsible sidebar shell, industrial header (logo, company, live clock, active shift, planning month selector, notification bell, profile menu).
- `pages/`: Dedicated lazy-loaded pages for all 15 navigation sections.
- `components/`: Reusable accessible UI primitives, KPI cards, Machine Monitoring Cards, Interactive Gantt Chart, Monthly Planning Virtualized Grid, Urgent Job Insertion Modal, Confirmation Dialogs.

## 4. Concurrency & Real-Time Synchronization
1. **Row-Level Locking & Constraints**: Critical machine execution transitions (`start`, `pause`, `resume`, `urgent_insert`, `complete`) lock the `machines` row (`SELECT ... FOR UPDATE` on PostgreSQL) and rely on a unique partial index (`uq_active_session_per_machine` on `job_execution_sessions` where `session_status IN ('ACTIVE', 'SETUP')`) to guarantee at most one active session per machine.
2. **Multi-PC Real-Time Sync**: State-changing endpoints commit to PostgreSQL and append a `realtime_events` record (and notify in-process SSE subscribers). Connected browsers subscribe to `/api/v1/events/stream` and automatically invalidate affected TanStack Query caches; clients poll/catch up from `last_event_id` on reconnect so multi-worker deployments remain synchronized.

