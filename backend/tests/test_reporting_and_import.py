import csv
from datetime import date
from io import BytesIO
from pathlib import Path

import openpyxl

from app.core.database import get_session_factory
from app.models.reporting import ReportGenerationJob
from app.workers.report_worker import process_pending_report_jobs_once
from tests.conftest import auth_headers

REF_WORKBOOK = Path(__file__).resolve().parents[2] / "reference" / "Master schedule for machine shop 20261118.xlsx"


def _get_monthly_master_workbook_bytes() -> tuple[str, bytes]:
    if REF_WORKBOOK.exists():
        return REF_WORKBOOK.name, REF_WORKBOOK.read_bytes()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Monthly Planning"
    ws.cell(9, 1, "Month")
    ws.cell(9, 2, 11)
    ws.cell(9, 7, 2026)
    headers = ["Sr No", "Job No", "Tool", "Required Hours", "Completed Hours", "Balance", "Required Machine", date(2026, 11, 18), None, None, None, None]
    for c, v in enumerate(headers, start=1):
        ws.cell(11, c, v)
    for c, mc in enumerate(["M1", "M2", "M3", "M4", "M5"], start=8):
        ws.cell(12, c, mc)
    ws.cell(12, 1, 1)
    ws.cell(12, 3, "A- Pad")
    ws.cell(12, 4, 20.0)
    ws.cell(12, 5, 20.0)
    ws.cell(12, 7, "M1 - FINISH")
    ws.cell(13, 1, 2)
    ws.cell(13, 3, "B- Lower tool")
    ws.cell(13, 4, 50.0)
    ws.cell(13, 5, 30.0)
    ws.cell(13, 7, "M2 - FINISH")
    ws.cell(14, 1, 3)
    ws.cell(14, 3, "D")
    ws.cell(14, 4, 20.0)
    ws.cell(14, 5, 10.0)
    ws.cell(14, 7, "M5 - PAD/BLOCK")
    for idx in range(4, 25):
        r = 11 + idx
        ws.cell(r, 1, idx)
        ws.cell(r, 3, f"Tool-{idx}")
        ws.cell(r, 4, 24.0)
        ws.cell(r, 5, 0.0)
        ws.cell(r, 7, f"M{((idx - 1) % 5) + 1}")
    wu = wb.create_sheet("UTILIZATION ")
    wu.append(["Machine", "Specification"])
    wu.append(["Okoma 1(M1)", "Finish machining"])
    wu.append(["Okoma 2(M2)", "Finish machining"])
    wu.append(["SNK (M3 )", "Rough machining"])
    wu.append(["Nicolus(M4)", "Pad/block machining"])
    wu.append(["Hardford(M5)", "Pad/block machining"])
    buf = BytesIO()
    wb.save(buf)
    return "Synthetic_Master_Schedule_202611.xlsx", buf.getvalue()


def test_excel_and_csv_generation_and_formula_injection_protection(client):
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")

    # Add a 6th machine dynamically to prove machine count is not hardcoded to 5
    cats = client.get("/api/v1/machines/categories", headers=admin_h).json()
    m6_resp = client.post(
        "/api/v1/machines",
        headers=admin_h,
        json={"machine_code": "M6", "machine_name": "Mazak VCN", "category_id": cats[0]["id"], "daily_available_hours": 20.0},
    )
    assert m6_resp.status_code == 201
    m6_id = m6_resp.json()["id"]

    # Create a job whose tool_name starts with '=' to verify CSV formula injection neutralization
    job_resp = client.post(
        "/api/v1/jobs",
        headers=planner_h,
        json={
            "job_number": "SEC-CSV-1",
            "serial_number": "1",
            "tool_name": "=CMD('calc')",
            "required_hours": 16.0,
            "assigned_machine_id": m6_id,
            "auto_schedule": False,
        },
    )
    assert job_resp.status_code == 201
    jid = job_resp.json()["id"]

    assert client.put(
        "/api/v1/planning/allocations",
        headers=planner_h,
        json={"machine_id": m6_id, "job_id": jid, "allocation_date": "2026-11-18", "planned_hours": 10.0},
    ).status_code == 200

    # Generate reports for November 2026
    gen = client.post("/api/v1/reports/generate", headers=planner_h, json={"planning_year": 2026, "planning_month": 11})
    assert gen.status_code == 200, gen.text

    # Download and inspect Excel workbook matching company format
    xlsx_dl = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=XLSX", headers=planner_h)
    assert xlsx_dl.status_code == 200
    wb = openpyxl.load_workbook(BytesIO(xlsx_dl.content))
    assert wb.sheetnames == ["Monthly Planning", "UTILIZATION "]
    ws_plan = wb["Monthly Planning"]
    ws_util = wb["UTILIZATION "]
    assert ws_plan["B9"].value == 11
    assert ws_plan["G9"].value == 2026
    assert ws_plan["A11"].value == "Sr. No."
    assert ws_plan["B11"].value == "Tool"
    assert ws_plan.cell(row=13, column=2).value == "=CMD('calc')"

    # Verify M6 appears in 'UTILIZATION ' and weighted Overall Utilization formula is used
    machine_codes_in_util = [ws_util.cell(row=r, column=1).value for r in range(3, 12)]
    assert "M6" in machine_codes_in_util
    assert "SUM(" in str(ws_util["G3"].value)

    # Download Flattened Monthly Planning CSV and verify BOM, headers, and formula sanitization
    csv_dl = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=CSV_PLANNING&profile=FLATTENED", headers=planner_h)
    assert csv_dl.status_code == 200
    text = csv_dl.content.decode("utf-8-sig")
    rows = list(csv.reader(text.splitlines()))
    assert rows[0][:7] == ["Sr. No.", "Tool", "Required Hours", "Completed Hours", "Balance Hours", "Status", "Required Machine"]
    assert "2026-11-18_M6" in rows[0]
    assert rows[1][1] == "'=CMD('calc')"
    # Ensure zero Excel formulas appear in CSV
    for r in rows:
        for cell in r:
            assert not str(cell).startswith("=")

    # Download Multi-Row CSV profile and verify multi-row header & top summary structure
    csv_multi = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=CSV_PLANNING&profile=MULTI_ROW", headers=planner_h)
    assert csv_multi.status_code == 200
    m_rows = list(csv.reader(csv_multi.content.decode("utf-8-sig").splitlines()))
    assert m_rows[2][1] == "Total Machine Load"
    assert m_rows[7][0] == "Month"
    assert m_rows[8][0] == "Sr. No."
    assert m_rows[9][7] == "M1"
    for r in m_rows:
        for cell in r:
            assert not str(cell).startswith("=")

    # Verify history and ZIP bundle download
    hist = client.get("/api/v1/reports/history?year=2026&month=11", headers=planner_h).json()
    assert len(hist) >= 5
    zip_dl = client.get("/api/v1/reports/download/zip?year=2026&month=11", headers=planner_h)
    assert zip_dl.status_code == 200
    assert len(zip_dl.content) > 500


def test_stale_report_is_not_downloadable_while_new_revision_is_running(client):
    auth_headers(client)
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    generated = client.post(
        "/api/v1/reports/generate",
        headers=planner_h,
        json={"planning_year": 2026, "planning_month": 11},
    )
    assert generated.status_code == 200, generated.text

    with get_session_factory()() as db:
        from sqlalchemy import select
        from app.models.auth import Company
        cid = db.scalar(select(Company.id).where(Company.code == "DEFAULT"))
        db.add(
            ReportGenerationJob(
                company_id=cid,
                planning_year=2026,
                planning_month=11,
                trigger_reason="test_new_revision",
                status="RUNNING",
                attempts=1,
                data_revision=2,
            )
        )
        db.commit()

    report_status_response = client.get(
        "/api/v1/reports/status?year=2026&month=11",
        headers=planner_h,
    )
    assert report_status_response.headers["cache-control"] == "no-store"
    report_status = report_status_response.json()
    assert report_status["queue_status"] == "RUNNING"
    assert report_status["data_revision"] == 2
    assert report_status["latest_reports"]["XLSX"]["data_revision"] == 1

    download = client.get(
        "/api/v1/reports/download/latest?year=2026&month=11&report_format=XLSX",
        headers=planner_h,
    )
    assert download.status_code == 409
    assert "revision 2 is not ready" in download.json()["detail"]


def test_excel_import_dry_run_formula_errors_and_safe_status(client):
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Monthly Planning"
    ws.append(["S.No", "Job No.", "Tool Name", "Req. Hrs", "Comp. Hrs", "Required Machine", "2026-11-18_M1"])
    ws.append(["1", "IMP-100", "Imported Die A", 40.0, 15.0, "M1", 10.0])
    ws.append(["2", "IMP-101", "Broken Formula Job", "#REF!", 0, "M2", 5.0])
    ws.append(["3", "IMP-100", "Duplicate Job", 20.0, 0, "M1", 4.0])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)

    prev = client.post(
        "/api/v1/imports/preview",
        headers=admin_h,
        files={"file": ("master.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert prev.status_code == 200, prev.text
    pjson = prev.json()
    assert pjson["is_dry_run"] is True
    assert pjson["valid_rows"] == 1
    assert pjson["error_rows"] == 2
    assert pjson["preview_rows"][0]["mapped_status"] == "PAUSED"

    commit = client.post(
        "/api/v1/imports/commit",
        headers=admin_h,
        files={"file": ("master.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert commit.status_code == 200
    assert commit.json()["created_jobs_count"] == 1

    jobs = client.get("/api/v1/jobs?search=IMP-100", headers=admin_h).json()["items"]
    assert len(jobs) == 1
    assert jobs[0]["status"] == "PAUSED"
    assert jobs[0]["completed_hours"] == 15.0
    assert jobs[0]["remaining_hours"] == 25.0

    commit2 = client.post(
        "/api/v1/imports/commit",
        headers=admin_h,
        files={"file": ("master.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert commit2.status_code == 200
    assert commit2.json()["created_jobs_count"] == 0
    assert commit2.json()["updated_jobs_count"] == 1


def test_import_actual_company_workbook_and_automatic_report_regeneration(client):
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")

    wb_name, raw_bytes = _get_monthly_master_workbook_bytes()

    # 1. Dry-run preview on monthly multi-row master format
    prev = client.post(
        "/api/v1/imports/preview",
        headers=admin_h,
        files={"file": (wb_name, raw_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert prev.status_code == 200, prev.text
    pjson = prev.json()
    assert pjson["sheet_name"] == "Monthly Planning"
    assert pjson["planning_year"] == 2026
    assert pjson["planning_month"] == 11
    assert pjson["valid_rows"] == 24
    assert pjson["error_rows"] == 0
    assert len(pjson["machines_detected"]) == 5

    # 2. Commit import of all 24 jobs
    commit = client.post(
        "/api/v1/imports/commit",
        headers=admin_h,
        files={"file": (wb_name, raw_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["created_jobs_count"] == 24

    jobs = client.get("/api/v1/jobs?page_size=100", headers=planner_h).json()["items"]
    assert len(jobs) == 24
    by_tool = {j["tool_name"]: j for j in jobs}

    # Verify A- Pad, B- Lower tool, D, and X hours & safe status mapping
    assert by_tool["A- Pad"]["required_hours"] == 20.0
    assert by_tool["A- Pad"]["completed_hours"] == 20.0
    assert by_tool["A- Pad"]["remaining_hours"] == 0.0
    assert by_tool["A- Pad"]["status"] == "COMPLETED"
    assert by_tool["A- Pad"]["assigned_machine_code"] == "M1"

    assert by_tool["B- Lower tool"]["required_hours"] == 50.0
    assert by_tool["B- Lower tool"]["completed_hours"] == 30.0
    assert by_tool["B- Lower tool"]["remaining_hours"] == 20.0
    # Critically: partially completed job imported as PAUSED, NEVER auto-RUNNING!
    assert by_tool["B- Lower tool"]["status"] == "PAUSED"
    assert by_tool["B- Lower tool"]["assigned_machine_code"] == "M2"

    assert by_tool["D"]["required_hours"] == 20.0
    assert by_tool["D"]["completed_hours"] == 10.0
    assert by_tool["D"]["remaining_hours"] == 10.0
    assert by_tool["D"]["status"] == "PAUSED"
    assert by_tool["D"]["assigned_machine_code"] == "M5"

    # 3. Allocate hours to M5 (which had the =5 MOD bug in original Excel) & verify auto-regeneration!
    machines = client.get("/api/v1/machines", headers=planner_h).json()
    m5_id = next(m["id"] for m in machines if m["machine_code"] == "M5")
    job_d_id = by_tool["D"]["id"]
    alloc_resp = client.put(
        "/api/v1/planning/allocations",
        headers=planner_h,
        json={"machine_id": m5_id, "job_id": job_d_id, "allocation_date": "2026-11-18", "planned_hours": 8.0},
    )
    assert alloc_resp.status_code == 200

    # Process queued automatic report regeneration job
    processed = process_pending_report_jobs_once(ignore_debounce=True)
    assert processed >= 1

    # Verify regenerated Excel & CSV reports reflect the 8h M5 allocation
    xlsx_dl = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=XLSX", headers=planner_h)
    wb_gen = openpyxl.load_workbook(BytesIO(xlsx_dl.content))
    ws_util = wb_gen["UTILIZATION "]
    # M5 is row 7; verify MOD(..., 5)=4 is fixed (not =5!)
    assert "=4)" in str(ws_util["C7"].value)

    util_csv = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=CSV_UTILIZATION", headers=planner_h)
    u_rows = list(csv.reader(util_csv.content.decode("utf-8-sig").splitlines()))
    m5_row = next(r for r in u_rows if r[0] == "M5")
    assert m5_row[5] == "8.00"  # Planned Hours for M5 == 8.00h


def test_import_duplicate_prevention_and_concurrent_report_safety(client):
    """Verify update_existing=False skips existing jobs safely and concurrent report generation never corrupts ZIP XML."""
    auth_headers(client)
    from concurrent.futures import ThreadPoolExecutor

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Monthly Planning"
    ws.append(["S.No", "Job No.", "Tool Name", "Req. Hrs", "Comp. Hrs", "Required Machine", "2026-12-18_M1"])
    ws.append(["1", "DUP-01", "Original Die", 30.0, 10.0, "M1", 8.0])
    buf = BytesIO()
    wb.save(buf)
    raw = buf.getvalue()

    c1 = client.post(
        "/api/v1/imports/commit",
        data={"update_existing": "false"},
        files={"file": ("dup.xlsx", raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert c1.status_code == 200 and c1.json()["created_jobs_count"] == 1

    # Re-commit with higher required_hours and update_existing=false -> must not duplicate or mutate existing job
    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.title = "Monthly Planning"
    ws2.append(["S.No", "Job No.", "Tool Name", "Req. Hrs", "Comp. Hrs", "Required Machine", "2026-12-18_M1"])
    ws2.append(["1", "DUP-01", "Changed Die", 99.0, 0.0, "M1", 12.0])
    buf2 = BytesIO()
    wb2.save(buf2)
    c2 = client.post(
        "/api/v1/imports/commit",
        data={"update_existing": "false"},
        files={"file": ("dup2.xlsx", buf2.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert c2.status_code == 200
    assert c2.json()["created_jobs_count"] == 0
    jobs = client.get("/api/v1/jobs?search=DUP-01").json()["items"]
    assert len(jobs) == 1
    assert jobs[0]["required_hours"] == 30.0
    assert jobs[0]["completed_hours"] == 10.0

    # Concurrent report generation triggers for same month must never hit Bad CRC-32 zip errors
    def _gen():
        return client.post("/api/v1/reports/generate", json={"planning_year": 2026, "planning_month": 12, "trigger_reason": "concurrent_test"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        res_list = [f.result() for f in (pool.submit(_gen), pool.submit(_gen))]
    for r in res_list:
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "COMPLETED"

