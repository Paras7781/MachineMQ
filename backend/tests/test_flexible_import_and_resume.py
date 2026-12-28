"""Regression tests for Issue 1 (flexible Excel/CSV import & spreadsheet) and Issue 2 (paused-job resume)."""
import csv
import io
from datetime import date

import openpyxl

from tests.conftest import auth_headers


def _get_m(client, h, code="M1"):
    ms = client.get("/api/v1/machines", headers=h).json()
    return next(m for m in ms if m["machine_code"] == code)


def test_flexible_partial_client_xlsx_csv_import_and_preserve_blanks(client):
    h = auth_headers(client)
    m1 = _get_m(client, h, "M1")

    # 1. Partial XLSX missing optional columns (no Item no, no Balance Hrs, no Work status, no Completed hrs)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append([])  # blank row 1 like client workbook
    ws.append(["Job order no", "Item description", "Required hr", "Machine name"])
    ws.append([None, None, None, None])  # completely empty row -> ignored
    ws.append(["PART-100", "Full Info Part", 40, m1["machine_name"]])
    ws.append(["", "Description Only Draft", "", ""])  # missing order no, req hr, machine
    ws.append(["PART-INCOMP", "", "", m1["machine_name"]])  # missing description & req hr
    ws.append(["PART-BAD-NEG", "Negative Hours", -10, m1["machine_name"]])  # invalid -> rejected
    ws.append(["PART-BAD-MACH", "Bad Machine", 10, "NO_SUCH_MACHINE"])  # invalid -> rejected
    buf = io.BytesIO()
    wb.save(buf)
    raw = buf.getvalue()

    prev = client.post(
        "/api/v1/imports/preview",
        headers=h,
        files={"file": ("partial.xlsx", raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert prev.status_code == 200, prev.text
    pj = prev.json()
    assert pj["valid_rows"] == 3
    assert pj["error_rows"] == 2
    assert len(pj["warnings"]) >= 2

    by_desc = {r["tool_name"]: r for r in pj["preview_rows"]}
    assert by_desc["Full Info Part"]["mapped_status"] == "PENDING"
    assert by_desc["Full Info Part"]["completed_hours"] == 0.0
    assert by_desc["Full Info Part"]["remaining_hours"] == 40.0
    assert by_desc["Description Only Draft"]["auto_generated_id"] is True
    assert by_desc["Description Only Draft"]["job_order_no"].startswith("AUTO-")
    assert by_desc["Description Only Draft"]["is_incomplete"] is True
    assert by_desc["Description Only Draft"]["mapped_status"] == "PENDING"
    assert by_desc["Description Only Draft"]["machine_id"] is None

    com = client.post(
        "/api/v1/imports/commit",
        headers=h,
        data={"update_existing": "true", "overwrite_blanks": "false"},
        files={"file": ("partial.xlsx", raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert com.status_code == 200, com.text
    assert com.json()["created_jobs_count"] == 3

    # Incomplete job MUST NOT be schedulable or startable until Required hr > 0
    jobs = client.get("/api/v1/jobs?page_size=50", headers=h).json()["items"]
    incomp = next(j for j in jobs if j["job_order_no"] == "PART-INCOMP")
    assert incomp["required_hours"] == 0.0
    assert incomp["future_planned_hours"] == 0.0
    assert client.post(
        "/api/v1/planning/auto-schedule",
        headers=h,
        json={"job_id": incomp["id"], "machine_id": m1["id"], "start_date": date.today().isoformat(), "preview_only": True},
    ).status_code == 400
    assert client.post(f"/api/v1/jobs/{incomp['id']}/start", headers=h, json={"machine_id": m1["id"]}).status_code == 400

    # 2. Blank cells on re-import MUST NOT overwrite existing non-empty values when overwrite_blanks=false
    upd_csv = "\n".join(
        [
            "Job order no,Item description,Item no,Required hr,Completed hrs,Work status,Machine name",
            "PART-100,,1,,,,,",
        ]
    ).encode("utf-8")
    r_pres = client.post(
        "/api/v1/imports/commit",
        headers=h,
        data={"update_existing": "true", "overwrite_blanks": "false"},
        files={"file": ("preserve.csv", upd_csv, "text/csv")},
    )
    assert r_pres.status_code == 200, r_pres.text
    p100 = client.get("/api/v1/jobs?search=PART-100", headers=h).json()["items"][0]
    assert p100["tool_name"] == "Full Info Part"
    assert p100["required_hours"] == 40.0
    assert p100["assigned_machine_id"] == m1["id"]

    # Explicit overwrite_blanks=true clears optional fields
    r_over = client.post(
        "/api/v1/imports/commit",
        headers=h,
        data={"update_existing": "true", "overwrite_blanks": "true"},
        files={"file": ("preserve.csv", upd_csv, "text/csv")},
    )
    assert r_over.status_code == 200, r_over.text
    p100_after = client.get("/api/v1/jobs?search=PART-100", headers=h).json()["items"][0]
    assert p100_after["tool_name"] == ""
    assert p100_after["required_hours"] == 0.0
    assert p100_after["assigned_machine_id"] is None


def test_planning_header_csv_flattened_and_multi_row_import_compatibility(client):
    h = auth_headers(client)
    m1 = _get_m(client, h, "M1")

    # Seed one job and generate both FLATTENED and MULTI_ROW Monthly Planning CSV exports
    j = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "PLAN-CSV-1", "serial_number": "1", "tool_name": "Exported Cavity", "required_hours": 22.0, "assigned_machine_id": m1["id"], "auto_schedule": False},
    ).json()
    today = date.today()
    client.put(
        "/api/v1/planning/allocations",
        headers=h,
        json={"machine_id": m1["id"], "job_id": j["id"], "allocation_date": today.isoformat(), "planned_hours": 12.0},
    )
    assert client.post("/api/v1/reports/generate", headers=h, json={"planning_year": today.year, "planning_month": today.month}).status_code == 200

    # Re-import FLATTENED CSV with a brand new row added (using Monthly Planning headers!)
    flat_csv = client.get(
        f"/api/v1/reports/download/latest?year={today.year}&month={today.month}&report_format=CSV_PLANNING&profile=FLATTENED",
        headers=h,
    )
    assert flat_csv.status_code == 200
    flat_rows = list(csv.reader(io.StringIO(flat_csv.content.decode("utf-8-sig"))))
    new_row = ["2", "Added From Flat CSV", "18", "0", "18", "PENDING", "M1"] + [""] * (len(flat_rows[0]) - 7)
    flat_rows.insert(2, new_row)
    buf = io.StringIO()
    csv.writer(buf).writerows(flat_rows)
    res_flat = client.post(
        "/api/v1/imports/preview",
        headers=h,
        files={"file": ("monthly_flat.csv", buf.getvalue().encode("utf-8"), "text/csv")},
    )
    assert res_flat.status_code == 200, res_flat.text
    assert res_flat.json()["valid_rows"] == 2
    assert res_flat.json()["error_rows"] == 0

    # Re-import MULTI_ROW CSV directly
    multi_csv = client.get(
        f"/api/v1/reports/download/latest?year={today.year}&month={today.month}&report_format=CSV_PLANNING&profile=MULTI_ROW",
        headers=h,
    )
    assert multi_csv.status_code == 200
    res_multi = client.post(
        "/api/v1/imports/preview",
        headers=h,
        files={"file": ("monthly_multi.csv", multi_csv.content, "text/csv")},
    )
    assert res_multi.status_code == 200, res_multi.text
    assert res_multi.json()["valid_rows"] == 1
    assert res_multi.json()["error_rows"] == 0


def test_spreadsheet_partial_save_empty_skip_and_incomplete_scheduling_guard(client):
    h = auth_headers(client)
    m1 = _get_m(client, h, "M1")

    res = client.post(
        "/api/v1/jobs/spreadsheet/batch-save",
        headers=h,
        json={
            "rows": [
                {"client_row_id": "empty1", "job_order_no": "", "item_description": "", "item_no": "1", "required_hr": "", "completed_hrs": "0", "work_status": "PENDING", "machine_name": ""},
                {"client_row_id": "part1", "job_order_no": "", "item_description": "Draft Core", "item_no": "", "required_hr": "", "completed_hrs": "", "work_status": "", "machine_name": ""},
                {"client_row_id": "bad_sched", "job_order_no": "SS-INCOMP-SCH", "item_description": "No Req Hrs", "item_no": "1", "required_hr": "", "completed_hrs": "0", "work_status": "SCHEDULED", "machine_name": m1["machine_name"]},
                {"client_row_id": "bad_neg", "job_order_no": "SS-NEG", "item_description": "Neg Hrs", "item_no": "1", "required_hr": -4, "completed_hrs": 0, "work_status": "PENDING", "machine_name": ""},
            ]
        },
    )
    assert res.status_code == 200, res.text
    by_id = {r["client_row_id"]: r for r in res.json()["results"]}
    assert by_id["empty1"]["status"] == "skipped"
    assert by_id["part1"]["status"] == "saved"
    assert by_id["part1"]["server_row"]["job_order_no"].startswith("AUTO-")
    assert by_id["part1"]["server_row"]["is_incomplete"] is True
    assert by_id["part1"]["server_row"]["work_status"] == "PENDING"
    assert by_id["part1"]["server_row"]["completed_hrs"] == 0.0
    assert by_id["bad_sched"]["status"] == "error"
    assert by_id["bad_neg"]["status"] == "error"

    # Later edit draft row to add required hours -> becomes schedulable & balance calculates automatically
    sr = by_id["part1"]["server_row"]
    upd = client.post(
        "/api/v1/jobs/spreadsheet/batch-save",
        headers=h,
        json={
            "rows": [
                {
                    "client_row_id": f"db-{sr['job_id']}",
                    "job_id": sr["job_id"],
                    "base_revision": sr["sync_revision"],
                    "job_order_no": sr["job_order_no"],
                    "item_description": "Draft Core",
                    "item_no": "1",
                    "required_hr": 25,
                    "completed_hrs": 5,
                    "work_status": "SCHEDULED",
                    "machine_name": m1["machine_name"],
                }
            ]
        },
    )
    assert upd.status_code == 200, upd.text
    u_row = upd.json()["results"][0]["server_row"]
    assert u_row["is_incomplete"] is False
    assert u_row["balance_hrs"] == 20.0
    assert u_row["work_status"] == "SCHEDULED"


def test_paused_job_resume_overlap_guard_history_and_urgent_block(client):
    h = auth_headers(client)
    m1 = _get_m(client, h, "M1")

    j1 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "RES-1", "serial_number": "1", "tool_name": "Primary Die", "required_hours": 30.0, "assigned_machine_id": m1["id"], "auto_schedule": True},
    ).json()
    j2 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "RES-2", "serial_number": "2", "tool_name": "Second Die", "required_hours": 20.0, "assigned_machine_id": m1["id"], "auto_schedule": False},
    ).json()

    # Start -> Pause j1 (preserving 6h completed, 24h remaining)
    assert client.post(f"/api/v1/jobs/{j1['id']}/start", headers=h, json={"machine_id": m1["id"]}).status_code == 200
    p1 = client.post(
        f"/api/v1/jobs/{j1['id']}/pause",
        headers=h,
        json={"pause_reason": "Insert swap", "safe_stop_confirmed": True, "hours_completed_delta": 6.0},
    )
    assert p1.status_code == 200 and p1.json()["preserved_completed_hours"] == 6.0

    # Start j2 on same machine -> attempting to resume j1 MUST be blocked with clear 409 message
    assert client.post(f"/api/v1/jobs/{j2['id']}/start", headers=h, json={"machine_id": m1["id"]}).status_code == 200
    blk = client.post(f"/api/v1/jobs/{j1['id']}/resume", headers=h, json={"operator_confirmed": True})
    assert blk.status_code == 409 and "already has an active session" in blk.json()["detail"]

    # Complete j2 -> resume j1 succeeds, preserves 6h completed / 24h remaining, starts new live timer
    assert client.post(f"/api/v1/jobs/{j2['id']}/complete", headers=h, json={"final_hours_delta": 20.0}).status_code == 200
    res = client.post(f"/api/v1/jobs/{j1['id']}/resume", headers=h, json={"operator_confirmed": True})
    assert res.status_code == 200, res.text
    rj = res.json()
    assert rj["status"] == "RUNNING"
    assert rj["completed_hours"] == 6.0
    assert rj["remaining_hours"] == 24.0
    assert rj["started_at"]

    # Machine history returns id + elapsed_hms for live Operator Workspace display
    hist = client.get(f"/api/v1/machines/{m1['id']}/history", headers=h)
    assert hist.status_code == 200
    assert hist.json()[0]["id"] > 0
    assert ":" in hist.json()[0]["elapsed_hms"]

    # Complete j1 cleanly
    assert client.post(f"/api/v1/jobs/{j1['id']}/complete", headers=h, json={"final_hours_delta": 24.0}).status_code == 200
    assert client.get(f"/api/v1/jobs/{j1['id']}", headers=h).json()["status"] == "COMPLETED"
