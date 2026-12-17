# MachinaIQ Known Issues & Limitations

## 1. Handover Blockers Requiring Owner Action Before Production Use
- **PostgreSQL `pg_dump` / `pg_restore` Drill Blocked Locally:** `pg_dump`, `pg_restore`, and `psql` are not installed on this Windows host and Neon credentials are not kept in the repo. Run the backup and isolated Neon-branch restore commands in Section 3 of `FINAL_QA_REPORT.md`.
- **Live Neon Disposable Test Data Pending Backup & Cleanup:** `CNC-01..03`, `CNC-QA` (deactivated), `JOB-001..003`, `JOB-QA-*`, `URG-QA-*`, downtimes (`1..3`), and QA report/audit history remain in `neondb` because cleanup cannot safely proceed without first creating the `pg_dump` backup.
- **Unauthenticated Public Access Risk:** `https://machinemq.onrender.com` has no login or access gate by requirement. Anyone with the URL can read and modify production data; do **not** store confidential company schedules without network/reverse-proxy access protection.

## 2. Architectural & Free-Tier Hosting Characteristics
- **Render Free Container Idle Sleep:** Sleeps after ~15 minutes of inactivity (~30–50s cold start wake; warm responses ~120–215ms).
- **Scale Ceiling on Synchronous XLSX Exports:** Full-matrix XLSX export at `20 machines × 10,000 jobs` (`~6M` cells) exceeds Render Free `0.1 CPU / 512 MB` timeout boundaries; normal workloads up to `50 machines / 1,000 jobs` run `<=540ms` locally (`4.29 MB` traced memory).
- **Manual Execution Reporting Only:** No PLC/CNC hardware integration; operators manually start/pause/resume/complete jobs and report breakdowns.
- **Vitest Recharts Warning:** Benign JSDOM `width(0) and height(0)` warning in Vitest unit test output; live browser charts render cleanly.
