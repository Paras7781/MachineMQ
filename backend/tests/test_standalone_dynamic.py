import csv
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

import openpyxl

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.models.auth import Company
from app.models.calendar import Holiday, MachineDowntime, MachineShiftAssignment, Shift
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


def _wipe_to_empty_production_state() -> None:
    """Clear sample machines, categories, jobs, and reports so the DB starts truly empty."""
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
            MachineShiftAssignment,
            Shift,
            MachineCapability,
            Machine,
            MachineCategory,
        ):
            db.query(model).delete()
        db.commit()


def test_completely_empty_database_and_no_excel_workbook(client, monkeypatch):
    _wipe_to_empty_production_state()
    with get_session_factory()() as db:
        company = db.query(Company).one()
        assert company.default_daily_capacity_minutes == 0
    settings = get_settings()
    monkeypatch.setattr(settings, "REFERENCE_WORKBOOK_PATH", "Z:/nonexistent/missing_workbook.xlsx")

    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")

    # Zero sample machines or categories exist initially
    assert client.get("/api/v1/machines", headers=admin_h).json() == []
    assert client.get("/api/v1/machines/categories", headers=admin_h).json() == []
    assert client.get("/api/v1/jobs", headers=planner_h).json()["items"] == []
    assert client.get("/api/v1/calendar/shifts", headers=admin_h).json() == []
    assert client.get("/api/v1/dashboard/overview", headers=planner_h).json()["current_shift"] == "No shift configured"

    missing_hours = client.post(
        "/api/v1/machines",
        headers=admin_h,
        json={"machine_code": "MISSING-HOURS", "machine_name": "Must enter actual hours", "category_name": "General"},
    )
    assert missing_hours.status_code == 422
    assert client.get("/api/v1/machines", headers=admin_h).json() == []

    # All capacity-first, planning, Gantt, dashboard, utilization endpoints succeed cleanly on empty DB
    for period_qs in (
        "period=daily&start_date=2028-02-29",
        "period=weekly&start_date=2028-02-28",
        "period=monthly&year=2028&month=2",
        "period=custom&start_date=2028-02-28&end_date=2028-03-02",
    ):
        dash = client.get(f"/api/v1/capacity/dashboard?{period_qs}", headers=planner_h)
        assert dash.status_code == 200, dash.text
        d = dash.json()
        assert d["summary"]["net_available_capacity_hours"] == 0.0
        assert d["summary"]["allocated_machining_hours"] == 0.0
        assert d["summary"]["remaining_job_workload_hours"] == 0.0
        assert d["summary"]["planned_utilization_pct"] is None
        assert d["summary"]["actual_utilization_pct"] is None
        assert d["machine_capacity_rows"] == []

    assert client.get("/api/v1/capacity/machines?year=2028&month=2", headers=planner_h).json()["machines"] == []
    assert client.get("/api/v1/utilization?year=2028&month=2", headers=planner_h).json()["machines"] == []
    assert client.get("/api/v1/planning/monthly?year=2028&month=2", headers=planner_h).json()["machines"] == []
    assert client.get("/api/v1/planning/gantt?start_date=2028-02-01&end_date=2028-02-29", headers=planner_h).json()["machines"] == []
    assert client.get("/api/v1/dashboard/overview?year=2028&month=2", headers=planner_h).json()["machine_cards"] == []

    chk = client.post(
        "/api/v1/capacity/checker/evaluate",
        headers=planner_h,
        json={
            "tool_name": "Empty DB Feasibility Check",
            "required_hours": 10.0,
            "earliest_start_date": "2028-02-21",
            "delivery_deadline": "2028-02-29",
        },
    )
    assert chk.status_code == 200
    assert chk.json()["can_accept_within_deadline"] is False
    assert chk.json()["compatible_machines_count"] == 0

    # Dynamic Excel & CSV generation succeeds even on an empty DB without any workbook file
    gen = client.post(
        "/api/v1/reports/generate",
        headers=planner_h,
        json={"planning_year": 2028, "planning_month": 2, "trigger_reason": "empty_db_test"},
    )
    assert gen.status_code == 200, gen.text

    xlsx = client.get("/api/v1/reports/download/latest?year=2028&month=2&report_format=XLSX", headers=planner_h)
    assert xlsx.status_code == 200
    wb = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert "Monthly Planning" in wb.sheetnames
    assert "UTILIZATION " in wb.sheetnames

    csv_util = client.get("/api/v1/reports/download/latest?year=2028&month=2&report_format=CSV_UTILIZATION", headers=planner_h)
    assert csv_util.status_code == 200
    rows = list(csv.reader(csv_util.content.decode("utf-8-sig").splitlines()))
    assert rows[-1][0] == "OVERALL"
    assert rows[-1][8] == "N/A"


def test_shift_creation_and_machine_assignment_drive_capacity(client):
    _wipe_to_empty_production_state()
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")

    machine = client.post(
        "/api/v1/machines",
        headers=admin_h,
        json={
            "machine_code": "ACTUAL-01",
            "machine_name": "Actual Machine",
            "category_name": "General",
            "daily_available_hours": 10,
        },
    )
    assert machine.status_code == 201, machine.text
    machine_id = machine.json()["id"]

    shift = client.post(
        "/api/v1/calendar/shifts",
        headers=admin_h,
        json={
            "code": "ACTUAL-DAY",
            "name": "Actual Day Shift",
            "start_time": "08:00",
            "end_time": "16:00",
            "is_overnight": False,
            "break_minutes": 30,
            "net_capacity_minutes": 450,
        },
    )
    assert shift.status_code == 201, shift.text
    shift_id = shift.json()["id"]
    assert client.get("/api/v1/calendar/shifts", headers=admin_h).json()[0]["net_capacity_hours"] == 7.5

    assignment = client.post(
        "/api/v1/calendar/machine-shifts",
        headers=admin_h,
        json={"machine_id": machine_id, "shift_id": shift_id, "day_of_week": 0, "is_working": True},
    )
    assert assignment.status_code == 200, assignment.text

    dashboard = client.get(
        "/api/v1/capacity/dashboard?period=daily&start_date=2028-02-28",
        headers=admin_h,
    )
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["summary"]["net_available_capacity_hours"] == 7.5


def test_optional_excel_import_does_not_assume_machine_capacity(client):
    _wipe_to_empty_production_state()
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    workbook_path = Path(__file__).resolve().parents[2] / "reference" / "Master schedule for machine shop 20261118.xlsx"

    response = client.post(
        "/api/v1/imports/commit",
        headers=admin_h,
        files={
            "file": (
                workbook_path.name,
                workbook_path.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert response.status_code == 200, response.text

    machines = client.get("/api/v1/machines", headers=admin_h).json()
    assert len(machines) == 5
    assert all(machine["daily_available_hours"] == 0 for machine in machines)
    assert all(machine["default_shift_config"] is None for machine in machines)


def test_dynamic_scaling_1_5_20_machines_different_hours_months_and_urgent(client):
    _wipe_to_empty_production_state()
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")

    # --- Stage 1: First Machine Added From Empty DB (auto-creates category_name!) ---
    m1_res = client.post(
        "/api/v1/machines",
        headers=admin_h,
        json={
            "machine_code": "CNC-ALPHA",
            "machine_name": "Haas VF-4SS",
            "category_name": "5-Axis Milling",
            "daily_available_hours": 10.0,
            "specifications": "Precision Contouring",
            "supported_operations": ["Milling", "Contouring"],
        },
    )
    assert m1_res.status_code == 201, m1_res.text
    m1 = m1_res.json()
    assert m1["category_name"] == "5-Axis Milling"

    # Feb 2028 (Leap year: 29 days, 4 Sundays -> 25 working days * 10h = 250h)
    j1 = client.post(
        "/api/v1/jobs",
        headers=planner_h,
        json={
            "job_number": "DYN-001",
            "serial_number": "1",
            "tool_name": "Impeller Hub",
            "required_hours": 30.0,
            "assigned_machine_id": m1["id"],
        },
    ).json()
    assert client.put(
        "/api/v1/planning/allocations",
        headers=planner_h,
        json={"machine_id": m1["id"], "job_id": j1["id"], "allocation_date": "2028-02-29", "planned_hours": 8.0},
    ).status_code == 200

    dash_1 = client.get("/api/v1/capacity/dashboard?period=monthly&year=2028&month=2", headers=planner_h).json()
    assert len(dash_1["machine_capacity_rows"]) == 1
    assert dash_1["summary"]["net_available_capacity_hours"] == 250.0
    assert dash_1["summary"]["allocated_machining_hours"] == 8.0
    assert dash_1["summary"]["unallocated_capacity_hours"] == 242.0

    # Generate report for 1 machine in Leap Feb 2028
    assert client.post("/api/v1/reports/generate", headers=planner_h, json={"planning_year": 2028, "planning_month": 2}).status_code == 200
    wb_1 = openpyxl.load_workbook(
        BytesIO(client.get("/api/v1/reports/download/latest?year=2028&month=2&report_format=XLSX", headers=planner_h).content)
    )
    assert wb_1["Monthly Planning"].max_column == 7 + 29 * 1

    # --- Stage 2: Scale to 5 Custom Machines with Different Working Hours ---
    custom_specs = [
        ("LATHE-01", "Mazak QT-250", "CNC Turning", 8.0),
        ("VMC-BETA", "DMG MORI CMX", "5-Axis Milling", 12.0),
        ("EDM-SPARK", "Sodick AG60L", "Wire EDM", 16.0),
        ("GRIND-X", "Okamoto ACC", "Surface Grinding", 20.0),
    ]
    extra_machines = []
    for code, name, cat_name, hrs in custom_specs:
        r = client.post(
            "/api/v1/machines",
            headers=admin_h,
            json={"machine_code": code, "machine_name": name, "category_name": cat_name, "daily_available_hours": hrs},
        )
        assert r.status_code == 201, r.text
        extra_machines.append(r.json())
    lathe = extra_machines[0]

    # Add Maintenance downtime on LATHE-01 on 2027-01-05 (4 hours out of 8h)
    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    with get_session_factory()() as db:
        db.add(
            MachineDowntime(
                machine_id=lathe["id"],
                downtime_type="PLANNED_MAINTENANCE",
                start_at=datetime(2027, 1, 5, 8, 0, tzinfo=tz),
                end_at=datetime(2027, 1, 5, 12, 0, tzinfo=tz),
                duration_minutes=240,
                reason="Spindle alignment",
                is_resolved=True,
            )
        )
        db.commit()

    # Jan 2027 has 31 days; 5 Sundays (Jan 3,10,17,24,31) -> 26 working days.
    # LATHE-01 gross = 26 * 8 = 208h; net = 204h after 4h maintenance.
    lathe_cap = next(
        r
        for r in client.get("/api/v1/capacity/machines?year=2027&month=1", headers=planner_h).json()["machines"]
        if r["machine_code"] == "LATHE-01"
    )
    assert lathe_cap["gross_hours"] == 208.0
    assert lathe_cap["maintenance_hours"] == 4.0
    assert lathe_cap["net_capacity_hours"] == 204.0

    # --- Stage 3: Execute Urgent Interruption on Custom Machine LATHE-01 ---
    orig = client.post(
        "/api/v1/jobs",
        headers=planner_h,
        json={"job_number": "LTH-100", "serial_number": "2", "tool_name": "Custom Shaft", "required_hours": 15.0, "assigned_machine_id": lathe["id"]},
    ).json()
    assert client.post(f"/api/v1/jobs/{orig['id']}/start", headers=op_h, json={"machine_id": lathe["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{orig['id']}/progress", headers=op_h, json={"hours_delta": 6.0}).status_code == 200

    urg_res = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=planner_h,
        json={
            "machine_id": lathe["id"],
            "job_number": "LTH-URG",
            "tool_name": "Urgent Flange",
            "required_hours": 3.0,
            "reason": "Breakdown priority",
            "safe_stop_confirmed": True,
            "preview_only": False,
        },
    )
    assert urg_res.status_code == 200, urg_res.text
    urg_id = urg_res.json()["urgent_job"]["id"]
    assert client.post(f"/api/v1/jobs/{urg_id}/start", headers=op_h, json={"machine_id": lathe["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{urg_id}/complete", headers=op_h, json={"final_hours_delta": 3.0}).status_code == 200
    assert client.post(f"/api/v1/jobs/{orig['id']}/resume", headers=op_h, json={"operator_confirmed": True}).status_code == 200
    assert client.post(f"/api/v1/jobs/{orig['id']}/complete", headers=op_h, json={"final_hours_delta": 9.0}).status_code == 200

    orig_after = client.get(f"/api/v1/jobs/{orig['id']}", headers=planner_h).json()
    assert orig_after["completed_hours"] == 15.0
    assert orig_after["status"] == "COMPLETED"

    # --- Stage 4: Deactivate one machine & Verify Active Machine Count Drops cleanly ---
    grind = extra_machines[3]
    assert client.patch(f"/api/v1/machines/{grind['id']}", headers=admin_h, json={"is_active": False}).status_code == 200
    dash_4 = client.get("/api/v1/capacity/dashboard?period=monthly&year=2027&month=1", headers=planner_h).json()
    assert len(dash_4["machine_capacity_rows"]) == 4

    # --- Stage 5: Scale to 20 Active Machines & Verify Dynamic Excel + CSV Generation ---
    for i in range(1, 17):
        res = client.post(
            "/api/v1/machines",
            headers=admin_h,
            json={
                "machine_code": f"CELL-{i:02d}",
                "machine_name": f"Cell Center {i:02d}",
                "category_name": "Multi-Cell" if i % 2 == 0 else "Roughing Cell",
                "daily_available_hours": float(8 + (i % 5) * 3),
            },
        )
        assert res.status_code == 201, res.text

    dash_20 = client.get("/api/v1/capacity/dashboard?period=monthly&year=2027&month=3", headers=planner_h).json()
    assert len(dash_20["machine_capacity_rows"]) == 20

    assert client.post("/api/v1/reports/generate", headers=planner_h, json={"planning_year": 2027, "planning_month": 3}).status_code == 200
    wb_20 = openpyxl.load_workbook(
        BytesIO(client.get("/api/v1/reports/download/latest?year=2027&month=3&report_format=XLSX", headers=planner_h).content)
    )
    # March 2027 has 31 days * 20 active machines = 620 date columns + 7 fixed columns
    assert wb_20["Monthly Planning"].max_column == 7 + 31 * 20
    csv_20 = client.get("/api/v1/reports/download/latest?year=2027&month=3&report_format=CSV_UTILIZATION", headers=planner_h)
    util_rows = list(csv.reader(csv_20.content.decode("utf-8-sig").splitlines()))
    # 1 header + 20 machine rows + 1 OVERALL row = 22 rows
    assert len(util_rows) == 22
