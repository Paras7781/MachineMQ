from collections import Counter
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "testing_reports"
OUT.mkdir(parents=True, exist_ok=True)

EXECUTION_DATE = date(2026, 12, 16).isoformat()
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

# TC-011..TC-038 cover removed individual authentication, user accounts, and RBAC roles.
NOT_APPLICABLE_CASES = {
    case_id: (
        "Individual authentication, user accounts, login/logout, and role-based permissions were intentionally removed "
        "so every employee accesses the same unauthenticated workspace directly. Input validation, SQL injection checks, "
        "upload validation, and rate limiting are verified in backend/tests/test_security.py."
    )
    for case_id in range(11, 39)
}

# Infrastructure cases requiring external PostgreSQL/Neon, Docker, live Render deploy, or backup restore tools.
BLOCKED_CASES = {
    285: "PostgreSQL-specific concurrency/connection verification blocked locally: no local PostgreSQL or Docker engine installed; Neon credentials intentionally not supplied here.",
    **{
        case_id: "Containerized / live cloud performance verification blocked: docker and psql are not installed on this host, and public Render deploy awaits final owner confirmation."
        for case_id in range(296, 301)
    },
    **{
        case_id: "Live Neon PostgreSQL backup/restore drill and live Render staging smoke test blocked on this host (no local docker/pg_dump/Neon URL provided)."
        for case_id in range(301, 315)
    },
}

EXECUTED_AUTOMATED_MATRIX = [
    ("PYTEST-01", "Overlapping maintenance & breakdown union merge (no double-count)", "Union overlap deducted once", "PASSED: test_overlapping_maintenance_and_breakdown_not_double_counted", "backend/tests/test_capacity_first.py", "PASS"),
    ("PYTEST-02", "Zero, full, overload, underutilized & cross-month capacity", "Exact net & utilization calculations", "PASSED: test_capacity_dashboard_zero_full_overload_underutilized_and_cross_month", "backend/tests/test_capacity_first.py", "PASS"),
    ("PYTEST-03", "New job Capacity Checker & alternative machine recommendation", "Suggests compatible machines & earliest slot", "PASSED: test_new_job_capacity_checker_and_urgent_alternative_suggestion", "backend/tests/test_capacity_first.py", "PASS"),
    ("PYTEST-04", "Dashboard, utilization, Gantt & audit logs", "Consistent values & cancellation guard", "PASSED: test_dashboard_utilization_gantt_audit_and_notifications", "backend/tests/test_dashboard_and_resilience.py", "PASS"),
    ("PYTEST-05", "Shared workspace access to overview & jobs", "HTTP 200 across endpoints", "PASSED: test_operator_can_access_dashboard_and_operator_workspace", "backend/tests/test_dashboard_and_resilience.py", "PASS"),
    ("PYTEST-06", "Failed report preserves last valid output", "Previous report bytes remain intact", "PASSED: test_report_failure_preserves_previous_valid_report", "backend/tests/test_dashboard_and_resilience.py", "PASS"),
    ("PYTEST-07", "Mandatory Capacity Tests A-F (X=22h, Y=20h, Z=18h, overload, breakdown, empty DB)", "60h/d, 1500h/mo, 30%, 35.33%, 50h shortage, 18h net, N/A empty", "PASSED: test_mandatory_capacity_tests_a_to_f", "backend/tests/test_final_acceptance_matrix.py", "PASS"),
    ("PYTEST-08", "Mandatory 3-machine urgent scenario (X: 50h->30h + 5h urgent -> 55h; Y/Z intact)", "50+5=55h confirmed, no lost progress", "PASSED: test_mandatory_3_machine_urgent_scenario_xyz", "backend/tests/test_final_acceptance_matrix.py", "PASS"),
    ("PYTEST-09", "Schema constraints, content_bytes column & rollback integrity", "Unique violation rolls back cleanly", "PASSED: test_db_schema_constraints_indexes_and_rollback", "backend/tests/test_free_tier_and_db_audit.py", "PASS"),
    ("PYTEST-10", "Ephemeral disk report recovery from DB & worker restart recovery", "Downloads succeed after file deletion; stale RUNNING job finishes", "PASSED: test_ephemeral_disk_report_recovery_and_interrupted_worker_resume", "backend/tests/test_free_tier_and_db_audit.py", "PASS"),
    ("PYTEST-11", "Year boundary (Dec 31 -> Jan 1), decimal hours, multi-pause & cancel", "5.25h decimal progress preserved; cancelled workload excluded", "PASSED: test_year_boundary_decimal_hours_cancelled_job_and_spa_routing", "backend/tests/test_free_tier_and_db_audit.py", "PASS"),
    ("PYTEST-12", "Scale timing up to 50 machines & 1,000 jobs", "Dashboard 0.769s, Planning 0.747s, Jobs 0.080s (<1s)", "PASSED: test_free_tier_scale_timing_up_to_50_machines_and_1000_jobs", "backend/tests/test_free_tier_and_db_audit.py", "PASS"),
    ("PYTEST-13", "SSE cross-thread broker wake-up", "Subscriber event loop receives message", "PASSED: test_publish_from_worker_thread_wakes_subscriber_event_loop", "backend/tests/test_realtime_broker.py", "PASS"),
    ("PYTEST-14", "Post-commit SSE delivery", "Events published only after DB commit", "PASSED: test_job_event_reaches_subscriber_after_database_commit", "backend/tests/test_realtime_broker.py", "PASS"),
    ("PYTEST-15", "Excel/CSV generation & spreadsheet formula injection neutralization", "Leading =,+,-,@ escaped safely", "PASSED: test_excel_and_csv_generation_and_formula_injection_protection", "backend/tests/test_reporting_and_import.py", "PASS"),
    ("PYTEST-16", "Stale revision download protection", "Returns HTTP 409 while newer revision runs", "PASSED: test_stale_report_is_not_downloadable_while_new_revision_is_running", "backend/tests/test_reporting_and_import.py", "PASS"),
    ("PYTEST-17", "Optional Excel import dry-run & formula error rejection", "Formula errors rejected; partial progress not marked RUNNING", "PASSED: test_excel_import_dry_run_formula_errors_and_safe_status", "backend/tests/test_reporting_and_import.py", "PASS"),
    ("PYTEST-18", "Reference workbook import & automatic report regeneration", "SHA-256 unchanged; exports match values", "PASSED: test_import_actual_company_workbook_and_automatic_report_regeneration", "backend/tests/test_reporting_and_import.py", "PASS"),
    ("PYTEST-19", "Mandatory pause -> urgent -> resume scenario", "Preserves completed & remaining hours", "PASSED: test_mandatory_acceptance_scenario_pause_urgent_resume", "backend/tests/test_scheduling_and_acceptance.py", "PASS"),
    ("PYTEST-20", "Single active session constraint per machine", "Duplicate start rejected with HTTP 409", "PASSED: test_prevent_two_running_jobs_and_db_constraint", "backend/tests/test_scheduling_and_acceptance.py", "PASS"),
    ("PYTEST-21", "Nested urgent interruptions & breakdown resolution", "State machine transitions enforced", "PASSED: test_nested_urgent_interruption_and_breakdown", "backend/tests/test_scheduling_and_acceptance.py", "PASS"),
    ("PYTEST-22", "Overrun preservation & audited manual hour correction", "Mandatory reason enforced; overrun retained", "PASSED: test_overrun_preservation_and_authorized_correction", "backend/tests/test_scheduling_and_acceptance.py", "PASS"),
    ("PYTEST-23", "Compatibility, overload blocking, holidays & Feb 29 leap year", "Non-compatible machine rejected; leap year 550h verified", "PASSED: test_compatibility_overload_holidays_leap_year_and_rbac", "backend/tests/test_scheduling_and_acceptance.py", "PASS"),
    ("PYTEST-24", "Removed /auth/login & /users return 404; workspace routes open", "404 on auth/users; 200 on workspace APIs", "PASSED: test_obsolete_auth_routes_removed_and_direct_workspace_open", "backend/tests/test_security.py", "PASS"),
    ("PYTEST-25", "Input validation (<0h / >24h), SQLi search, upload checks & prod Settings", "422 invalid hours; SQLi safe; .xlsx validation; prod rejects sqlite", "PASSED: test_input_validation_sql_injection_upload_and_production_settings", "backend/tests/test_security.py", "PASS"),
    ("PYTEST-26", "Standalone empty DB operation without Excel file", "0 machines, 0 capacity, N/A utilization", "PASSED: test_completely_empty_database_and_no_excel_workbook", "backend/tests/test_standalone_dynamic.py", "PASS"),
    ("PYTEST-27", "Shift creation & machine assignment capacity calculation", "Dynamic shift capacity applied per weekday", "PASSED: test_shift_creation_and_machine_assignment_drive_capacity", "backend/tests/test_standalone_dynamic.py", "PASS"),
    ("PYTEST-28", "Imported machines start at explicit/zero capacity without assumptions", "No hardcoded 22h defaults", "PASSED: test_optional_excel_import_does_not_assume_machine_capacity", "backend/tests/test_standalone_dynamic.py", "PASS"),
    ("PYTEST-29", "Dynamic scaling across 1, 5, 20 machines, varied hours & urgent flows", "Exports adapt dynamically (up to 620+ cols)", "PASSED: test_dynamic_scaling_1_5_20_machines_different_hours_months_and_urgent", "backend/tests/test_standalone_dynamic.py", "PASS"),
    ("PYTEST-30", "Unified unauthenticated workspace parity across clients", "Identical capacity, jobs, audit & reports", "PASSED: test_unified_unauthenticated_shared_workspace_across_clients", "backend/tests/test_unified_company_wide.py", "PASS"),
    ("VITEST-01..07", "Frontend component, timer, empty DB onboarding & no-auth layout", "7/7 tests passed in 6.26s", "PASSED: 7 passed (1 file)", "frontend/tests/app.test.tsx", "PASS"),
    ("FE-BUILD", "TypeScript compilation & Vite production bundle", "dist/ built in 7.29s with 0 TS errors", "PASSED: BUILD_EXIT=0", "frontend/package.json", "PASS"),
    ("NPM-AUDIT", "Production npm dependency audit (--omit=dev)", "0 vulnerabilities after removing unused zod/hook-form", "PASSED: found 0 vulnerabilities", "frontend/package-lock.json", "PASS"),
    ("E2E-HEADLESS", "Empty DB onboarding + two-browser SSE timer/restart/pause/resume", "All assertions passed in 54s with 0 console/5xx errors", "PASSED: exit 0", "scripts/e2e_browser_verify.py", "PASS"),
    ("DEMO-VISIBLE", "14-step visible headed Chrome walkthrough across all 17 pages", "2450h / 330h / 2120h / 13.47%, 55h urgent, 16h union, XLSX/CSV verified, 0 errors", "PASSED: 14/14 steps", "scripts/live_demo_walkthrough.py", "PASS"),
    ("INFRA-PG", "Live Neon/PostgreSQL multi-user concurrency & migration test", "Verify against PostgreSQL engine", "BLOCKED: no local psql/Postgres or live Neon secret provided", "Environment check", "BLOCKED"),
    ("INFRA-DOCKER", "Multi-stage Docker build & container health check", "Build & run Dockerfile locally", "BLOCKED: docker binary not installed on host", "Get-Command docker", "BLOCKED"),
    ("INFRA-BACKUP", "PostgreSQL pg_dump & pg_restore roundtrip drill", "Dump & restore non-empty DB", "BLOCKED: pg_dump/pg_restore binaries unavailable locally", "Get-Command pg_dump,pg_restore", "BLOCKED"),
    ("INFRA-CLOUD", "Live Render Free + Neon staging smoke & TLS verification", "Verify deployed HTTPS app after Render deploy", "BLOCKED: awaiting live Render deploy with owner DATABASE_URL", "FREE_DEPLOYMENT_GUIDE.md", "BLOCKED"),
]

SUITE_EVIDENCE = [
    ("Backend Pytest", "PASS", "30 passed, 1 upstream Starlette deprecation warning in 141.60s.", "cd backend; .\\.venv\\Scripts\\pytest.exe -v", "backend/tests/"),
    ("Frontend Build & Vitest", "PASS", "tsc -b && vite build exited 0 (7.29s); Vitest 7 passed (6.26s).", "cd frontend; npm run build; npm test", "frontend/tests/app.test.tsx"),
    ("Frontend Production Security Audit", "PASS", "npm audit --omit=dev found 0 vulnerabilities (unused zod removed).", "cd frontend; npm audit --omit=dev", "frontend/package.json"),
    ("Headless Playwright E2E", "PASS", "Empty DB onboarding + dynamic CNC-ALPHA creation + cross-browser SSE timer + refresh + 409 duplicate rejection + backend restart SSE recovery + pause/resume/complete + unauth 17-page access (54s).", "python -u scripts/e2e_browser_verify.py", "scripts/e2e_browser_verify.py"),
    ("Visible Headed Chrome Walkthrough", "PASS", "14/14 steps verified with 0 JS errors & 0 HTTP 5xx (M1..M5 = 98h/d & 2450h/mo; 330h allocated = 13.47%; 50h+5h urgent = 55h; 4h breakdown -> 18h, overlap -> 16h; 17 routes; mobile viewport).", "python -u scripts/live_demo_walkthrough.py --slow-mo 400 --run-id noauth_final_v1", "Artifact dir final_evidence/"),
    ("Scale Benchmarks (SQLite local)", "PASS", "5M/100J: dash 0.54s, report 6.90s (9.7MB); 20M/100J: dash 0.41s, report 23.27s (28.3MB); 50M/1000J: dash 0.77s, plan 0.75s, jobs 0.08s, report 26.12s (25.5MB); 20M/10000J: synchronous full-matrix report >120s exceeds Render Free timeout.", "Inline Python benchmark harness", "testing_reports/FINAL_QA_REPORT.md"),
    ("Reference Workbook Integrity", "PASS", "SHA-256 unchanged: CA9638D4099F05A40436AD75F60AD9A3056557F9FED6F74719DDC06F30492DB7.", "Get-FileHash", "reference/Master schedule for machine shop 20261118.xlsx"),
    ("PostgreSQL / Neon Verification", "BLOCKED", "No local psql/PostgreSQL service; live Neon DB verification awaits deployment/URL.", "Environment check", "testing_reports/DATABASE_VERIFICATION_REPORT.md"),
    ("Docker Multi-Stage Build Verification", "BLOCKED", "docker CLI not installed on this Windows host; Dockerfile verified syntactically & via local Vite+Python build.", "Get-Command docker", "Dockerfile"),
    ("PostgreSQL Backup/Restore Drill", "BLOCKED", "pg_dump / pg_restore not installed on this host.", "Get-Command pg_dump,pg_restore", "DATABASE_BACKUP_RESTORE.md"),
]

CASE_HEADERS = [
    "Test Case ID", "Module", "Test Scenario", "Preconditions", "Test Steps",
    "Expected Result", "Actual Result", "Status", "Severity", "Error Details",
    "Fix Applied", "Retest Status", "Evidence", "Execution Date",
]


def module_for(case_id: int) -> str:
    for lower, upper, module in MODULE_RANGES:
        if lower <= case_id <= upper:
            return module
    return "Unknown"


rows = []
for case_id in range(1, CASE_COUNT + 1):
    if case_id in NOT_APPLICABLE_CASES:
        status = "NOT APPLICABLE"
        reason = NOT_APPLICABLE_CASES[case_id]
        sev = "N/A"
    elif case_id in BLOCKED_CASES:
        status = "BLOCKED"
        reason = BLOCKED_CASES[case_id]
        sev = "High"
    else:
        status = "NOT RUN"
        reason = "Legacy 315-case workbook row has only a generic module placeholder; case-level evidence is recorded in 'Executed Automated Matrix' and 'Suite Evidence'."
        sev = "Unassessed"
    rows.append([
        f"TC-{case_id:03d}", module_for(case_id), f"TC-{case_id:03d}: legacy matrix placeholder",
        "Not defined in source placeholder matrix.", "Not defined in source placeholder matrix.",
        "Not defined in source placeholder matrix.", f"Marked {status}.",
        status, sev, reason, "None.", status,
        "See Executed Automated Matrix & Suite Evidence sheets.", EXECUTION_DATE,
    ])

status_counts = Counter(row[7] for row in rows)
for st in ("PASS", "FAIL", "BLOCKED", "NOT RUN", "NOT APPLICABLE"):
    status_counts.setdefault(st, 0)

auto_counts = Counter(r[5] for r in EXECUTED_AUTOMATED_MATRIX)

wb = Workbook()
case_sheet = wb.active
case_sheet.title = "Legacy 315 Matrix"
case_sheet.append(CASE_HEADERS)
for r in rows:
    case_sheet.append(r)

auto_sheet = wb.create_sheet("Executed Automated Matrix")
auto_sheet.append(["Test ID", "Requirement", "Expected Result", "Actual Result", "Evidence", "Status"])
for r in EXECUTED_AUTOMATED_MATRIX:
    auto_sheet.append(r)

suite_sheet = wb.create_sheet("Suite Evidence")
suite_sheet.append(["Suite / Scenario", "Status", "Actual Result", "Command / Method", "Evidence"])
for r in SUITE_EVIDENCE:
    suite_sheet.append(r)

summary = wb.create_sheet("Summary")
summary.append(["Metric", "Count / Result"])
summary.append(["Executed Automated Checks — PASS", auto_counts["PASS"]])
summary.append(["Executed Automated Checks — FAIL", auto_counts["FAIL"]])
summary.append(["Executed Automated Checks — BLOCKED", auto_counts["BLOCKED"]])
summary.append(["Legacy 315 Matrix — PASS (conservative)", status_counts["PASS"]])
summary.append(["Legacy 315 Matrix — FAIL", status_counts["FAIL"]])
summary.append(["Legacy 315 Matrix — BLOCKED", status_counts["BLOCKED"]])
summary.append(["Legacy 315 Matrix — NOT RUN", status_counts["NOT RUN"]])
summary.append(["Legacy 315 Matrix — NOT APPLICABLE (removed auth/roles)", status_counts["NOT APPLICABLE"]])
summary.append(["Deployment Readiness Verdict", "NOT READY FOR PRODUCTION (Local SQLite/Browser Ready for Staging Deploy)"])

module_summary = wb.create_sheet("Module Summary")
module_summary.append(["Module", "PASS", "FAIL", "BLOCKED", "NOT RUN", "NOT APPLICABLE", "Total"])
for _, _, module in MODULE_RANGES:
    m_rows = [row for row in rows if row[1] == module]
    c = Counter(row[7] for row in m_rows)
    module_summary.append([module, c["PASS"], c["FAIL"], c["BLOCKED"], c["NOT RUN"], c["NOT APPLICABLE"], len(m_rows)])

header_fill = PatternFill("solid", fgColor="1F4E78")
for sheet in (case_sheet, auto_sheet, suite_sheet, summary, module_summary):
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

for idx, w in enumerate([14, 26, 36, 32, 32, 32, 24, 16, 12, 64, 14, 16, 48, 14], 1):
    case_sheet.column_dimensions[chr(64 + idx)].width = w
for idx, w in enumerate([16, 52, 42, 54, 42, 12], 1):
    auto_sheet.column_dimensions[chr(64 + idx)].width = w
for idx, w in enumerate([34, 12, 86, 56, 36], 1):
    suite_sheet.column_dimensions[chr(64 + idx)].width = w
summary.column_dimensions["A"].width = 52
summary.column_dimensions["B"].width = 76
for idx, w in enumerate([30, 10, 10, 10, 12, 16, 10], 1):
    module_summary.column_dimensions[chr(64 + idx)].width = w

wb.save(OUT / "Test_Results.xlsx")
print("Generated", OUT / "Test_Results.xlsx")
