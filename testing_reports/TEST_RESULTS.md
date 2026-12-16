# MachinaIQ Test Results

## Acceptance matrix

Total 315; PASS 0; FAIL 0; BLOCKED 20; NOT RUN 295; NOT APPLICABLE 0.

Overall verified case coverage: 0.00%. Executed applicable case pass rate: N/A (no acceptance cases have traceable case-specific specifications).

The matrix source lacks individual case specifications. The previous static PASS assignments have been removed. See the `Suite Evidence` worksheet for actual executed tests and browser scenarios.

## Executed suite and workflow evidence (2026-12-07 Standalone & Capacity-First Run)

- Backend: **23 passed**, 1 upstream Starlette deprecation warning (`backend/.venv/Scripts/pytest.exe -q`).
- Frontend: **8 Vitest tests passed** (`2` test files).
- TypeScript compilation and Vite production build: **passed**.
- The prior Multi-Phase Chromium E2E passed empty-DB onboarding and two-session workflows. It was not rerun after the latest code changes; the current visible app was restarted and the empty dashboard was verified after browser refresh.
- The original reference workbook hash remains `CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7`.
- Manual DB: admin retained; zero production records and shifts; SQLite integrity passed; visible dashboard showed zero capacity and N/A utilization.

These are real suite/workflow results, but they cannot be assigned to the 315 acceptance IDs because the supplied matrix has no individual case specifications or traceability map.
