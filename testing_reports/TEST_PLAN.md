# MachinaIQ Test Plan

## Scope

Run isolated backend, frontend, TypeScript/build, and browser workflow validation without altering production data, installing system software, changing firewall rules, using external cloud databases, or deploying externally.

## Acceptance-case traceability

The workbook contains 315 IDs grouped by module, but every scenario/step/expected-result entry is generic. Do not assign case-level PASS based only on module names. Obtain the authoritative case descriptions and map each to test evidence before acceptance sign-off.

## Executed suite commands

- Backend: `cd backend; .venv\Scripts\python.exe -m pytest -q`
- Frontend: `cd frontend; npm test -- --run`
- TypeScript and production build: `cd frontend; npm run build`
- Browser workflow: `python scripts\e2e_browser_verify.py`

## Infrastructure

Use isolated SQLite for local tests. PostgreSQL, Docker, TLS, company approval, and a second LAN computer are not available in this environment; exact setup prerequisites are listed in `FINAL_QA_REPORT.md`. No external cloud database is used.
