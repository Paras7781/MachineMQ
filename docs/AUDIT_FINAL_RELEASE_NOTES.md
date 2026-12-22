# MachinaIQ — Final Audit Hardening & Release Notes

**Base Commit:** `613c864` (HTML/CSS/JS/React.js frontend + tenant-isolation hotfix + Pause Job validation)  
**Scope:** Two approved surgical audit hardening fixes + tenant-scoping tightening in `build_capacity_context`.  
**Schema / UI / Mobile:** Zero DB schema changes, zero Alembic migrations, zero UI redesigns, mobile sidebar intentionally left untouched (Windows desktop priority), Electron development remains on hold until live acceptance completes.

## 1. Changes Included
1. **HTTP Security Response Headers** (`backend/app/main.py`):
   - Added `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Permissions-Policy: camera=(), microphone=(), geolocation=()` on responses.
2. **Capacity Checker Query Optimization** (`backend/app/scheduling/capacity_checker.py`):
   - Preloaded `CapacityContext` once per evaluation (`build_capacity_context`) and passed `ctx=cap_ctx` into `get_machine_day_summary(...)`, eliminating N×days SQL query amplification.
   - Local PostgreSQL 18.7 benchmark (`30` machines, `250` jobs, `750` allocations, `3` companies): **`1,807.5ms` avg / `2,583.1ms` max → `39.8ms` avg / `48.2ms` max (`45×` faster)**.
3. **In-Memory `CapacityContext` Tenant Scoping** (`backend/app/scheduling/calculations.py`):
   - Added `.join(Machine, ...).where(Machine.company_id == company_id)` to the `DailyMachineAllocation` and `JobProgressEntry` aggregate queries inside `build_capacity_context`.
   - Exact parity verified across 6 complex days (interval-union PM+BD downtime, normal + overnight shifts, holiday, working Sunday, overtime/reduced exceptions, allocations, and zero cross-tenant leakage).

## 2. Dependency Security Checks
- **Frontend (`npm audit --omit=dev`):** `0` vulnerabilities found.
- **Backend (`pip-audit`):** **NOT EXECUTED** (`pip-audit` is not installed in the local virtual environment). Recommend running `pip-audit` or GitHub Dependabot scanning before broader commercial rollout.

## 3. Unexecuted / Deferred Audit Scenarios
- **Larger-scale load tests** (e.g., `100+` machines, `1,000+` concurrent jobs, `50+` simultaneous SSE clients, Render Free `0.1 CPU / 512 MB RAM` sustained soak test): **NOT EXECUTED**.
- **External penetration test / automated DAST scan (OWASP ZAP / Burp):** **NOT EXECUTED**.
- **Mobile sidebar collapse at `390×844`:** Intentionally deferred (Windows desktop priority).
- **Electron desktop packaging:** On hold until this release is deployed and live acceptance testing completes.
- **Live Render deploy smoke test:** Pending deployment of this commit.
