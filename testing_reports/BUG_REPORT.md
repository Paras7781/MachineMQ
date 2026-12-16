# MachinaIQ Bug Report

## Fixed during this QA run

- **High — cross-thread SSE delivery:** event publication to `asyncio.Queue` was not thread-safe. Delivery now uses the subscriber loop's thread-safe scheduler.
- **High — pre-commit SSE race:** local SSE publication could precede transaction commit. Events are staged per SQLAlchemy session and published only after commit; rolled-back events are discarded.
- **High — SSE reconnect gap:** live-only events could be missed around backend restart/reconnect. The stream now replays persisted events after `Last-Event-ID`.
- **High — stale dynamic API responses:** API responses are now non-cacheable, and frontend API requests use `cache: no-store`.
- **High — stale report download:** report status exposes its current data revision; latest downloads return HTTP 409 while the latest revision is not complete or the requested format is stale.
- **High — false-positive Playwright waits:** `wait_for_function(async () => ...)` treated the Promise as truthy instead of awaiting the condition. E2E API assertions now use an explicit awaited polling helper.
- **Medium — E2E harness mismatches:** urgent-machine selection now uses API machine ID rather than option-label assumptions; the audit assertion checks both job and machine entities.
- **Auth recovery race:** the existing generation guard prevents an older `/auth/me` request overwriting newer login/logout state.
- **High — implicit imported machine capacity:** importing a workbook that introduced machines silently assigned 22 hours/day and an assumed shift. Newly imported machines now start at zero capacity without a shift, and require explicit configuration.
- **Medium — Settings render loop:** the initial empty settings query used a new fallback array each render, retriggering its state-sync effect. A stable empty value prevents the React update loop.
- **Medium — misleading empty dashboard status:** an empty machine list was reported as “All machines are ≥50% utilized.” The dashboard now explicitly says no machines are configured; the legacy overview uses a neutral no-overload message.
- **Accessibility — machine hours field:** associated the visible label with the required daily-hours input.

## Remaining issues

- No new functional error was observed in the final visible dashboard verification. Frontend unit tests still emit Recharts zero-size-container warnings while rendering empty charts.
- The latest full Playwright E2E was not rerun after these changes.
- PostgreSQL, Docker, LAN/TLS/company deployment, backup/restore, and performance benchmark evidence remains unavailable; see `FINAL_QA_REPORT.md`.
- The 315-case source matrix lacks individual specifications; case-level acceptance sign-off is not possible until the authoritative matrix is supplied.
