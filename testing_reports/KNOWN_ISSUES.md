# MachinaIQ Known Issues & Limitations

## 1. Handover Blockers & Operational Caveats
- **PostgreSQL `pg_dump` / `pg_restore` Drill Blocked Locally:** `pg_dump`, `pg_restore`, and `psql` are not installed on this Windows host and Neon credentials are not kept in the repo. Run the backup and isolated Neon-branch restore commands in Section 3 of `FINAL_QA_REPORT.md`.
- **Live Neon Records Intentionally Preserved:** Existing Neon production/test records (`okuma 1`, `okuma2`, `snk`, `d321`, `d322`, `777`) were left untouched during audit verification; run transactional cleanup only after completing a `pg_dump` backup if resetting for handover.
- **Unauthenticated Public Access Risk:** `https://machinemq.onrender.com` currently runs `main` (`e291463`) with no login or access gate. Branch `feat/client-requirements-upgrade` (`961ad22`) adds an **optional shared workspace passcode** in Settings (disabled by default, zero per-user roles) plus revocable hashed sync tokens; enable it or place a reverse-proxy access gate before storing confidential production schedules.
- **Branch Not Yet Deployed:** Client Requirements Upgrade (`feat/client-requirements-upgrade`, commits `a2fc60f`, `59c2e59`, `dc2591e`, `961ad22`) has **not** been merged to `main` or deployed to Render/Neon yet pending explicit owner approval.
- **Reference Workbook Replaced:** `reference/Master schedule for machine shop 20261118.xlsx` is no longer present in the working directory (`reference/Master_Schedule_2026_12.xlsx` is present as the new client format reference). Monthly multi-row import tests fall back cleanly to an in-memory synthetic workbook when the older reference file is absent.
- **Recently Fixed Defects:** Stale cross-machine queue entries (`777` in `okuma2`), `PAUSED` jobs ordered ahead of `URGENT` jobs, missing `Start Urgent Job` CTA, premature resume during pending/running urgent jobs, historical single-day progress bunching, raw UTC/non-IST timestamps (`e291463`), Sunday capacity test assumption (`961ad22`), and `SettingsPage` empty-array guard (`961ad22`).

## 2. Architectural & Free-Tier Hosting Characteristics
- **Render Free Container Idle Sleep:** Sleeps after ~15 minutes of inactivity (~30–50s cold start wake; warm responses ~120–215ms).
- **Scale Ceiling on Synchronous XLSX Exports:** Full-matrix XLSX export at `20 machines × 10,000 jobs` (`~6M` cells) exceeds Render Free `0.1 CPU / 512 MB` timeout boundaries; normal workloads up to `50 machines / 1,000 jobs` run `<=645ms` locally (`4.58 MB` traced memory).
- **Manual Execution Reporting Only:** No PLC/CNC hardware integration; operators manually start/pause/resume/complete jobs and report breakdowns; overrun execution intentionally continues until explicit completion or estimate revision.
- **Vitest Recharts Warning:** Benign JSDOM `width(0) and height(0)` warning in Vitest unit test output; live browser charts render cleanly.
