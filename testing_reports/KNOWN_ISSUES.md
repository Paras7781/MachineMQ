# MachinaIQ Known Issues & Limitations

## 1. Handover Blockers & Operational Caveats
- **PostgreSQL `pg_dump` / `pg_restore` Drill Blocked Locally:** `pg_dump`, `pg_restore`, and `psql` are not installed on this Windows host and Neon credentials are not kept in the repo. Run the backup and isolated Neon-branch restore commands in Section 3 of `FINAL_QA_REPORT.md`.
- **Live Neon Records Intentionally Preserved:** Existing Neon production/test records (`okuma 1`, `okuma2`, `snk`, `d321`, `d322`, `777`) were left untouched during audit verification; run transactional cleanup only after completing a `pg_dump` backup if resetting for handover.
- **Unauthenticated Public Access Risk:** `https://machinemq.onrender.com` has no login or access gate by requirement. Anyone with the URL can read and modify production data; do **not** store confidential company schedules without network/reverse-proxy access protection.
- **Recently Fixed Defects (`e291463`):** Stale cross-machine queue entries (`777` in `okuma2`), `PAUSED` jobs ordered ahead of `URGENT` jobs, missing `Start Urgent Job` CTA, premature resume during pending/running urgent jobs, historical single-day progress bunching, and raw UTC/non-IST timestamps have all been resolved and verified live.

## 2. Architectural & Free-Tier Hosting Characteristics
- **Render Free Container Idle Sleep:** Sleeps after ~15 minutes of inactivity (~30–50s cold start wake; warm responses ~120–215ms).
- **Scale Ceiling on Synchronous XLSX Exports:** Full-matrix XLSX export at `20 machines × 10,000 jobs` (`~6M` cells) exceeds Render Free `0.1 CPU / 512 MB` timeout boundaries; normal workloads up to `50 machines / 1,000 jobs` run `<=645ms` locally (`4.58 MB` traced memory).
- **Manual Execution Reporting Only:** No PLC/CNC hardware integration; operators manually start/pause/resume/complete jobs and report breakdowns; overrun execution intentionally continues until explicit completion or estimate revision.
- **Vitest Recharts Warning:** Benign JSDOM `width(0) and height(0)` warning in Vitest unit test output; live browser charts render cleanly.
