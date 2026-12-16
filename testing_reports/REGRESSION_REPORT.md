# MachinaIQ Regression Report

- Backend Pytest: 23 passed; one upstream Starlette deprecation warning (includes empty-DB onboarding, explicit shift scheduling, optional-import capacity defaults, and dynamic scaling tests).
- Frontend Vitest: 8 passed (2 test files, including empty Capacity Dashboard onboarding, required machine hours, and Settings zero-state regression).
- TypeScript compilation and Vite production build: passed.
- The prior Multi-Phase Chromium E2E passed empty-DB onboarding and multi-session workflows; it was not rerun after the latest code changes. The current visible app was restarted against the isolated manual DB and the empty dashboard was verified after refresh.
- Manual DB after restart: one admin; zero machines, jobs, allocations, holidays, downtime, shifts, and shift assignments; SQLite integrity check passed.
- Original development database and pre-cleanup manual DB were preserved with verified SQLite backups.
- Original reference workbook SHA-256 unchanged (`CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7`).
- Detailed findings and open infrastructure blockers (PostgreSQL, Docker, LAN/TLS/UAT) are listed in `FINAL_QA_REPORT.md`.

Case-level acceptance coverage remains unverified because individual case specifications are absent from the source matrix.
