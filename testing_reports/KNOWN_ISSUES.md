# MachinaIQ Known Issues & Limitations

## 1. Open Prerequisites Before Confidential Production Cutover
- **Backup & Restore Drill Not Executed Locally (`BLOCKED`):** `pg_dump` / `pg_restore` binaries are unavailable on this Windows host; run a full backup & restore test on a non-production Neon branch before relying on automated backups.
- **Unauthenticated Public Access Boundary:** Per requirements, individual user accounts, logins, and RBAC were intentionally removed. Anyone who reaches `https://machinemq.onrender.com` can read and modify production schedules until company-approved network or access protection is enabled.
- **Leftover Disposable Test Records on Live Neon:** `CNC-QA` (`id=4`, deactivated), QA test jobs (`id=4..7`), and QA downtime rows (`id=1..3`) plus test fleet `CNC-01..03` / `JOB-001..003` remain untouched on Neon per instructions. Clean using Section I of `FINAL_QA_REPORT.md`.

## 2. Render Free Hosting & Scale Characteristics
- **Render Free Container Idle Sleep:** Render Free sleeps after ~15 minutes of inactivity (first cold request takes ~30–50s to wake; warm responses measure ~120–215ms).
- **Extreme Synchronous Export Limit:** Exporting full matrices at `20 machines × 10,000 jobs` synchronously (`~6M` grid cells) exceeds Render Free `0.1 CPU / 512 MB` timeout boundaries. Standard factory workloads up to `50 machines / 1,000 jobs` complete dashboard/planning APIs in `<=540ms`.
- **Manual Production Updates Only:** No PLC/CNC hardware telemetry; live timers rely on server-recorded execution sessions and manual Start/Progress/Pause/Resume/Complete actions.
- **Vitest Recharts Container Warning:** Benign Recharts `width(0) and height(0)` warning appears in JSDOM during empty-dashboard unit tests only; live Chromium renders charts normally.
