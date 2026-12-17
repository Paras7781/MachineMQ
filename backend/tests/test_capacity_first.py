import csv
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import openpyxl

from app.core.database import get_session_factory
from app.models.calendar import MachineDowntime
from app.models.machine import Machine
from app.scheduling.calculations import get_machine_day_summary
from tests.conftest import auth_headers


def _get_machine(client, headers, code: str) -> dict:
    machines = client.get("/api/v1/machines", headers=headers).json()
    return next(m for m in machines if m["machine_code"] == code)


def test_overlapping_maintenance_and_breakdown_not_double_counted(client):
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    m1 = _get_machine(client, admin_h, "M1")
    target_day = date(2026, 11, 18)  # Wednesday (22h gross = 1320m)

    with get_session_factory()() as db:
        # Maintenance 10:00-14:00 IST (4h) + Breakdown 12:00-16:00 IST (4h)
        # Union is 10:00-16:00 = 6h (360m), NOT 8h (480m)!
        from zoneinfo import ZoneInfo
        ist = ZoneInfo("Asia/Kolkata")
        db.add(
            MachineDowntime(
                machine_id=m1["id"],
                downtime_type="PLANNED_MAINTENANCE",
                start_at=datetime(2026, 11, 18, 10, 0, tzinfo=ist),
                end_at=datetime(2026, 11, 18, 14, 0, tzinfo=ist),
                duration_minutes=240,
                reason="Spindle PM",
            )
        )
        db.add(
            MachineDowntime(
                machine_id=m1["id"],
                downtime_type="BREAKDOWN",
                start_at=datetime(2026, 11, 18, 12, 0, tzinfo=ist),
                end_at=datetime(2026, 11, 18, 16, 0, tzinfo=ist),
                duration_minutes=240,
                reason="Coolant pump fault",
            )
        )
        db.commit()

        m1_obj = db.get(Machine, m1["id"])
        day_sum = get_machine_day_summary(db, m1_obj, target_day, "Asia/Kolkata")
        assert day_sum.gross_minutes == 1320
        assert day_sum.maintenance_minutes == 240
        assert day_sum.breakdown_minutes == 240
        assert day_sum.unavailable_minutes == 360  # Merged union = 6h, zero double-count!
        assert day_sum.downtime_minutes == 360
        assert day_sum.available_minutes == 960  # 22h - 6h = 16h

    cap_res = client.get("/api/v1/capacity/machines?year=2026&month=11", headers=admin_h).json()
    m1_cap = next(r for r in cap_res["machines"] if r["machine_code"] == "M1")
    nov18 = next(d for d in m1_cap["date_calendar"] if d["date"] == "2026-11-18")
    assert nov18["downtime_hours"] == 6.0
    assert nov18["net_capacity_hours"] == 16.0


def test_capacity_dashboard_zero_full_overload_underutilized_and_cross_month(client):
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")

    # Configure M5 with 16h/day (different working hours per machine) and add M6 with 10h/day (different machine count)
    m1 = _get_machine(client, admin_h, "M1")
    m2 = _get_machine(client, admin_h, "M2")
    m5 = _get_machine(client, admin_h, "M5")
    client.patch(f"/api/v1/machines/{m5['id']}", headers=admin_h, json={"daily_available_hours": 16.0})
    cats = client.get("/api/v1/machines/categories", headers=admin_h).json()
    m6 = client.post(
        "/api/v1/machines",
        headers=admin_h,
        json={"machine_code": "M6", "machine_name": "Zero Cap Test", "category_id": cats[0]["id"], "daily_available_hours": 0.0},
    ).json()

    # Cross-month job: Nov 30 (22h -> FULL on M1) + Dec 1 (10h on M1)
    j1 = client.post(
        "/api/v1/jobs",
        headers=planner_h,
        json={"job_number": "CAP-J1", "serial_number": "1", "tool_name": "Full Day Tool", "required_hours": 50.0, "assigned_machine_id": m1["id"], "auto_schedule": False},
    ).json()
    assert client.put("/api/v1/planning/allocations", headers=planner_h, json={"machine_id": m1["id"], "job_id": j1["id"], "allocation_date": "2026-11-30", "planned_hours": 22.0}).status_code == 200
    assert client.put("/api/v1/planning/allocations", headers=planner_h, json={"machine_id": m1["id"], "job_id": j1["id"], "allocation_date": "2026-12-01", "planned_hours": 10.0}).status_code == 200

    # Overload M2 on 2026-11-30 (24h > 22h)
    j2 = client.post(
        "/api/v1/jobs",
        headers=planner_h,
        json={"job_number": "CAP-J2", "serial_number": "2", "tool_name": "Overload Tool", "required_hours": 40.0, "assigned_machine_id": m2["id"], "auto_schedule": False},
    ).json()
    assert client.put(
        "/api/v1/planning/allocations",
        headers=planner_h,
        json={"machine_id": m2["id"], "job_id": j2["id"], "allocation_date": "2026-11-30", "planned_hours": 24.0, "allow_overload": True, "overload_reason": "Approved 2h overtime"},
    ).status_code == 200

    # Check Daily Capacity Dashboard on 2026-11-30
    dash = client.get("/api/v1/capacity/dashboard?period=daily&start_date=2026-11-30", headers=planner_h).json()
    s = dash["summary"]
    # Gross/Net on Nov 30 (Monday): M1=22, M2=22, M3=22, M4=22, M5=16, M6=0 -> 104h
    assert s["net_available_capacity_hours"] == 104.0
    assert s["allocated_machining_hours"] == 46.0  # 22 + 24
    assert s["unallocated_capacity_hours"] == 58.0  # 104 - 46
    assert s["remaining_job_workload_hours"] == 90.0  # 50 + 40 (distinct from unallocated capacity!)
    assert s["overloaded_machines_count"] == 1  # M2
    assert s["underutilized_machines_count"] == 3  # M3, M4, M5 (M6 has 0 net capacity -> N/A, no ZeroDivisionError)

    m6_row = next(r for r in dash["machine_capacity_rows"] if r["machine_code"] == "M6")
    assert m6_row["net_capacity_hours"] == 0.0
    assert m6_row["planned_utilization_pct"] is None
    assert m6_row["capacity_status"] == "NO_CAPACITY"

    # Cross-month custom range (Nov 30 .. Dec 1)
    custom = client.get("/api/v1/capacity/dashboard?period=custom&start_date=2026-11-30&end_date=2026-12-01", headers=planner_h).json()
    m1_custom = next(r for r in custom["machine_capacity_rows"] if r["machine_code"] == "M1")
    assert m1_custom["net_capacity_hours"] == 44.0
    assert m1_custom["allocated_hours"] == 32.0
    assert m1_custom["unallocated_hours"] == 12.0

    # Verify reconciliation with Excel and CSV reports for Nov 2026
    gen = client.post("/api/v1/reports/generate", headers=planner_h, json={"planning_year": 2026, "planning_month": 11, "trigger_reason": "test_reconcile"})
    assert gen.status_code == 200
    xlsx = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=XLSX", headers=planner_h)
    assert xlsx.status_code == 200
    wb = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert "Monthly Planning" in wb.sheetnames
    csv_util = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=CSV_UTILIZATION", headers=planner_h)
    rows = list(csv.reader(csv_util.content.decode("utf-8-sig").splitlines()))
    m1_csv = next(r for r in rows if r[0] == "M1")
    assert m1_csv[4] == "550.00"  # Nov 2026: 25 working days * 22h = 550h
    assert m1_csv[5] == "22.00"   # Allocated 22h in Nov
    m5_csv = next(r for r in rows if r[0] == "M5")
    assert m5_csv[4] == "400.00"  # Nov 2026: 25 working days * 16h = 400h
    m6_csv = next(r for r in rows if r[0] == "M6")
    assert m6_csv[8] == "N/A"     # Zero capacity safe handling


def test_new_job_capacity_checker_and_urgent_alternative_suggestion(client):
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")

    m1 = _get_machine(client, admin_h, "M1")
    m2 = _get_machine(client, admin_h, "M2")

    # Fill M1 on 2026-11-18 and 2026-11-19 (22h each) so M2 is recommended over M1 for Finish machining!
    blocker = client.post(
        "/api/v1/jobs",
        headers=planner_h,
        json={"job_number": "BLK-1", "serial_number": "1", "tool_name": "Blocker", "required_hours": 60.0, "assigned_machine_id": m1["id"], "auto_schedule": False},
    ).json()
    client.put("/api/v1/planning/allocations", headers=planner_h, json={"machine_id": m1["id"], "job_id": blocker["id"], "allocation_date": "2026-11-18", "planned_hours": 22.0})
    client.put("/api/v1/planning/allocations", headers=planner_h, json={"machine_id": m1["id"], "job_id": blocker["id"], "allocation_date": "2026-11-19", "planned_hours": 22.0})

    # 1. Evaluate a new 30h Finish machining job (does NOT save without confirmation!)
    eval_resp = client.post(
        "/api/v1/capacity/checker/evaluate",
        headers=planner_h,
        json={
            "tool_name": "Checked Finish Die",
            "required_hours": 30.0,
            "setup_hours": 1.0,
            "required_specifications": "Finish",
            "earliest_start_date": "2026-11-18",
            "delivery_deadline": "2026-11-20",
            "priority": "HIGH",
        },
    )
    assert eval_resp.status_code == 200, eval_resp.text
    ev = eval_resp.json()
    assert ev["can_accept_within_deadline"] is True
    assert ev["compatible_machines_count"] == 2  # M1 & M2 are Finish machining
    assert ev["recommended_machine"]["machine_code"] == "M2"
    assert ev["recommended_machine"]["capacity_shortage_hours"] == 0.0

    # Verify job was NOT auto-created during evaluation
    jobs_before = client.get("/api/v1/jobs?search=Checked+Finish+Die", headers=planner_h).json()["items"]
    assert len(jobs_before) == 0

    # 2. Explicitly confirm & accept on M2
    cand_m2 = ev["recommended_machine"]
    acc_resp = client.post(
        "/api/v1/capacity/checker/accept",
        headers=planner_h,
        json={
            "job_number": "CHK-001",
            "tool_name": "Checked Finish Die",
            "required_hours": 30.0,
            "setup_hours": 1.0,
            "machine_id": cand_m2["machine_id"],
            "delivery_deadline": "2026-11-20",
            "priority": "HIGH",
            "allocations": [{"allocation_date": a["date"], "hours": a["hours"]} for a in cand_m2["proposed_allocations"]],
        },
    )
    assert acc_resp.status_code == 201, acc_resp.text
    assert acc_resp.json()["machine_code"] == "M2"

    # 3. Start Blocker on M1 and preview urgent insertion -> must suggest M2 as alternative compatible machine!
    client.post(f"/api/v1/jobs/{blocker['id']}/start", headers=op_h, json={"machine_id": m1["id"]})
    urg_prev = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=planner_h,
        json={
            "machine_id": m1["id"],
            "tool_name": "Urgent Finish Check",
            "required_hours": 4.0,
            "setup_hours": 0.5,
            "reason": "Urgent check",
            "safe_stop_confirmed": True,
            "preview_only": True,
        },
    ).json()
    rp = urg_prev["reschedule_preview"]
    assert rp["additional_capacity_required_hours"] == 4.5
    assert len(rp["date_wise_impact"]) == 7
    alt_codes = [a["machine_code"] for a in rp["alternative_compatible_machines"]]
    assert "M2" in alt_codes

    # 4. Shared unauthenticated access can read capacity dashboard, utilization, and schedule via checker
    assert client.get("/api/v1/capacity/dashboard").status_code == 200
    assert client.get("/api/v1/utilization?year=2026&month=11").status_code == 200
    assert client.post(
        "/api/v1/capacity/checker/accept",
        json={"tool_name": "Shared Access Tool", "required_hours": 5.0, "machine_id": m2["id"], "delivery_deadline": "2026-11-20"},
    ).status_code == 201
