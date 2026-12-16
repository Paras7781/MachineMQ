# MachinaIQ Security Architecture

## 1. Authentication & Passwords
- Passwords hashed with **Argon2id** (`argon2-cffi`, time_cost=2, memory_cost=65536, parallelism=2).
- JWT access tokens delivered both in response body and **HttpOnly, SameSite=Lax** cookies (`COOKIE_SECURE=true` when HTTPS is enabled).
- Login rate limiting (`LOGIN_RATE_LIMIT_MAX_ATTEMPTS=10` per `300s` per IP + username).
- Production startup rejects default `SECRET_KEY`, SQLite databases, and public OpenAPI docs (`APP_ENV=production`).

## 2. Authorization (RBAC)
- Every protected FastAPI endpoint enforces `require_permission("<perm>")` server-side.
- Five standard roles (`ADMIN`, `PLANNER`, `OPERATOR`, `SUPERVISOR`, `VIEWER`) with fine-grained permission mappings stored in PostgreSQL.

## 3. Data & Transport Security
- SQLAlchemy ORM parameterized queries prevent SQL injection.
- React JSX escaping prevents reflected/stored XSS.
- CSV exports neutralize formula injection (`=`, `+`, `-`, `@`, `\t`, `\r`).
- Uploaded `.xlsx` files are validated for extension, size (15 MB max), workbook structure, and formula errors (`#REF!`, `#DIV/0!`, etc.) without executing macros or formulas.
- PostgreSQL is isolated on the internal Docker network (`internal` bridge) and never exposed to shop-floor PCs.
- Audit logs redact sensitive keys (`password`, `token`, `secret`) and cannot be edited via application APIs.

