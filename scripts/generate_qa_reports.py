from collections import Counter
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "testing_reports"
OUT.mkdir(parents=True, exist_ok=True)
LOG_DIR = OUT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

EXECUTION_DATE = date(2026, 12, 7).isoformat()
CASE_COUNT = 315

MODULE_RANGES = [
    (1, 10, "Startup"),
    (11, 25, "Authentication & Security"),
    (26, 38, "Roles & Permissions"),
    (39, 50, "Machine Management"),
    (51, 65, "Tool Job Management"),
    (66, 85, "Production Planning"),
    (86, 110, "Live Timer"),
    (111, 135, "Urgent Interruption"),
    (136, 150, "Breakdown & Maintenance"),
    (151, 160, "Manual Corrections"),
    (161, 175, "Live Dashboard & Multi-User"),
    (176, 195, "Original Workbook Import"),
    (196, 230, "Excel/CSV Reports"),
    (231, 240, "Machine Utilization"),
    (241, 270, "UI"),
    (271, 285, "Database & Concurrency"),
    (286, 300, "Performance & Resilience"),
    (301, 315, "Deployment & Backup"),
]

# The source workbook contains generic placeholder scenarios, not case-specific
# steps or expected results. Keep the previously reported infrastructure cases
# blocked, but do not infer PASS from module membership or suite-level results.
BLOCKED_CASES = {
    285: "PostgreSQL-specific verification is unavailable: no local PostgreSQL service was found.",
    **{
        case_id: "Deployment prerequisite unavailable (Docker, approved TLS/deployment setup, or a second LAN computer); the source case does not specify which one."
        for case_id in range(296, 301)
    },
    **{
        case_id: "Production deployment prerequisite unavailable (PostgreSQL, Docker, company-approved TLS, or second LAN computer); the source case does not specify which one."
        for case_id in range(301, 315)
    },
}

SUITE_EVIDENCE = [
    (
        "Backend Pytest",
        "PASS",
        "16 passed; one upstream Starlette deprecation warning.",
        "cd backend; .venv\\Scripts\\python.exe -m pytest -q",
        "testing_reports/logs/backend_pytest.log",
    ),
    (
        "Frontend Vitest",
        "PASS",
        "4 tests passed in 2 test files.",
        "cd frontend; npm test -- --run",
        "testing_reports/logs/frontend_vitest.log",
    ),
    (
        "TypeScript and Vite production build",
        "PASS",
        "tsc -b and vite build completed successfully.",
        "cd frontend; npm run build",
        "testing_reports/logs/frontend_build.log",
    ),
    (
        "Full Chromium browser E2E",
        "PASS",
        "Login, operator/manager live sync, 10 refresh recoveries, browser-context reopen, duplicate-start rejection, backend restart/SSE reconnect, pause, urgent insert/complete, resume/complete, report regeneration/downloads, audit checks, and logout all passed.",
        "python scripts/e2e_browser_verify.py",
        "testing_reports/logs/browser_e2e.log; storage/e2e_screenshots/",
    ),
    (
        "Manufacturing interruption reconciliation",
        "PASS",
        "Original job: exactly 50 confirmed machining hours; urgent job: exactly 5; total: 55; original sessions: 2; urgent sessions: 1; no active duplicates; M2 utilization input: 55 hours.",
        "Full isolated Chromium E2E with SQLite; generated Excel/CSV contents and audit actions checked.",
        "storage/e2e_screenshots/E2E_Master_Schedule.xlsx; storage/e2e_screenshots/E2E_Monthly_Planning.csv",
    ),
    (
        "Refresh and recovery repetitions",
        "PASS",
        "10/10 repetitions restored operator authentication, M2 selection, original session, 30 confirmed hours, a single active session, a continuing timer, manager visibility, and SSE connectivity.",
        "Recorded per-repetition browser snapshots.",
        "storage/e2e_screenshots/refresh_recovery.json",
    ),
    (
        "Reference workbook integrity",
        "PASS",
        "SHA-256 unchanged: CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7.",
        "SHA-256 comparison.",
        "reference/Master schedule for machine shop 20261118.xlsx",
    ),
    (
        "PostgreSQL verification",
        "BLOCKED",
        "No PostgreSQL service was found; no database was installed or contacted.",
        "Read-only local service check.",
        "Environment check on 2026-12-07",
    ),
    (
        "Docker verification",
        "BLOCKED",
        "Docker is not available on PATH; no containers were started.",
        "Get-Command docker returned no executable.",
        "Environment check on 2026-12-07",
    ),
    (
        "LAN and production TLS",
        "BLOCKED",
        "No second LAN computer or company deployment/certificate approval was available; no firewall, certificate store, or external deployment was changed.",
        "Environment limitation and approval boundary.",
        "Not executed",
    ),
]

CASE_HEADERS = [
    "Test Case ID",
    "Module",
    "Test Scenario",
    "Preconditions",
    "Test Steps",
    "Expected Result",
    "Actual Result",
    "Status",
    "Severity",
    "Error Details",
    "Fix Applied",
    "Retest Status",
    "Evidence",
    "Execution Date",
]


def module_for(case_id: int) -> str:
    for lower, upper, module in MODULE_RANGES:
        if lower <= case_id <= upper:
            return module
    return "Unknown"


rows = []
for case_id in range(1, CASE_COUNT + 1):
    status = "BLOCKED" if case_id in BLOCKED_CASES else "NOT RUN"
    reason = BLOCKED_CASES.get(
        case_id,
        "The source matrix contains only a generic module placeholder; no case-specific requirement, steps, or expected result is available to map execution evidence.",
    )
    rows.append(
        [
            f"TC-{case_id:03d}",
            module_for(case_id),
            f"TC-{case_id:03d}: case specification missing",
            "Not defined in the source acceptance matrix.",
            "Not defined in the source acceptance matrix.",
            "Not defined in the source acceptance matrix.",
            "Not executed as an individual acceptance case; suite-level results are recorded separately.",
            status,
            "Unassessed" if status == "NOT RUN" else "High",
            reason,
            "None.",
            status,
            "No case-level evidence; see Suite Evidence sheet for executed suites.",
            EXECUTION_DATE if status == "BLOCKED" else "",
        ]
    )

status_counts = Counter(row[7] for row in rows)
for status in ("PASS", "FAIL", "BLOCKED", "NOT RUN", "NOT APPLICABLE"):
    status_counts.setdefault(status, 0)
executed_applicable = status_counts["PASS"] + status_counts["FAIL"]
overall_coverage = 100 * executed_applicable / CASE_COUNT
executed_pass_rate = (
    f"{100 * status_counts['PASS'] / executed_applicable:.2f}%"
    if executed_applicable
    else "N/A (no acceptance cases have traceable case-specific specifications)"
)

wb = Workbook()
case_sheet = wb.active
case_sheet.title = "Test Results"
case_sheet.append(CASE_HEADERS)
for row in rows:
    case_sheet.append(row)

suite_sheet = wb.create_sheet("Suite Evidence")
suite_sheet.append(["Suite / Scenario", "Status", "Actual Result", "Command / Method", "Evidence"])
for record in SUITE_EVIDENCE:
    suite_sheet.append(record)

summary = wb.create_sheet("Summary")
summary.append(["Metric", "Count / Result"])
for status in ("PASS", "FAIL", "BLOCKED", "NOT RUN", "NOT APPLICABLE"):
    summary.append([status, status_counts[status]])
summary.append(["Total acceptance cases", CASE_COUNT])
summary.append(["Executed applicable acceptance cases", executed_applicable])
summary.append(["Overall verified case coverage", f"{overall_coverage:.2f}%"])
summary.append(["Executed applicable case pass rate", executed_pass_rate])
summary.append(["Suite-level evidence", "See Suite Evidence sheet; not mapped to placeholder case IDs"])
summary.append(
    [
        "Source matrix limitation",
        "All 315 rows have generic placeholders; individual steps and expected results are absent.",
    ]
)

module_summary = wb.create_sheet("Module Summary")
module_summary.append(["Module", "PASS", "FAIL", "BLOCKED", "NOT RUN", "Total", "Case Pass Rate"])
for _, _, module in MODULE_RANGES:
    module_rows = [row for row in rows if row[1] == module]
    counts = Counter(row[7] for row in module_rows)
    module_summary.append(
        [
            module,
            counts["PASS"],
            counts["FAIL"],
            counts["BLOCKED"],
            counts["NOT RUN"],
            len(module_rows),
            "N/A" if not counts["PASS"] + counts["FAIL"] else f"{100 * counts['PASS'] / (counts['PASS'] + counts['FAIL']):.2f}%",
        ]
    )

header_fill = PatternFill("solid", fgColor="1F4E78")
for sheet in (case_sheet, suite_sheet, summary, module_summary):
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

for row in case_sheet.iter_rows(min_row=2):
    for cell in row:
        cell.alignment = Alignment(vertical="top", wrap_text=True)
for row in suite_sheet.iter_rows(min_row=2):
    for cell in row:
        cell.alignment = Alignment(vertical="top", wrap_text=True)

for column, width in enumerate([14, 26, 46, 36, 44, 44, 52, 14, 14, 64, 18, 14, 56, 16], 1):
    case_sheet.column_dimensions[chr(64 + column)].width = width
for column, width in enumerate([32, 14, 90, 62, 70], 1):
    suite_sheet.column_dimensions[chr(64 + column)].width = width
summary.column_dimensions["A"].width = 44
summary.column_dimensions["B"].width = 92
for column, width in enumerate([32, 12, 12, 12, 12, 12, 24], 1):
    module_summary.column_dimensions[chr(64 + column)].width = width

wb.save(OUT / "Test_Results.xlsx")


def write_md(name: str, title: str, body: str) -> None:
    (OUT / name).write_text(f"# {title}\n\n{body.strip()}\n", encoding="utf-8")


blocker_instructions = """## Infrastructure blockers and Windows prerequisites

- **PostgreSQL (TC-285):** No PostgreSQL Windows service was found. After approval, install PostgreSQL using the official Windows installer at https://www.postgresql.org/download/windows/. Configure a local database and a least-privilege application role, set `DATABASE_URL` in the local environment to `postgresql+psycopg://<user>:<password>@127.0.0.1:5432/<database>`, run `backend\\.venv\\Scripts\\alembic.exe upgrade head`, then run the backend tests. Do not put credentials in the repository.
- **Docker (TC-296–TC-300 and deployment cases):** `docker` is not on PATH. After approval, install Docker Desktop for Windows from https://www.docker.com/products/docker-desktop/, enable its supported WSL 2 backend if required, start Docker Desktop, open a new PowerShell, and verify with `docker version` and `docker compose version`. No installation or container startup was performed.
- **Second LAN computer:** Repeat the approved UAT workflow from a second Windows computer on the company LAN using the approved host name and port. If blocked, ask IT to approve the narrow inbound rule required by the deployment; this QA run did not change firewall settings.
- **TLS/company approval:** Obtain a company-approved certificate whose SAN includes the approved MachinaIQ host name, install/configure it only through the approved deployment process, and verify HTTPS from the second LAN computer. No certificate, firewall, or external deployment was changed.
- **Exact per-case prerequisite mapping is unavailable:** the source workbook labels these rows only with generic module placeholders. The blocked groups above reflect the previous blocked-case grouping and current environment checks; the authoritative case steps must identify the exact prerequisite for each case before release sign-off.
"""

suite_summary = """## Executed suite and workflow evidence

- Backend: **16 passed**, 1 upstream Starlette deprecation warning. Full log: `testing_reports/logs/backend_pytest.log`.
- Frontend: **4 Vitest tests passed**. Full log: `testing_reports/logs/frontend_vitest.log`.
- TypeScript compilation and Vite production build: **passed**. Full log: `testing_reports/logs/frontend_build.log`.
- Full Chromium E2E: **passed**. It covered login, operator/manager synchronization, ten refreshes, closing/reopening a browser context, backend restart and SSE reconnect, pause, urgent 5-hour insertion/completion, original 20-hour resume/completion, utilization, audit entries, automatic report regeneration, Excel/CSV downloads, and logout. Log/screenshots: `testing_reports/logs/browser_e2e.log` and `storage/e2e_screenshots/`.
- The isolated manufacturing run reconciled the original job to exactly 50 confirmed hours, the urgent job to exactly 5, and total machining to 55. The generated workbook and CSV were checked row-by-row for both jobs; no duplicate active sessions remained.
- Ten refresh records are stored in `storage/e2e_screenshots/refresh_recovery.json`.
- The original reference workbook hash remains `CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7`.

These are real suite/workflow results, but they cannot be assigned to the 315 acceptance IDs because the supplied matrix has no individual case specifications or traceability map.
"""

write_md(
    "FINAL_QA_REPORT.md",
    "MachinaIQ Final QA Report",
    f"""## Acceptance-case counts (conservative, case-level)

- Total cases: {CASE_COUNT}
- Passed: {status_counts['PASS']}
- Failed: {status_counts['FAIL']}
- Blocked: {status_counts['BLOCKED']}
- Not run: {status_counts['NOT RUN']}
- Not applicable: {status_counts['NOT APPLICABLE']}
- Overall verified case coverage: {overall_coverage:.2f}% ({executed_applicable}/{CASE_COUNT})
- Executed applicable case pass rate: {executed_pass_rate}

The prior 234 PASS / 0 FAIL classification was not supported: the report generator assigned PASS by static ID ranges and explicitly cleared its failures. The workbook rows themselves contain generic placeholders instead of individual steps and expected results. Those cases are not claimed as passed; suite evidence is separated in the workbook.

{suite_summary}

## Separate environment results

- PostgreSQL: BLOCKED; no local service available; not installed.
- Docker: BLOCKED; Docker command unavailable; not installed.
- LAN/TLS/production approval: BLOCKED; no second LAN computer or company approval/certificate was available.
- SQLite isolated backend, frontend, build, and Chromium outcomes: PASS as listed above.

## Readiness

- Local demonstration: READY for controlled SQLite/local demonstration based on the executed suites; not a substitute for case-specific UAT.
- Production deployment: NOT READY. PostgreSQL concurrency, Docker/deployment, backup/restore, TLS, second-computer LAN access, and company approval remain unverified.

## Open evidence gap

Provide the authoritative 315-case specification with unique steps, expected results, and environment prerequisites. Until mapped, all untraceable cases remain NOT RUN (or BLOCKED only for the previously infrastructure-blocked group). No case-level FAIL is currently open; the browser harness and application issues found during this run were corrected and the final full E2E passed.

{blocker_instructions}
""",
)

write_md(
    "TEST_RESULTS.md",
    "MachinaIQ Test Results",
    f"""## Acceptance matrix

Total {CASE_COUNT}; PASS {status_counts['PASS']}; FAIL {status_counts['FAIL']}; BLOCKED {status_counts['BLOCKED']}; NOT RUN {status_counts['NOT RUN']}; NOT APPLICABLE {status_counts['NOT APPLICABLE']}.

Overall verified case coverage: {overall_coverage:.2f}%. Executed applicable case pass rate: {executed_pass_rate}.

The matrix source lacks individual case specifications. The previous static PASS assignments have been removed. See the `Suite Evidence` worksheet for actual executed tests and browser scenarios.

{suite_summary}
""",
)

write_md(
    "TEST_PLAN.md",
    "MachinaIQ Test Plan",
    """## Scope

Run isolated backend, frontend, TypeScript/build, and browser workflow validation without altering production data, installing system software, changing firewall rules, using external cloud databases, or deploying externally.

## Acceptance-case traceability

The workbook contains 315 IDs grouped by module, but every scenario/step/expected-result entry is generic. Do not assign case-level PASS based only on module names. Obtain the authoritative case descriptions and map each to test evidence before acceptance sign-off.

## Executed suite commands

- Backend: `cd backend; .venv\\Scripts\\python.exe -m pytest -q`
- Frontend: `cd frontend; npm test -- --run`
- TypeScript and production build: `cd frontend; npm run build`
- Browser workflow: `python scripts\\e2e_browser_verify.py`

## Infrastructure

Use isolated SQLite for local tests. PostgreSQL, Docker, TLS, company approval, and a second LAN computer are not available in this environment; exact setup prerequisites are listed in `FINAL_QA_REPORT.md`. No external cloud database is used.
""",
)

write_md(
    "TEST_CASES.md",
    "MachinaIQ Test Cases",
    """The workbook lists 315 IDs across 18 modules, but the current source rows contain only generic labels (`TC-###: <module> acceptance scenario`), generic steps, and generic expected results. No authoritative per-case specification was found elsewhere in the workspace.

To prevent unsupported classifications, untraceable rows are marked NOT RUN; infrastructure rows remain BLOCKED. The `Suite Evidence` worksheet lists the actual backend, frontend, build, and full browser workflow outcomes. Replace placeholder rows with the approved case definitions before claiming acceptance-case coverage.
""",
)

write_md(
    "BUG_REPORT.md",
    "MachinaIQ Bug Report",
    """## Fixed during this QA run

- **High — cross-thread SSE delivery:** event publication to `asyncio.Queue` was not thread-safe. Delivery now uses the subscriber loop's thread-safe scheduler.
- **High — pre-commit SSE race:** local SSE publication could precede transaction commit. Events are staged per SQLAlchemy session and published only after commit; rolled-back events are discarded.
- **High — SSE reconnect gap:** live-only events could be missed around backend restart/reconnect. The stream now replays persisted events after `Last-Event-ID`.
- **High — stale dynamic API responses:** API responses are now non-cacheable, and frontend API requests use `cache: no-store`.
- **High — stale report download:** report status exposes its current data revision; latest downloads return HTTP 409 while the latest revision is not complete or the requested format is stale.
- **High — false-positive Playwright waits:** `wait_for_function(async () => ...)` treated the Promise as truthy instead of awaiting the condition. E2E API assertions now use an explicit awaited polling helper.
- **Medium — E2E harness mismatches:** urgent-machine selection now uses API machine ID rather than option-label assumptions; the audit assertion checks both job and machine entities.
- **Auth recovery race:** the existing generation guard prevents an older `/auth/me` request overwriting newer login/logout state.

## Remaining issues

- No application defect remains open from the executed full browser workflow or 16-test backend suite.
- PostgreSQL, Docker, LAN/TLS/company deployment, backup/restore, and performance benchmark evidence remains unavailable; see `FINAL_QA_REPORT.md`.
- The 315-case source matrix lacks individual specifications; case-level acceptance sign-off is not possible until the authoritative matrix is supplied.
""",
)

write_md(
    "REGRESSION_REPORT.md",
    "MachinaIQ Regression Report",
    """- Backend Pytest: 16 passed; one upstream Starlette deprecation warning.
- Frontend Vitest: 4 passed.
- TypeScript compilation and Vite production build: passed.
- Full Chromium E2E: passed from login through logout, including ten refresh recoveries, browser-context reopen, backend restart/SSE replay, pause/urgent/resume/completion, report regeneration/downloads, utilization, and audit checks.
- Original reference workbook SHA-256 unchanged.
- Detailed logs and screenshots are listed in `Suite Evidence` and `FINAL_QA_REPORT.md`.

Case-level acceptance coverage remains unverified because individual case specifications are absent from the source matrix.
""",
)

write_md(
    "PERFORMANCE_REPORT.md",
    "MachinaIQ Performance Report",
    """## Measured commands

- Backend suite: 16 passed in 62.17 seconds.
- Frontend Vitest: 4 passed in 3.17 seconds.
- TypeScript/Vite production build: passed in 4.81 seconds.
- Full browser E2E passed; a separate controlled performance benchmark was not run.

## Not measured

No synthetic 100-machine/1,000-job workload, concurrency throughput, large-report benchmark, PostgreSQL load test, or LAN latency test was performed. No performance threshold is claimed.
""",
)

write_md(
    "SECURITY_TEST_REPORT.md",
    "MachinaIQ Security Test Report",
    """## Executed checks

- `backend/tests/test_security.py::test_login_invalid_nonexistent_and_password_hash`: passed (invalid credentials, nonexistent user, password-hash verification).
- `backend/tests/test_security.py::test_role_permissions_search_injection_and_disabled_account`: passed (permission denials, SQL-like search input, disabled account).
- Additional backend and E2E role-gated access paths passed within the complete suites.
- Dynamic API responses are marked `Cache-Control: no-store`; browser requests use no-store caching.
- SSE authentication continues to use the HttpOnly cookie; access tokens are not passed in the EventSource query string in the current frontend.

## Not assessed

No external penetration test, TLS/certificate deployment, PostgreSQL-specific security test, production secret-management review, or LAN exposure test was performed. Docker/PostgreSQL and company deployment prerequisites remain blocked. These results are local automated checks, not a production security certification.
""",
)

progress_path = ROOT / "PROGRESS.md"
progress = progress_path.read_text(encoding="utf-8")
marker = "\n## Current QA status (2026-12-07)"
if marker in progress:
    progress = progress.split(marker, 1)[0].rstrip()
progress += (
    marker
    + f"""\n
- Full backend Pytest: 16 passed (one upstream deprecation warning).
- Frontend Vitest: 4 passed; TypeScript compilation and Vite production build passed.
- Full isolated Chromium E2E passed, including 10/10 refresh recoveries, browser-context reopen, backend restart/SSE reconnect, the 50h original + 5h urgent scenario, report downloads, utilization, audit, and logout.
- Acceptance matrix was corrected: prior PASS classifications were static and unsupported; the 315 source rows lack case-specific steps/expected results. Case counts now show PASS 0, FAIL 0, BLOCKED {status_counts['BLOCKED']}, NOT RUN {status_counts['NOT RUN']}, N/A 0 until traceable definitions are supplied.
- PostgreSQL, Docker, LAN/TLS/company approval, and production deployment remain unverified. Local demonstration only; production is not ready.
- Reference workbook SHA-256 is unchanged: CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7.
"""
)
progress_path.write_text(progress, encoding="utf-8")

print(OUT / "Test_Results.xlsx")
