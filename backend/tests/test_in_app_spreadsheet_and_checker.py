"""Tests for in-application 9-column Spreadsheet View API, XLSX/CSV export, and Capacity Checker existing-job scheduling."""
import csv
import io
from datetime import date, timedelta

import openpyxl

from tests.conftest import auth_headers


def _seed_machines(client, h):
    cats = client.get("/api/v1/machines/categories", headers=h).json()
    if not cats:
        cats = [client.post("/api/v1/machines/categories", headers=h, json={"code": "VMC", "name": "VMC"}).json()]
    ms = client.get("/api/v1/machines", headers=h).json()
    if len(ms) < 2:
        m1 = client.post("/api/v1/machines", headers=h, json={"machine_code": "SS-M1", "machine_name": "Okuma 1", "category_id": cats[0]["id"], "daily_available_hours": 22.0}).json()
        m2 = client.post("/api/v1/machines", headers=h, json={"machine_code": "SS-M2", "machine_name": "SNK", "category_id": cats[0]["id"], "daily_available_hours": 20.0}).json()
        return m1, m2, cats[0]
    return ms[0], ms[1], cats[0]


def test_spreadsheet_crud_validation_concurrency_running_guard_and_export(client):
    h = auth_headers(client)
    m1, m2, _cat = _seed_machines(client, h)

    # 1. Batch-create 2 valid rows + 4 invalid rows in one call -> valid rows save, bad rows report per-row error
    res = client.post(
        "/api/v1/jobs/spreadsheet/batch-save",
        headers=h,
        json={
            "rows": [
                {"client_row_id": "d1", "job_order_no": "SS-100", "item_description": "Lower Die", "item_no": "1", "required_hr": 50, "completed_hrs": 10, "work_status": "PAUSED", "machine_name": m1["machine_name"]},
                {"client_row_id": "d2", "job_order_no": "SS-100", "item_description": "Core Pin", "item_no": "2", "required_hr": 20, "completed_hrs": 0, "work_status": "SCHEDULED", "machine_name": m2["machine_name"]},
                {"client_row_id": "bad1", "job_order_no": "SS-BAD-1", "item_description": "Bad Hrs", "item_no": "1", "required_hr": -5, "completed_hrs": 0, "work_status": "PENDING", "machine_name": ""},
                {"client_row_id": "bad2", "job_order_no": "SS-BAD-2", "item_description": "Bad Mach", "item_no": "1", "required_hr": 10, "completed_hrs": 0, "work_status": "SCHEDULED", "machine_name": "GhostMachine"},
                {"client_row_id": "bad3", "job_order_no": "SS-BAD-3", "item_description": "Run New", "item_no": "1", "required_hr": 10, "completed_hrs": 0, "work_status": "RUNNING", "machine_name": m1["machine_name"]},
                {"client_row_id": "bad4", "job_order_no": "SS-BAD-4", "item_description": "Sched No Mach", "item_no": "1", "required_hr": 10, "completed_hrs": 0, "work_status": "SCHEDULED", "machine_name": ""},
            ]
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["created_count"] == 2
    by_cid = {r["client_row_id"]: r for r in body["results"]}
    assert by_cid["d1"]["status"] == "saved" and by_cid["d1"]["server_row"]["balance_hrs"] == 40.0
    assert by_cid["d2"]["status"] == "saved"
    assert all(by_cid[k]["status"] == "error" for k in ("bad1", "bad2", "bad3", "bad4"))

    # 2. Verify GET /jobs/spreadsheet returns exact 9-column records, active machines, & excludes RUNNING from editable_statuses
    sheet = client.get("/api/v1/jobs/spreadsheet", headers=h).json()
    orders = {(r["job_order_no"], r["item_no"]): r for r in sheet["rows"]}
    assert ("SS-100", "1") in orders and ("SS-100", "2") in orders
    assert "RUNNING" not in sheet["editable_statuses"]
    assert any(m["machine_name"] == m1["machine_name"] for m in sheet["machines"])

    ss1 = orders[("SS-100", "1")]
    # Verify Tool Jobs master & Audit logs reflect the spreadsheet creation immediately
    assert any(j["id"] == ss1["job_id"] for j in client.get("/api/v1/jobs", headers=h).json()["items"])
    audits = client.get("/api/v1/audit-logs?page_size=50", headers=h).json()
    assert any(a["action"] == "SPREADSHEET_JOB_CREATE" for a in audits)

    # 3. Optimistic concurrency: edit SS-100/1 from another screen (Job Master PATCH) -> stale spreadsheet save returns conflict!
    assert client.patch(f"/api/v1/jobs/{ss1['job_id']}", headers=h, json={"required_hours": 65.0}).status_code == 200
    conf_res = client.post(
        "/api/v1/jobs/spreadsheet/batch-save",
        headers=h,
        json={
            "rows": [
                {
                    "client_row_id": f"db-{ss1['job_id']}",
                    "job_id": ss1["job_id"],
                    "base_revision": ss1["sync_revision"],
                    "job_order_no": "SS-100",
                    "item_description": "Lower Die Conflicted",
                    "item_no": "1",
                    "required_hr": 55,
                    "completed_hrs": 10,
                    "work_status": "PAUSED",
                    "machine_name": m1["machine_name"],
                }
            ]
        },
    ).json()
    assert conf_res["updated_count"] == 0
    assert conf_res["results"][0]["status"] == "conflict"
    assert conf_res["results"][0]["server_row"]["required_hr"] == 65.0

    # Force overwrite applies cleanly and bumps revision
    fw = client.post(
        "/api/v1/jobs/spreadsheet/batch-save",
        headers=h,
        json={
            "rows": [
                {
                    "client_row_id": f"db-{ss1['job_id']}",
                    "job_id": ss1["job_id"],
                    "base_revision": ss1["sync_revision"],
                    "force_overwrite": True,
                    "job_order_no": "SS-100",
                    "item_description": "Lower Die Overwritten",
                    "item_no": "1",
                    "required_hr": 55,
                    "completed_hrs": 10,
                    "work_status": "PAUSED",
                    "machine_name": m2["machine_name"],
                }
            ]
        },
    ).json()
    assert fw["updated_count"] == 1
    assert fw["results"][0]["server_row"]["machine_name"] == m2["machine_name"]

    # 4. Active RUNNING timer protection (ss1 is PAUSED so resume it into RUNNING)
    res_start = client.post(
        f"/api/v1/jobs/{ss1['job_id']}/resume",
        headers=h,
        json={"machine_id": m2["id"], "operator_confirmed": True},
    )
    assert res_start.status_code == 200, res_start.text
    fresh_rev = client.get(f"/api/v1/jobs/{ss1['job_id']}", headers=h).json()["sync_revision"]
    run_guard = client.post(
        "/api/v1/jobs/spreadsheet/batch-save",
        headers=h,
        json={
            "rows": [
                {
                    "client_row_id": f"db-{ss1['job_id']}",
                    "job_id": ss1["job_id"],
                    "base_revision": fresh_rev,
                    "job_order_no": "SS-100",
                    "item_description": "Lower Die Overwritten",
                    "item_no": "1",
                    "required_hr": 55,
                    "completed_hrs": 25,
                    "work_status": "PAUSED",
                    "machine_name": m2["machine_name"],
                }
            ]
        },
    ).json()
    assert run_guard["results"][0]["status"] == "conflict"
    assert client.get(f"/api/v1/jobs/{ss1['job_id']}", headers=h).json()["status"] == "RUNNING"
    # Running job cannot be deleted
    assert client.delete(f"/api/v1/jobs/{ss1['job_id']}", headers=h).status_code == 409

    # 5. Export XLSX & CSV directly from DB in exact 9-column format
    xlsx_resp = client.get("/api/v1/jobs/spreadsheet/export?format=xlsx", headers=h)
    assert xlsx_resp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content), data_only=False)
    ws = wb["Sheet1"]
    assert [ws.cell(2, c).value.strip() for c in range(1, 10)] == [
        "Sr no", "Job order no", "Item description", "Item no",
        "Required hr", "Completed hrs", "Balance Hrs", "Work status", "Machine name",
    ]
    assert "=MAX(0," in str(ws.cell(3, 7).value)
    wb.close()

    csv_resp = client.get("/api/v1/jobs/spreadsheet/export?format=csv", headers=h)
    assert csv_resp.status_code == 200
    csv_rows = list(csv.reader(io.StringIO(csv_resp.content.decode("utf-8-sig"))))
    assert csv_rows[0] == [
        "Sr no", "Job order no", "Item description", "Item no",
        "Required hr", "Completed hrs", "Balance Hrs", "Work status", "Machine name",
    ]
    assert any(r[1] == "SS-100" and r[3] == "1" for r in csv_rows[1:])


def test_original_capacity_checker_evaluate_and_accept_new_job_workflow(client):
    h = auth_headers(client)
    m1, m2, _cat = _seed_machines(client, h)
    today = date.today()
    deadline = today + timedelta(days=10)

    ev = client.post(
        "/api/v1/capacity/checker/evaluate",
        headers=h,
        json={
            "job_order": "CHK-NEW-01",
            "required_hours": 20.0,
            "setup_hours": 0.5,
            "earliest_start_date": today.isoformat(),
            "delivery_deadline": deadline.isoformat(),
            "priority": "NORMAL",
        },
    )
    assert ev.status_code == 200, ev.text
    cand = next(c for c in ev.json()["candidates"] if c["machine_id"] == m2["id"])

    acc = client.post(
        "/api/v1/capacity/checker/accept",
        headers=h,
        json={
            "job_order": "CHK-NEW-01",
            "required_hours": 20.0,
            "setup_hours": 0.5,
            "machine_id": m2["id"],
            "delivery_deadline": deadline.isoformat(),
            "priority": "NORMAL",
            "confirm_late_delivery": True,
            "allocations": [{"allocation_date": a["date"], "hours": a["hours"]} for a in cand["proposed_allocations"]],
        },
    )
    assert acc.status_code == 201, acc.text
    body = acc.json()
    assert "scheduled_existing" not in body
    loaded = client.get(f"/api/v1/jobs/{body['job_id']}", headers=h).json()
    assert loaded["job_order_no"] == "CHK-NEW-01"
    assert loaded["required_hours"] == 20.0
    assert loaded["assigned_machine_id"] == m2["id"]
    assert loaded["status"] == "SCHEDULED"
