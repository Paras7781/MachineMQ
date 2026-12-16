# MachinaIQ Final QA Report

**Date:** 2026-12-16
**Verdict:** **NOT READY FOR PRODUCTION** *(Ready for Render Free + Neon Staging Verification after external infrastructure checks complete)*

## 1. Executed Test Suites Summary

| Suite / Verification | Status | Actual Result | Command |
|---|---|---|---|
| **Backend Pytest** | **PASS** | `30 passed, 1 warning` in `141.60s` (`0` failed, `0` skipped) | `cd backend; .\.venv\Scripts\pytest.exe -v` |
| **Frontend Production Build** | **PASS** | `tsc -b && vite build` exited `0` (`7.29s`) | `cd frontend; npm run build` |
| **Frontend Vitest** | **PASS** | `7 passed` in `1` file (`6.26s`) | `cd frontend; npm test` |
| **Frontend Production Audit** | **PASS** | `found 0 vulnerabilities` (`npm audit --omit=dev`) | `cd frontend; npm audit --omit=dev` |
| **Headless Playwright E2E** | **PASS** | Passed in `54s`: empty DB onboarding + two-browser SSE sync + refresh recovery + `409` duplicate start + backend restart SSE recovery + pause/resume/complete + unauthenticated 17-page access | `.\backend\.venv\Scripts\python.exe -u .\scripts\e2e_browser_verify.py` |
| **Visible Chromium Walkthrough** | **PASS** | `14/14` steps passed in `2m 51s` (`0` JS errors, `0` HTTP 5xx): verified empty DB, 5 machines (`98h/d`, `2450h/mo`), 5 tools (`330h = 13.47%`), Capacity Checker, overload blocking, live timer + refresh, `50h + 5h = 55h` urgent workflow, 4h breakdown + overlap union (`16h`), Utilization filters, XLSX/CSV download + auto-regen, two side-by-side browsers SSE sync, all 17 routes, mobile viewport, and backend restart | `.\backend\.venv\Scripts\python.exe -u .\scripts\live_demo_walkthrough.py --slow-mo 400` |
| **PostgreSQL / Neon Concurrency** | **BLOCKED** | No local PostgreSQL engine or `psql` installed; live Neon connection string not provided in local repo | Environment check |
| **Docker Multi-Stage Build** | **BLOCKED** | `docker` CLI not installed on this Windows host | `Get-Command docker` |
| **Backup & Restore Drill** | **BLOCKED** | `pg_dump` / `pg_restore` not installed locally | `Get-Command pg_dump,pg_restore` |
| **Live Render Cloud Staging** | **BLOCKED** | Requires public Render deploy + Neon `DATABASE_URL` | Deployment boundary |

## 2. Legacy 315-Case Matrix Status
- **PASS (case-level):** `0` *(35 directly traced automated checks passed cleanly in `Executed Automated Matrix` sheet; conservative legacy placeholder rows are not auto-marked PASS)*
- **FAIL:** `0`
- **NOT APPLICABLE:** `28` (`TC-011`–`TC-038`: removed individual user authentication, passwords, and RBAC roles)
- **BLOCKED:** `20` (`TC-285`, `TC-296`–`TC-314`: external PostgreSQL/Docker/Cloud/Backup prerequisites)
- **NOT RUN (legacy untraceable placeholders):** `267`

## 3. Mandatory Capacity & Urgent Scenario Verification (Observed Results)
- **Test A (`X=22h, Y=20h, Z=18h`, 25 days):** Daily capacity `60h`, monthly `1,500h` (`X=550h`, `Y=500h`, `Z=450h`) — **PASS**
- **Test B (`100+150+200 = 450h`):** Allocated `450h`, Available `1,050h`, Planned Utilization `30%`, Available `[450, 350, 250]` — **PASS**
- **Test C (`+80h` on X):** `X` allocated `180h` / available `370h`, Total `530h` allocated / `970h` available / `35.33%` — **PASS**
- **Test D (`550h` cap vs `600h` proposed):** Shortage `50h`, Utilization `109.09%`, deadline missed, direct overload rejected (`409`) unless explicitly authorized — **PASS**
- **Test E (`22h - 4h` breakdown):** Revised daily capacity `18h` — **PASS**
- **Test F (Empty DB & edge cases):** `0` machines/jobs/capacity, Utilization `N/A` (`null`), Dec 31 -> Jan 1 year boundary, decimal hours (`5.25h`), Feb 29 leap year (`550h`), cancelled jobs excluded — **PASS**
- **Mandatory 3-Machine Urgent Scenario (`X, Y, Z`):** Job A (`50h -> 30h` done) paused safely -> Urgent U (`5h`) started/completed -> Job A resumed (`20h` remaining) and completed -> `50 + 5 = 55h` confirmed while `Y` and `Z` stay unaffected — **PASS**

## 4. Measured Local Free-Tier Workload Benchmarks (After `build_capacity_context` Optimization)
- `5 machines / 100 jobs`: Dashboard `0.540s`, Planning `0.213s`, Jobs `0.170s`, Report gen (all 5 XLSX/CSV files) `6.897s`, Peak traced Python memory `9.74 MB`.
- `20 machines / 100 jobs`: Dashboard `0.409s`, Planning `0.978s`, Jobs `0.270s`, Report gen `23.270s`, Peak traced memory `28.30 MB`.
- `50 machines / 1,000 jobs`: Dashboard `0.769s`, Planning `0.747s`, Jobs `0.080s`, Report gen `26.119s`, Peak traced memory `25.52 MB`.
- `20 machines / 10,000 jobs`: Dashboard `~3.8s`, Planning `~2.9s`, Jobs `0.099s`, whereas **synchronous full-matrix Excel/CSV generation exceeds 120s** (`~6M` grid cells) and exceeds Render Free's `0.1 CPU / 512 MB` timeout boundary.

## 5. Security & Reference Workbook Checks
- **Git Secret Scan:** Scanned all commits and tracked files; `.env.example` is the only env template; zero passwords, private keys, or Neon/Render credentials exist in Git history.
- **Reference Workbook Integrity:** `reference/Master schedule for machine shop 20261118.xlsx` SHA-256 remains `CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7`.
- **Risk Caveat:** Public unauthenticated access means anyone with the Render URL can mutate shop data until access controls are added.
