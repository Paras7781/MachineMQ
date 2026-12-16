# Changelog

## [1.0.0] - 2026-12-06
### Added
- Complete FastAPI modular monolith backend with 31 normalized PostgreSQL tables and Alembic migrations.
- Argon2id authentication, JWT + HttpOnly cookie sessions, login rate limiting, and 5-role RBAC enforcement.
- Integer-minute capacity & utilization engine (`Asia/Kolkata`, Mon–Sat 22h default, Sunday 0h, holidays, shifts, downtime, exceptions).
- Concurrency-safe job execution state machine with pause, urgent job insertion (including nested interruptions & rescheduling preview), resume, breakdown handling, and overrun preservation.
- OpenPyXL Excel generator (`Monthly Planning`, `UTILIZATION`), formula-injection-safe CSV exporter, durable debounced report worker, and dry-run Excel import wizard.
- React + TypeScript + Tailwind CSS industrial desktop UI covering all 15 navigation modules, Recharts analytics, interactive Gantt chart, and SSE real-time synchronization.
- Docker Compose (dev & prod), Nginx reverse proxy, verified backup/restore scripts, and full operational documentation.

