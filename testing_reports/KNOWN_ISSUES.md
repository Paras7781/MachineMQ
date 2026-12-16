# MachinaIQ Known Issues & Limitations

## 1. Infrastructure & Verification Blockers (Environment)
- **PostgreSQL Live Concurrency Test Blocked Locally:** `psql`/`docker` are not installed on the local development host. `SELECT ... FOR UPDATE` and Neon SSL pool behavior must be smoke-tested after Render/Neon deploy.
- **Docker Build Not Executed Locally:** `docker` binary is unavailable on this host; `Dockerfile` build will execute on Render Cloud during deployment.
- **Backup/Restore Script Live Execution Blocked Locally:** `pg_dump`/`pg_restore` unavailable locally; must be exercised against a separate Neon branch before production reliance.

## 2. Architectural & Free-Tier Hosting Limitations
- **Unauthenticated Public Access:** Per project requirements, individual logins, passwords, and RBAC were removed. Anyone with the URL can create, pause, edit, or delete machines/jobs/settings, and audit entries attribute changes uniformly to `"workspace"`.
- **Render Free Container Sleep & Background Reports:** Render Free sleeps after ~15 minutes of inactivity. Debounced background report jobs pause while asleep and resume upon next request/wake (`recover_interrupted_report_jobs()`), or generate on-demand when a download button is clicked.
- **Extreme Scale Synchronous Export Ceiling:** Generating a full-matrix `.xlsx` + 4 `.csv` files for `20 machines × 10,000 jobs` (`~6M` grid cells) synchronously exceeds single-request timeout limits (`>120s`) and Render Free `0.1 CPU / 512 MB` headroom. Normal factory workloads up to `50 machines / 1,000 jobs` complete in `<1s` for dashboard/planning APIs and `~26s` for full report export (`~25.5 MB` traced Python heap).
- **Manual Production Reporting Only:** No PLC/CNC hardware integration; all start, pause, resume, completion, hours, and breakdown data rely on manual operator entry.
- **Frontend Test Log Noise:** Vitest logs a benign Recharts `width(0) and height(0)` warning in JSDOM when testing empty-state dashboard charts; real browser layout renders normally.
