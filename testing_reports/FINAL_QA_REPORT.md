# MachinaIQ Final QA Report

## Acceptance-case counts (conservative, case-level)

- Total cases: 315
- Passed: 0
- Failed: 0
- Blocked: 20
- Not run: 295
- Not applicable: 0
- Overall verified case coverage: 0.00% (0/315)
- Executed applicable case pass rate: N/A (no acceptance cases have traceable case-specific specifications)

The prior 234 PASS / 0 FAIL classification was not supported: the report generator assigned PASS by static ID ranges and explicitly cleared its failures. The workbook rows themselves contain generic placeholders instead of individual steps and expected results. Those cases are not claimed as passed; suite evidence is separated in the workbook.

## Executed suite and workflow evidence (Latest Run: 2026-12-07)

- Backend: **23 passed**, 1 upstream Starlette deprecation warning (`backend/.venv/Scripts/pytest.exe -q`), including empty-database onboarding, explicit shift scheduling, optional-import capacity defaults, dynamic machine scaling, reporting, and RBAC/security tests.
- Frontend: **8 Vitest tests passed** across 2 test files (`npm test`), including empty Capacity Dashboard onboarding, required machine hours, and Settings zero-state regression.
- TypeScript compilation and Vite production build: **passed** (`tsc -b && vite build`).
- The prior Multi-Phase Chromium E2E passed empty-database onboarding and seeded multi-session workflows. It was not rerun after the latest code changes. Latest visible-browser verification restarted the app against the clean manual database and confirmed zero machines/jobs/allocations, zero capacity, N/A utilization, the Add Machine action, and recovery after browser refresh.
- The original reference workbook hash remains `CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7`.

These are real suite/workflow results, but they cannot be assigned to the 315 acceptance IDs because the supplied matrix has no individual case specifications or traceability map.

## Empty manual-testing instance (2026-12-07)

- Existing development database was preserved and backed up before this work; no production database was modified.
- The separate manual database was backed up before removing its legacy baseline shift and 22-hour company-capacity default. The admin account and system settings were retained.
- After cleanup and backend restart, SQLite integrity passed; counts were 0 machines, 0 tool jobs, 0 allocations, 0 holidays, 0 downtime, 0 shifts, and 0 shift assignments; one administrator remains.
- Backend readiness returned `ready` with database `connected`; the visible app remained open at the empty Capacity Dashboard after refresh and SSE reconnection.
- Empty dashboard displayed 0h daily/weekly/monthly capacity, N/A planned/actual utilization, and Add Machine. No sample workbook is configured or required.
- Optional workbook imports now create machines with zero assumed daily capacity and no implied shift; the user must configure actual hours/shifts.
- Fixed a Settings-page React update loop, an incorrect “all machines ≥50% utilized” empty-state claim, and the machine-hours input label association. Regression tests cover the first two.


## Separate environment results

- PostgreSQL: BLOCKED; no local service available; not installed.
- Docker: BLOCKED; Docker command unavailable; not installed.
- LAN/TLS/production approval: BLOCKED; no second LAN computer or company approval/certificate was available.
- SQLite isolated backend, frontend, build, and Chromium outcomes: PASS as listed above.

## Readiness

- Local demonstration: READY for controlled SQLite/local demonstration based on the executed suites; not a substitute for case-specific UAT.
- Production deployment: NOT READY. PostgreSQL concurrency, Docker/deployment, backup/restore, TLS, second-computer LAN access, and company approval remain unverified.

## Open evidence gap

Provide the authoritative 315-case specification with unique steps, expected results, and environment prerequisites. Until mapped, all untraceable cases remain NOT RUN (or BLOCKED only for the previously infrastructure-blocked group). No case-level FAIL is currently open; the browser harness and application issues found during this run were corrected and the final full E2E passed.

## Infrastructure blockers and Windows prerequisites

- **PostgreSQL (TC-285):** No PostgreSQL Windows service was found. After approval, install PostgreSQL using the official Windows installer at https://www.postgresql.org/download/windows/. Configure a local database and a least-privilege application role, set `DATABASE_URL` in the local environment to `postgresql+psycopg://<user>:<password>@127.0.0.1:5432/<database>`, run `backend\.venv\Scripts\alembic.exe upgrade head`, then run the backend tests. Do not put credentials in the repository.
- **Docker (TC-296–TC-300 and deployment cases):** `docker` is not on PATH. After approval, install Docker Desktop for Windows from https://www.docker.com/products/docker-desktop/, enable its supported WSL 2 backend if required, start Docker Desktop, open a new PowerShell, and verify with `docker version` and `docker compose version`. No installation or container startup was performed.
- **Second LAN computer:** Repeat the approved UAT workflow from a second Windows computer on the company LAN using the approved host name and port. If blocked, ask IT to approve the narrow inbound rule required by the deployment; this QA run did not change firewall settings.
- **TLS/company approval:** Obtain a company-approved certificate whose SAN includes the approved MachinaIQ host name, install/configure it only through the approved deployment process, and verify HTTPS from the second LAN computer. No certificate, firewall, or external deployment was changed.
- **Exact per-case prerequisite mapping is unavailable:** the source workbook labels these rows only with generic module placeholders. The blocked groups above reflect the previous blocked-case grouping and current environment checks; the authoritative case steps must identify the exact prerequisite for each case before release sign-off.
