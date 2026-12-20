import csv
import io
from datetime import date
from pathlib import Path

import openpyxl

from app.workers.report_worker import process_pending_report_jobs_once
from tests.conftest import auth_headers

CLIENT_REF_WORKBOOK = Path(__file__).resolve().parents[2] / "reference" / "Master_Schedule_2026_12.xlsx"
ANONYMIZED_CLIENT_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic_client_schedule.xlsx"


def _create_machine(client, headers, code: str, name: str, daily_hours: float = 22.0):
    cats = client.get("/api/v1/machines/categories", headers=headers).json()
    resp = client.post(
        "/api/v1/machines",
        headers=headers,
        json={
            "machine_code": code,
            "machine_name": name,
            "category_id": cats[0]["id"],
            "daily_available_hours": daily_hours,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_import_reference_client_workbook_and_reimport_no_duplicates(client):
    wb_path = ANONYMIZED_CLIENT_FIXTURE if ANONYMIZED_CLIENT_FIXTURE.exists() else CLIENT_REF_WORKBOOK
    assert wb_path.exists()
    expected_order = "DEMO-ORD-001" if wb_path == ANONYMIZED_CLIENT_FIXTURE else "D27miscmd486"
    expected_desc = "sample lower die" if wb_path == ANONYMIZED_CLIENT_FIXTURE else "lower die"
    h = auth_headers(client)
    raw = wb_path.read_bytes()

    prev = client.post(
        "/api/v1/imports/preview",
        headers=h,
        files={"file": (wb_path.name, raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert prev.status_code == 200, prev.text
    pd = prev.json()
    assert pd["valid_rows"] == 1
    assert pd["error_rows"] == 0
    assert pd["preview_rows"][0]["job_order_no"] == expected_order
    assert pd["preview_rows"][0]["tool_name"] == expected_desc
    assert pd["preview_rows"][0]["item_no"] == "1"
    assert pd["preview_rows"][0]["required_hours"] == 30.0

    com1 = client.post(
        "/api/v1/imports/commit",
        headers=h,
        data={"update_existing": "true"},
        files={"file": (wb_path.name, raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert com1.status_code == 200, com1.text
    assert com1.json()["created_jobs_count"] == 1
    assert com1.json()["updated_jobs_count"] == 0

    # Re-importing same file updates cleanly instead of duplicating
    com2 = client.post(
        "/api/v1/imports/commit",
        headers=h,
        data={"update_existing": "true"},
        files={"file": (wb_path.name, raw, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert com2.status_code == 200, com2.text
    assert com2.json()["created_jobs_count"] == 0
    assert com2.json()["updated_jobs_count"] == 1

    jobs = client.get("/api/v1/jobs", headers=h).json()["items"]
    assert len(jobs) == 1
    assert jobs[0]["tool_name"] == expected_desc


def test_client_xlsx_csv_multi_item_overrun_validation_and_templates(client):
    h = auth_headers(client)
    m1 = _create_machine(client, h, "OKUMA-01", "Okuma 1", 22.0)

    # 1. Export blank XLSX & CSV templates -> verify live machine dropdown + exact row 2 headers
    tpl_xlsx = client.get("/api/v1/reports/templates/client-schedule?format=xlsx", headers=h)
    assert tpl_xlsx.status_code == 200
    wb_tpl = openpyxl.load_workbook(io.BytesIO(tpl_xlsx.content), data_only=False)
    assert wb_tpl.active.title == "Sheet1"
    ws_tpl = wb_tpl["Sheet1"]
    assert ws_tpl.cell(1, 1).value is None
    assert [ws_tpl.cell(2, c).value for c in range(1, 10)] == [
        "Sr no ",
        "Job order no",
        "Item description",
        "Item no ",
        "Required hr",
        "Completed hrs",
        "Balance Hrs",
        "Work status",
        "Machine name ",
    ]
    ws_lists = wb_tpl["_Lists"]
    list_machines = [ws_lists.cell(r, 1).value for r in range(2, ws_lists.max_row + 1)]
    assert "Okuma 1" in list_machines

    tpl_csv = client.get("/api/v1/reports/templates/client-schedule?format=csv", headers=h)
    assert tpl_csv.status_code == 200
    csv_hdr = next(csv.reader(io.StringIO(tpl_csv.content.decode("utf-8-sig"))))
    assert csv_hdr == [
        "Sr no",
        "Job order no",
        "Item description",
        "Item no",
        "Required hr",
        "Completed hrs",
        "Balance Hrs",
        "Work status",
        "Machine name",
    ]

    # 2. Import multi-item CSV sharing Job order no 'ORD-900' + overrun row (50h req, 66h completed)
    csv_payload = "\n".join(
        [
            "Sr no,Job order no,Item description,Item no,Required hr,Completed hrs,Balance Hrs,Work status,Machine name",
            "1,ORD-900,Upper Shoe,1,44,0,44,SCHEDULED,Okuma 1",
            "2,ORD-900,Lower Plate,2,50,66,0,PAUSED,Okuma 1",
        ]
    ).encode("utf-8")

    res_csv = client.post(
        "/api/v1/imports/commit",
        headers=h,
        data={"update_existing": "true"},
        files={"file": ("client_multi.csv", csv_payload, "text/csv")},
    )
    assert res_csv.status_code == 200, res_csv.text
    rc = res_csv.json()
    assert rc["valid_rows"] == 2
    assert rc["error_rows"] == 0
    assert rc["created_jobs_count"] == 2

    jobs = sorted(client.get("/api/v1/jobs", headers=h).json()["items"], key=lambda j: str(j.get("item_no") or ""))
    assert len(jobs) == 2
    assert jobs[0]["tool_name"] == "Upper Shoe"
    assert jobs[0]["remaining_hours"] == 44.0
    # Remaining hours for Upper Shoe must be automatically planned across future working days
    assert jobs[0]["future_planned_hours"] == 44.0

    assert jobs[1]["tool_name"] == "Lower Plate"
    assert jobs[1]["completed_hours"] == 66.0
    assert jobs[1]["remaining_hours"] == 0.0
    assert jobs[1]["overrun_hours"] == 16.0
    assert jobs[1]["is_overrun"] is True

    # 3. Run queued automatic report regeneration and export generated CLIENT_XLSX & CLIENT_CSV
    assert process_pending_report_jobs_once(ignore_debounce=True) >= 1
    today = date.today()
    dl_xlsx = client.get(
        f"/api/v1/reports/download/latest?year={today.year}&month={today.month}&report_format=CLIENT_XLSX",
        headers=h,
    )
    assert dl_xlsx.status_code == 200, dl_xlsx.text
    wb_out = openpyxl.load_workbook(io.BytesIO(dl_xlsx.content), data_only=False)
    ws_out = wb_out["Sheet1"]
    assert ws_out.cell(3, 2).value == "ORD-900"
    assert ws_out.cell(3, 7).value == "=MAX(0,E3-F3)"
    assert ws_out.cell(4, 5).value == 50.0
    assert ws_out.cell(4, 6).value == 66.0
    assert ws_out.cell(4, 9).value == "Okuma 1"

    dl_csv = client.get(
        f"/api/v1/reports/download/latest?year={today.year}&month={today.month}&report_format=CLIENT_CSV",
        headers=h,
    )
    assert dl_csv.status_code == 200, dl_csv.text
    out_rows = list(csv.reader(io.StringIO(dl_csv.content.decode("utf-8-sig"))))
    assert len(out_rows) == 3  # Header + 2 jobs
    assert out_rows[1][1] == "ORD-900"
    assert out_rows[2][6] == "0.00"  # Balance Hrs calculated cleanly even on overrun

    # 4. Validation errors must never be silently discarded
    bad_csv = "\n".join(
        [
            "Sr no,Job order no,Item description,Item no,Required hr,Completed hrs,Balance Hrs,Work status,Machine name",
            "1,BAD-1,Good Job,1,10,0,10,SCHEDULED,Unknown Machine",
            "2,BAD-2,Bad Hours,1,-5,0,0,PENDING,Okuma 1",
            "3,BAD-3,Bad Status,1,10,0,10,FLYING,Okuma 1",
            "4,ORD-900,Duplicate Upper,1,12,0,12,PENDING,Okuma 1",
            "5,ORD-900,Duplicate In File,1,12,0,12,PENDING,Okuma 1",
        ]
    ).encode("utf-8")

    bad_prev = client.post(
        "/api/v1/imports/preview",
        headers=h,
        files={"file": ("bad_rows.csv", bad_csv, "text/csv")},
    )
    assert bad_prev.status_code == 200
    bp = bad_prev.json()
    assert bp["valid_rows"] == 1  # Row 4 only
    assert bp["error_rows"] == 4  # Rows 1, 2, 3, 5
    err_msgs = " | ".join(e["message"] for e in bp["errors"])
    assert "Unknown Machine" in err_msgs
    assert "Invalid Required hr" in err_msgs
    assert "Invalid Work status" in err_msgs
    assert "Duplicate Job order no" in err_msgs
