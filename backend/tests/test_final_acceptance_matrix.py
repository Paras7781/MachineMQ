"""Mandatory Final Acceptance Verification Tests A-F and 3-Machine Urgent Scenario (X, Y, Z)."""
import csv
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import openpyxl

from app.core.database import get_session_factory
from app.models.calendar import Holiday, MachineDowntime
from app.models.job import (
    DailyMachineAllocation,
    JobExecutionSession,
    JobInterruption,
    JobMachineCompatibility,
    JobProgressEntry,
    JobScheduleSegment,
    JobStatusHistory,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine, MachineCapability, MachineCategory
from app.models.reporting import GeneratedReport, ReportGenerationJob
from tests.conftest import auth_headers


def _reset_to_clean_shop() -> None:
    with get_session_factory()() as db:
        for model in (
            GeneratedReport,
            ReportGenerationJob,
            JobProgressEntry,
            JobInterruption,
            JobExecutionSession,
            JobStatusHistory,
            JobScheduleSegment,
            DailyMachineAllocation,
            MachineJobQueue,
            JobMachineCompatibility,
            ToolJob,
            MachineDowntime,
            Holiday,
            MachineCapability,
            Machine,
            MachineCategory,
        ):
            db.query(model).delete()
        db.commit()


def test_mandatory_capacity_tests_a_to_f(client):
    _reset_to_clean_shop()
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")

    # --- Test F: Completely Empty Database ---
    empty = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=11", headers=planner_h)
    assert empty.status_code == 200
    es = empty.json()["summary"]
    assert empty.json()["machine_capacity_rows"] == []
    assert es["gross_capacity_hours"] == 0.0
    assert es["net_available_capacity_hours"] == 0.0
    assert es["allocated_machining_hours"] == 0.0
    assert es["remaining_job_workload_hours"] == 0.0
    assert es["planned_utilization_pct"] is None
    assert es["actual_utilization_pct"] is None

    # --- Test A: Machine X (22h), Machine Y (20h), Machine Z (18h), 25 working days (Nov 2026) ---
    mx = client.post("/api/v1/machines", headers=admin_h, json={"machine_code": "X", "machine_name": "Machine X", "category_name": "VMC", "daily_available_hours": 22.0}).json()
    my = client.post("/api/v1/machines", headers=admin_h, json={"machine_code": "Y", "machine_name": "Machine Y", "category_name": "VMC", "daily_available_hours": 20.0}).json()
    mz = client.post("/api/v1/machines", headers=admin_h, json={"machine_code": "Z", "machine_name": "Machine Z", "category_name": "VMC", "daily_available_hours": 18.0}).json()

    dash_a = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=11", headers=planner_h).json()
    sa = dash_a["summary"]
    daily_mon = client.get("/api/v1/capacity/dashboard?period=daily&start_date=2026-11-02", headers=planner_h).json()
    assert daily_mon["summary"]["net_available_capacity_hours"] == 60.0  # 22 + 20 + 18 on working day
    ist_today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    assert sa["total_daily_capacity_hours"] == (0.0 if ist_today.weekday() == 6 else 60.0)
    assert sa["total_monthly_capacity_hours"] == 1500.0  # 25 * 60
    by_code = {r["machine_code"]: r for r in dash_a["machine_capacity_rows"]}
    assert by_code["X"]["net_capacity_hours"] == 550.0
    assert by_code["Y"]["net_capacity_hours"] == 500.0
    assert by_code["Z"]["net_capacity_hours"] == 450.0

    # --- Test B: Allocate Job A=100h on X, Job B=150h on Y, Job C=200h on Z ---
    ja = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "JOB-A", "serial_number": "1", "tool_name": "Job A", "required_hours": 100.0, "assigned_machine_id": mx["id"], "auto_schedule": False}).json()
    jb = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "JOB-B", "serial_number": "2", "tool_name": "Job B", "required_hours": 150.0, "assigned_machine_id": my["id"], "auto_schedule": False}).json()
    jc = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "JOB-C", "serial_number": "3", "tool_name": "Job C", "required_hours": 200.0, "assigned_machine_id": mz["id"], "auto_schedule": False}).json()

    # Working dates in Nov 2026 (Mon-Sat)
    work_dates_nov = [
        f"2026-11-{d:02d}"
        for d in range(2, 31)
        if d not in (8, 15, 22, 29)
    ]

    def _allocate_total(machine_id: int, job_id: int, daily_cap: float, total_hrs: float, start_idx: int = 0) -> None:
        rem = total_hrs
        idx = start_idx
        while rem > 0:
            take = min(daily_cap, rem)
            res = client.put(
                "/api/v1/planning/allocations",
                headers=planner_h,
                json={"machine_id": machine_id, "job_id": job_id, "allocation_date": work_dates_nov[idx], "planned_hours": take},
            )
            assert res.status_code == 200, res.text
            rem -= take
            idx += 1

    _allocate_total(mx["id"], ja["id"], 22.0, 100.0)
    _allocate_total(my["id"], jb["id"], 20.0, 150.0)
    _allocate_total(mz["id"], jc["id"], 18.0, 200.0)

    dash_b = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=11", headers=planner_h).json()
    sb = dash_b["summary"]
    assert sb["allocated_machining_hours"] == 450.0
    assert sb["unallocated_capacity_hours"] == 1050.0
    assert sb["planned_utilization_pct"] == 30.0
    by_code_b = {r["machine_code"]: r for r in dash_b["machine_capacity_rows"]}
    assert by_code_b["X"]["unallocated_hours"] == 450.0
    assert by_code_b["Y"]["unallocated_hours"] == 350.0
    assert by_code_b["Z"]["unallocated_hours"] == 250.0

    # --- Test C: Add New 80-hour Job to Machine X within same month ---
    j_new = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "JOB-NEW80", "serial_number": "4", "tool_name": "New 80h Job", "required_hours": 80.0, "assigned_machine_id": mx["id"], "auto_schedule": False}).json()
    _allocate_total(mx["id"], j_new["id"], 22.0, 80.0, start_idx=6)

    dash_c = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=11", headers=planner_h).json()
    sc = dash_c["summary"]
    by_code_c = {r["machine_code"]: r for r in dash_c["machine_capacity_rows"]}
    assert by_code_c["X"]["allocated_hours"] == 180.0
    assert by_code_c["X"]["unallocated_hours"] == 370.0
    assert sc["allocated_machining_hours"] == 530.0
    assert sc["unallocated_capacity_hours"] == 970.0
    assert abs(sc["planned_utilization_pct"] - 35.33) <= 0.01

    # --- Test D: Machine Overload Prevention (550h capacity vs 600h proposed -> 50h shortage, 109.09%, blocked) ---
    chk_d = client.post(
        "/api/v1/capacity/checker/evaluate",
        headers=planner_h,
        json={
            "tool_name": "Heavy Overload Test",
            "required_hours": 420.0,  # 180 already allocated + 420 = 600h on X (550h cap -> 50h shortage!)
            "compatible_machine_ids": [mx["id"]],
            "earliest_start_date": "2026-11-01",
            "delivery_deadline": "2026-11-30",
        },
    )
    assert chk_d.status_code == 200
    cand_x = chk_d.json()["candidates"][0]
    assert cand_x["capacity_shortage_hours"] == 50.0
    assert abs(cand_x["projected_utilization_pct"] - 109.09) <= 0.02
    assert cand_x["can_meet_deadline"] is False

    # Silent overbooking on planning day (trying 23h on X's 22h day without allow_overload) is rejected
    over = client.put(
        "/api/v1/planning/allocations",
        headers=planner_h,
        json={"machine_id": mx["id"], "job_id": j_new["id"], "allocation_date": "2026-11-28", "planned_hours": 23.0},
    )
    assert over.status_code == 409

    # --- Test E: Breakdown (22h daily cap - 4h breakdown = 18h revised daily capacity) ---
    bd_res = client.post(
        "/api/v1/calendar/downtime",
        headers=admin_h,
        json={
            "machine_id": mx["id"],
            "downtime_type": "BREAKDOWN",
            "start_at": "2026-11-28T08:00:00",
            "end_at": "2026-11-28T12:00:00",
            "reason": "Spindle alarm",
        },
    )
    assert bd_res.status_code == 201
    x_cal = next(r for r in client.get("/api/v1/capacity/machines?year=2026&month=11", headers=planner_h).json()["machines"] if r["machine_code"] == "X")
    nov28 = next(d for d in x_cal["date_calendar"] if d["date"] == "2026-11-28")
    assert nov28["gross_hours"] == 22.0
    assert nov28["downtime_hours"] == 4.0
    assert nov28["net_capacity_hours"] == 18.0


def test_mandatory_3_machine_urgent_scenario_xyz(client):
    _reset_to_clean_shop()
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")

    mx = client.post("/api/v1/machines", headers=admin_h, json={"machine_code": "X", "machine_name": "Machine X", "category_name": "General", "daily_available_hours": 22.0}).json()
    my = client.post("/api/v1/machines", headers=admin_h, json={"machine_code": "Y", "machine_name": "Machine Y", "category_name": "General", "daily_available_hours": 20.0}).json()
    mz = client.post("/api/v1/machines", headers=admin_h, json={"machine_code": "Z", "machine_name": "Machine Z", "category_name": "General", "daily_available_hours": 18.0}).json()

    ja = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "JOB-A", "serial_number": "1", "tool_name": "Job A", "required_hours": 50.0, "assigned_machine_id": mx["id"]}).json()
    jb = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "JOB-B", "serial_number": "2", "tool_name": "Job B", "required_hours": 40.0, "assigned_machine_id": my["id"]}).json()
    jc = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "JOB-C", "serial_number": "3", "tool_name": "Job C", "required_hours": 30.0, "assigned_machine_id": mz["id"]}).json()

    # All three jobs running on X, Y, Z simultaneously
    assert client.post(f"/api/v1/jobs/{ja['id']}/start", headers=op_h, json={"machine_id": mx["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{jb['id']}/start", headers=op_h, json={"machine_id": my["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{jc['id']}/start", headers=op_h, json={"machine_id": mz["id"]}).status_code == 200

    # Complete 30h on Job A (20h remaining)
    assert client.post(f"/api/v1/jobs/{ja['id']}/progress", headers=op_h, json={"hours_delta": 30.0}).status_code == 200

    # Insert 5h Urgent Job U on Machine X (confirm safe stop)
    urg = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=planner_h,
        json={
            "machine_id": mx["id"],
            "job_number": "JOB-U",
            "tool_name": "Urgent Job U",
            "required_hours": 5.0,
            "reason": "Priority customer breakdown",
            "safe_stop_confirmed": True,
            "preview_only": False,
        },
    )
    assert urg.status_code == 200, urg.text
    ju_id = urg.json()["urgent_job"]["id"]

    # Job A preserved 30h completed & 20h remaining; Y and Z unaffected (still RUNNING!)
    ja_paused = client.get(f"/api/v1/jobs/{ja['id']}", headers=op_h).json()
    assert ja_paused["status"] == "PAUSED"
    assert ja_paused["completed_hours"] == 30.0
    assert ja_paused["remaining_hours"] == 20.0
    assert client.get(f"/api/v1/jobs/{jb['id']}", headers=op_h).json()["status"] == "RUNNING"
    assert client.get(f"/api/v1/jobs/{jc['id']}", headers=op_h).json()["status"] == "RUNNING"

    # Start & complete Urgent Job U (5h) on Machine X
    assert client.post(f"/api/v1/jobs/{ju_id}/start", headers=op_h, json={"machine_id": mx["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{ju_id}/complete", headers=op_h, json={"final_hours_delta": 5.0}).status_code == 200

    # Resume Job A (20h remaining) & complete it
    assert client.post(f"/api/v1/jobs/{ja['id']}/resume", headers=op_h, json={"operator_confirmed": True}).status_code == 200
    assert client.post(f"/api/v1/jobs/{ja['id']}/complete", headers=op_h, json={"final_hours_delta": 20.0}).status_code == 200

    ja_done = client.get(f"/api/v1/jobs/{ja['id']}", headers=op_h).json()
    ju_done = client.get(f"/api/v1/jobs/{ju_id}", headers=op_h).json()
    assert ja_done["completed_hours"] == 50.0
    assert ju_done["completed_hours"] == 5.0

    # Verify Reports & Utilization on Machine X = 55.0h combined productive hours; Y and Z still RUNNING
    from datetime import date
    today = date.today()
    util_x = next(
        r
        for r in client.get(f"/api/v1/utilization?year={today.year}&month={today.month}", headers=planner_h).json()["machines"]
        if r["machine_code"] == "X"
    )
    assert util_x["actual_hours"] == 55.0

    assert client.post("/api/v1/reports/generate", headers=planner_h, json={"planning_year": today.year, "planning_month": today.month}).status_code == 200
    csv_u = client.get(f"/api/v1/reports/download/latest?year={today.year}&month={today.month}&report_format=CSV_UTILIZATION", headers=planner_h)
    rows = list(csv.reader(csv_u.content.decode("utf-8-sig").splitlines()))
    x_row = next(r for r in rows if r[0] == "X")
    assert x_row[6] == "55.00"
    assert client.get(f"/api/v1/jobs/{jb['id']}", headers=op_h).json()["status"] == "RUNNING"
    assert client.get(f"/api/v1/jobs/{jc['id']}", headers=op_h).json()["status"] == "RUNNING"
