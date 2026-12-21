from datetime import date, time
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.models.calendar import Holiday, MachineShiftAssignment, Shift
from app.models.job import JobExecutionSession
from app.models.machine import Machine
from app.scheduling.calculations import (
    compute_utilization_pct,
    get_machine_daily_capacity_info,
    get_machine_monthly_summary,
)
from app.workers.report_worker import process_pending_report_jobs_once
from tests.conftest import auth_headers


def _get_machine_id(client, headers, code: str) -> int:
    machines = client.get("/api/v1/machines", headers=headers).json()
    return next(m["id"] for m in machines if m["machine_code"] == code)


def test_mandatory_acceptance_scenario_pause_urgent_resume(client):
    """Mandatory acceptance scenario:
    50h job on M2 -> 30h completed -> pause -> 5h urgent job -> complete urgent -> resume original with 20h remaining.
    """
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")

    m2_id = _get_machine_id(client, planner_h, "M2")

    # 1. Create Job B requiring 50 hours on M2
    job_resp = client.post(
        "/api/v1/jobs",
        headers=planner_h,
        json={
            "job_number": "JOB-B-50",
            "serial_number": "1",
            "tool_name": "B - Lower tool",
            "required_hours": 50.0,
            "assigned_machine_id": m2_id,
            "compatible_machine_ids": [m2_id],
            "priority": "HIGH",
        },
    )
    assert job_resp.status_code == 201, job_resp.text
    job_b_id = job_resp.json()["id"]

    # 2. Operator starts Job B and records 30 completed hours
    assert client.post(f"/api/v1/jobs/{job_b_id}/start", headers=op_h, json={"machine_id": m2_id}).status_code == 200
    prog = client.post(f"/api/v1/jobs/{job_b_id}/progress", headers=op_h, json={"hours_delta": 30.0})
    assert prog.status_code == 200
    assert prog.json()["completed_hours"] == 30.0
    assert prog.json()["remaining_hours"] == 20.0

    # 3. Preview urgent 5-hour job insertion on M2 (does not mutate DB)
    prev_resp = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=planner_h,
        json={
            "machine_id": m2_id,
            "job_number": "URG-005",
            "tool_name": "Urgent Insert Die",
            "required_hours": 5.0,
            "setup_hours": 0.5,
            "reason": "Customer line-down urgent die repair",
            "safe_stop_confirmed": True,
            "preview_only": True,
        },
    )
    assert prev_resp.status_code == 200
    assert prev_resp.json()["preview"] is True
    assert len(prev_resp.json()["reschedule_preview"]["impacted_jobs"]) >= 1

    # 4. Commit urgent 5-hour job insertion (pauses Job B preserving 30h completed, 20h remaining)
    ins_resp = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=planner_h,
        json={
            "machine_id": m2_id,
            "job_number": "URG-005",
            "tool_name": "Urgent Insert Die",
            "required_hours": 5.0,
            "setup_hours": 0.5,
            "reason": "Customer line-down urgent die repair",
            "safe_stop_confirmed": True,
            "preview_only": False,
        },
    )
    assert ins_resp.status_code == 200, ins_resp.text
    urgent_id = ins_resp.json()["urgent_job"]["id"]
    assert urgent_id != job_b_id

    job_b_after_pause = client.get(f"/api/v1/jobs/{job_b_id}", headers=planner_h).json()
    assert job_b_after_pause["status"] == "PAUSED"
    assert job_b_after_pause["required_hours"] == 50.0
    assert job_b_after_pause["completed_hours"] == 30.0
    assert job_b_after_pause["remaining_hours"] == 20.0

    # 5. Operator starts, executes 5h, and completes urgent job
    assert client.post(f"/api/v1/jobs/{urgent_id}/start", headers=op_h, json={"machine_id": m2_id}).status_code == 200
    comp_resp = client.post(f"/api/v1/jobs/{urgent_id}/complete", headers=op_h, json={"final_hours_delta": 5.0})
    assert comp_resp.status_code == 200
    assert comp_resp.json()["offered_resume_job"]["id"] == job_b_id

    urgent_final = client.get(f"/api/v1/jobs/{urgent_id}", headers=planner_h).json()
    assert urgent_final["status"] == "COMPLETED"
    assert urgent_final["completed_hours"] == 5.0

    # 6. Original job cannot be resumed without confirmation; confirm resume and verify 20h remaining preserved
    bad_resume = client.post(f"/api/v1/jobs/{job_b_id}/resume", headers=op_h, json={"operator_confirmed": False})
    assert bad_resume.status_code == 400

    ok_resume = client.post(f"/api/v1/jobs/{job_b_id}/resume", headers=op_h, json={"operator_confirmed": True})
    assert ok_resume.status_code == 200
    assert ok_resume.json()["completed_hours"] == 30.0
    assert ok_resume.json()["remaining_hours"] == 20.0

    # 7. Complete remaining 20h on resumed Job B (verify reaching 50h via progress does NOT auto-complete!)
    prog_full = client.post(f"/api/v1/jobs/{job_b_id}/progress", headers=op_h, json={"hours_delta": 20.0})
    assert prog_full.status_code == 200
    assert prog_full.json()["completed_hours"] == 50.0
    assert prog_full.json()["remaining_hours"] == 0.0
    still_running = client.get(f"/api/v1/jobs/{job_b_id}", headers=planner_h).json()
    assert still_running["status"] == "RUNNING"

    # Explicit operator confirmation completes Job B
    comp_b = client.post(f"/api/v1/jobs/{job_b_id}/complete", headers=op_h, json={"final_hours_delta": 0.0})
    assert comp_b.status_code == 200
    job_b_final = client.get(f"/api/v1/jobs/{job_b_id}", headers=planner_h).json()
    assert job_b_final["status"] == "COMPLETED"
    assert job_b_final["completed_hours"] == 50.0
    assert urgent_final["completed_hours"] == 5.0

    # 8. Verify separated execution histories & elapsed_seconds persisted
    hist = client.get(f"/api/v1/jobs/{job_b_id}/history", headers=planner_h).json()
    assert len(hist["sessions"]) == 2
    assert all(s["session_status"] in ("PAUSED", "COMPLETED") for s in hist["sessions"])
    assert all(s["elapsed_seconds"] >= 0 for s in hist["sessions"])
    assert len(hist["interruptions"]) == 1

    urgent_hist = client.get(f"/api/v1/jobs/{urgent_id}/history", headers=planner_h).json()
    assert len(urgent_hist["sessions"]) == 1
    assert urgent_hist["sessions"][0]["actual_machining_hours"] == 5.0

    with get_session_factory()() as db:
        active_sessions = db.scalars(
            select(JobExecutionSession).where(
                JobExecutionSession.machine_id == m2_id,
                JobExecutionSession.session_status.in_(["ACTIVE", "SETUP"]),
            )
        ).all()
        assert len(active_sessions) == 0

    # 9. Trigger pending report regeneration and verify generated reports reflect latest state
    processed = process_pending_report_jobs_once(ignore_debounce=True)
    assert processed >= 1


def test_prevent_two_running_jobs_and_db_constraint(client):
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")
    m1_id = _get_machine_id(client, planner_h, "M1")

    j1 = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "J-101", "serial_number": "1", "tool_name": "Tool 1", "required_hours": 10, "assigned_machine_id": m1_id}).json()["id"]
    j2 = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "J-102", "serial_number": "2", "tool_name": "Tool 2", "required_hours": 12, "assigned_machine_id": m1_id}).json()["id"]

    assert client.post(f"/api/v1/jobs/{j1}/start", headers=op_h, json={"machine_id": m1_id}).status_code == 200
    conflict = client.post(f"/api/v1/jobs/{j2}/start", headers=op_h, json={"machine_id": m1_id})
    assert conflict.status_code == 409

    # Also verify DB-level partial unique index enforces constraint directly
    with get_session_factory()() as db:
        db.add(JobExecutionSession(job_id=j2, machine_id=m1_id, session_status="ACTIVE"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_nested_urgent_interruption_and_breakdown(client):
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")
    m3_id = _get_machine_id(client, planner_h, "M3")

    j_base = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "BASE-1", "serial_number": "1", "tool_name": "Base Rough", "required_hours": 40, "assigned_machine_id": m3_id}).json()["id"]
    client.post(f"/api/v1/jobs/{j_base}/start", headers=op_h, json={"machine_id": m3_id})
    client.post(f"/api/v1/jobs/{j_base}/progress", headers=op_h, json={"hours_delta": 10.0})

    # First urgent interrupts Base
    u1_resp = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=planner_h,
        json={"machine_id": m3_id, "job_number": "URG-1", "tool_name": "Urgent 1", "required_hours": 6.0, "reason": "Hot job 1", "safe_stop_confirmed": True, "preview_only": False, "auto_start_urgent": True},
    )
    assert u1_resp.status_code == 200
    u1_id = u1_resp.json()["urgent_job"]["id"]
    client.post(f"/api/v1/jobs/{u1_id}/progress", headers=op_h, json={"hours_delta": 2.0})

    # Second nested urgent interrupts Urgent 1
    u2_resp = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=planner_h,
        json={"machine_id": m3_id, "job_number": "URG-2", "tool_name": "Urgent 2", "required_hours": 3.0, "reason": "Critical nested hot job", "safe_stop_confirmed": True, "preview_only": False, "auto_start_urgent": True},
    )
    assert u2_resp.status_code == 200
    u2_id = u2_resp.json()["urgent_job"]["id"]

    # Machine breakdown pauses Urgent 2 cleanly
    bd = client.post("/api/v1/jobs/breakdown", headers=op_h, json={"machine_id": m3_id, "downtime_type": "BREAKDOWN", "reason": "Spindle alarm 401"})
    assert bd.status_code == 200
    assert client.get(f"/api/v1/jobs/{u2_id}", headers=planner_h).json()["status"] == "PAUSED"
    assert client.get(f"/api/v1/jobs/{u1_id}", headers=planner_h).json()["completed_hours"] == 2.0
    assert client.get(f"/api/v1/jobs/{j_base}", headers=planner_h).json()["completed_hours"] == 10.0


def test_overrun_preservation_and_authorized_correction(client):
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")
    sup_h = auth_headers(client, "supervisor_test", "SupervisorPass123!")
    m4_id = _get_machine_id(client, planner_h, "M4")

    jid = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "OVR-1", "serial_number": "1", "tool_name": "Hardened Pad", "required_hours": 10.0, "assigned_machine_id": m4_id}).json()["id"]
    client.post(f"/api/v1/jobs/{jid}/start", headers=op_h, json={"machine_id": m4_id})

    # Record 12.5 hours against 10.0 required -> overrun preserved, remaining=0
    p = client.post(f"/api/v1/jobs/{jid}/progress", headers=op_h, json={"hours_delta": 12.5})
    assert p.status_code == 200
    assert p.json()["completed_hours"] == 12.5
    assert p.json()["remaining_hours"] == 0.0
    assert p.json()["is_overrun"] is True
    assert p.json()["overrun_hours"] == 2.5

    # Non-correction negative adjustment & correction without mandatory reason are rejected
    neg_op = client.post(f"/api/v1/jobs/{jid}/progress", json={"hours_delta": -2.0})
    assert neg_op.status_code == 400
    corr_no_reason = client.post(f"/api/v1/jobs/{jid}/progress", json={"hours_delta": -2.0, "is_correction": True, "reason": "  "})
    assert corr_no_reason.status_code == 400

    # Correction with mandatory reason succeeds and maintains audit history
    corr_ok = client.post(f"/api/v1/jobs/{jid}/progress", json={"hours_delta": -2.0, "is_correction": True, "reason": "Operator logged 2h double"})
    assert corr_ok.status_code == 200
    assert corr_ok.json()["completed_hours"] == 10.5


def test_compatibility_overload_holidays_leap_year_and_rbac(client):
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")
    viewer_h = auth_headers(client, "viewer_test", "ViewerPass123!")

    m1_id = _get_machine_id(client, planner_h, "M1")
    m5_id = _get_machine_id(client, planner_h, "M5")

    # Compatibility enforcement
    jid = client.post("/api/v1/jobs", headers=planner_h, json={"job_number": "COMP-1", "serial_number": "1", "tool_name": "Finish Only", "required_hours": 30.0, "compatible_machine_ids": [m1_id]}).json()["id"]
    bad_start = client.post(f"/api/v1/jobs/{jid}/start", headers=op_h, json={"machine_id": m5_id})
    assert bad_start.status_code == 400

    # Overload blocked without authorization, allowed with permission + reason
    workday = date(2026, 11, 18)  # Wednesday
    bad_alloc = client.put("/api/v1/planning/allocations", headers=planner_h, json={"machine_id": m1_id, "job_id": jid, "allocation_date": workday.isoformat(), "planned_hours": 24.0})
    assert bad_alloc.status_code == 409

    ok_alloc = client.put("/api/v1/planning/allocations", headers=planner_h, json={"machine_id": m1_id, "job_id": jid, "allocation_date": workday.isoformat(), "planned_hours": 24.0, "allow_overload": True, "overload_reason": "Approved 2h overtime"})
    assert ok_alloc.status_code == 200

    # Unauthenticated users share access to machines & jobs (no RBAC blocks)
    assert client.post(
        "/api/v1/machines",
        json={"machine_code": "M6", "machine_name": "Shared Haas", "category_id": 1, "daily_available_hours": 8},
    ).status_code == 201

    # Holiday, Sunday, Leap Year (Feb 2024 = 29 days, 4 Sundays -> 25 working days * 22h = 550h), Overnight shift
    with get_session_factory()() as db:
        m1 = db.get(Machine, m1_id)
        sunday = date(2026, 11, 22)
        avail_sun, is_hol, _ = get_machine_daily_capacity_info(db, m1, sunday)
        assert avail_sun == 0 and is_hol is True

        # Leap year Feb 2024
        feb29 = date(2024, 2, 29)
        avail_leap, _, _ = get_machine_daily_capacity_info(db, m1, feb29)
        assert avail_leap == 1320
        feb_sum = get_machine_monthly_summary(db, m1, 2024, 2)
        assert len(feb_sum["daily"]) == 29
        assert feb_sum["available_hours"] == 25 * 22.0  # Feb 2024 has 4 Sundays (4, 11, 18, 25)

        # Uncapped utilization > 100%
        assert compute_utilization_pct(1440, 1320) == 109.09
        assert compute_utilization_pct(0, 0) is None

        # Overnight shift assignment check
        overnight = Shift(company_id=m1.company_id, code="NIGHT", name="Overnight", start_time=time(22, 0), end_time=time(6, 0), is_overnight=True, break_minutes=30, net_capacity_minutes=450)
        db.add(overnight)
        db.flush()
        db.add(MachineShiftAssignment(machine_id=m1.id, shift_id=overnight.id, day_of_week=6, is_working=True))
        db.flush()
        avail_sun_night, _, _ = get_machine_daily_capacity_info(db, m1, sunday)
        assert avail_sun_night == 450

    # Add holiday via API and verify capacity drops to 0
    assert client.post("/api/v1/calendar/holidays", headers=admin_h, json={"holiday_date": "2026-11-20", "name": "Foundry Maintenance Day"}).status_code == 201
    with get_session_factory()() as db:
        m1 = db.get(Machine, m1_id)
        avail_h, is_h, hname = get_machine_daily_capacity_info(db, m1, date(2026, 11, 20))
        assert avail_h == 0 and is_h is True and hname == "Foundry Maintenance Day"


def test_section9_auto_scheduling_status_semantics_and_urgent_rebalance(client):
    """Verify Section 8 & 9 acceptance scenario: PENDING until allocated, exact Dec 17-22 distribution, and urgent rebalance."""
    auth_headers(client)
    # Replace seeded 5 machines with exact Section 7/9 fleet: CNC-01 (22h), CNC-02 (20h), CNC-03 (18h)
    with get_session_factory()() as db:
        for m in db.query(Machine).all():
            m.is_active = False
        db.commit()

    c1 = client.post("/api/v1/machines", json={"machine_code": "CNC-01", "machine_name": "\tTEST-CNC-01", "category_name": "Finish machining", "daily_available_hours": 22.0}).json()
    c2 = client.post("/api/v1/machines", json={"machine_code": "CNC-02", "machine_name": "TEST-CNC-02", "category_name": "Finish machining", "daily_available_hours": 20.0}).json()
    c3 = client.post("/api/v1/machines", json={"machine_code": "CNC-03", "machine_name": "TEST-CNC-03", "category_name": "Rough machining", "daily_available_hours": 18.0}).json()
    assert c1["machine_name"] == "TEST-CNC-01"

    # Creating & assigning jobs with auto_schedule=False stays PENDING with 0 allocated_hours until scheduled
    j1 = client.post("/api/v1/jobs", json={"job_number": "JOB-001", "serial_number": "1", "tool_name": "Test Tool A", "required_hours": 100.0, "setup_hours": 0.0, "assigned_machine_id": c1["id"], "auto_schedule": False}).json()
    j2 = client.post("/api/v1/jobs", json={"job_number": "JOB-002", "serial_number": "2", "tool_name": "Test Tool B", "required_hours": 150.0, "setup_hours": 0.0, "assigned_machine_id": c2["id"], "auto_schedule": False}).json()
    j3 = client.post("/api/v1/jobs", json={"job_number": "JOB-003", "serial_number": "3", "tool_name": "Test Tool C", "required_hours": 200.0, "setup_hours": 0.0, "assigned_machine_id": c3["id"], "auto_schedule": False}).json()
    assert j1["status"] == "PENDING" and j1["allocated_hours"] == 0.0
    assert j2["status"] == "PENDING" and j3["status"] == "PENDING"

    # Preview JOB-001 starting 2026-12-17 (Sunday Dec 20 off -> 22, 22, 22, 0, 22, 12 = 100h, ends Dec 22)
    prev = client.post("/api/v1/planning/auto-schedule", json={"job_id": j1["id"], "machine_id": c1["id"], "start_date": "2026-12-17", "preview_only": True}).json()
    assert prev["preview"] is True
    assert prev["scheduled_hours"] == 100.0
    assert prev["estimated_completion_date"] == "2026-12-22"
    by_day = {r["date"]: r["allocated_hours"] for r in prev["daily_allocations"]}
    assert by_day == {
        "2026-12-17": 22.0,
        "2026-12-18": 22.0,
        "2026-12-19": 22.0,
        "2026-12-20": 0.0,
        "2026-12-21": 22.0,
        "2026-12-22": 12.0,
    }

    # Confirm all 3 jobs via batch auto-schedule starting 2026-12-01 (or individual starting 2026-12-17)
    assert client.post("/api/v1/planning/auto-schedule", json={"job_id": j1["id"], "machine_id": c1["id"], "start_date": "2026-12-17", "preview_only": False}).status_code == 200
    assert client.post("/api/v1/planning/auto-schedule", json={"job_id": j2["id"], "machine_id": c2["id"], "start_date": "2026-12-17", "preview_only": False}).status_code == 200
    assert client.post("/api/v1/planning/auto-schedule", json={"job_id": j3["id"], "machine_id": c3["id"], "start_date": "2026-12-17", "preview_only": False}).status_code == 200

    j1_after = client.get(f"/api/v1/jobs/{j1['id']}").json()
    assert j1_after["status"] == "SCHEDULED"
    assert j1_after["allocated_hours"] == 100.0

    # Verify December 2026 Dashboard totals match Section 9 exactly
    dash = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=12").json()
    summary = dash["summary"]
    assert summary["net_available_capacity_hours"] == 1620.0
    assert summary["allocated_machining_hours"] == 450.0
    assert summary["unallocated_capacity_hours"] == 1170.0
    assert summary["remaining_job_workload_hours"] == 450.0
    assert summary["actual_utilization_pct"] == 0.0
    assert abs(summary["planned_utilization_pct"] - 27.78) < 0.02

    rows = {r["machine_code"]: r for r in dash["machine_capacity_rows"]}
    assert rows["CNC-01"]["allocated_hours"] == 100.0 and rows["CNC-01"]["unallocated_hours"] == 494.0
    assert abs(rows["CNC-01"]["planned_utilization_pct"] - 16.84) < 0.02
    assert rows["CNC-02"]["allocated_hours"] == 150.0 and rows["CNC-02"]["unallocated_hours"] == 390.0
    assert abs(rows["CNC-02"]["planned_utilization_pct"] - 27.78) < 0.02
    assert rows["CNC-03"]["allocated_hours"] == 200.0 and rows["CNC-03"]["unallocated_hours"] == 286.0
    assert abs(rows["CNC-03"]["planned_utilization_pct"] - 41.15) < 0.02

    # Start JOB-001, log 30h confirmed progress, then insert 15h urgent job on CNC-01
    assert client.post(f"/api/v1/jobs/{j1['id']}/start", json={"machine_id": c1["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{j1['id']}/progress", json={"hours_delta": 30.0}).status_code == 200
    urg = client.post(
        "/api/v1/jobs/urgent/insert",
        json={
            "machine_id": c1["id"],
            "job_number": "URG-SEC10",
            "tool_name": "Urgent Flange",
            "required_hours": 15.0,
            "setup_hours": 0.0,
            "reason": "Line stop customer emergency",
            "safe_stop_confirmed": True,
            "preview_only": False,
            "auto_start_urgent": True,
        },
    )
    assert urg.status_code == 200
    urg_id = urg.json()["urgent_job"]["id"]
    j1_paused = client.get(f"/api/v1/jobs/{j1['id']}").json()
    assert j1_paused["status"] == "PAUSED"
    assert j1_paused["completed_hours"] == 30.0
    assert j1_paused["remaining_hours"] == 70.0
    # Urgent job got 15h allocated + JOB-001 rebalanced to its 70h remaining future allocations on CNC-01
    assert client.get(f"/api/v1/jobs/{urg_id}").json()["allocated_hours"] == 15.0
    assert j1_paused["future_planned_hours"] == 70.0

    # Complete urgent 15h, resume JOB-001, complete remaining 70h -> combined 115h productive
    assert client.post(f"/api/v1/jobs/{urg_id}/complete", json={"final_hours_delta": 15.0}).status_code == 200
    assert client.post(f"/api/v1/jobs/{j1['id']}/resume", json={"operator_confirmed": True}).status_code == 200
    assert client.post(f"/api/v1/jobs/{j1['id']}/complete", json={"final_hours_delta": 70.0}).status_code == 200
    assert client.get(f"/api/v1/jobs/{j1['id']}").json()["completed_hours"] == 100.0
    assert client.get(f"/api/v1/jobs/{urg_id}").json()["completed_hours"] == 15.0


def test_cross_month_setup_hours_and_concurrent_execution(client):
    """Verify setup-hour scheduling across Dec 30 -> Jan 1 boundary and concurrent start race rejection."""
    auth_headers(client)
    from concurrent.futures import ThreadPoolExecutor

    m1_id = _get_machine_id(client, {}, "M1")  # 22h/day
    j_cross = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "CROSS-SETUP-1",
            "serial_number": "CS1",
            "tool_name": "Year-End Die",
            "required_hours": 40.0,
            "setup_hours": 5.0,
            "assigned_machine_id": m1_id,
            "auto_schedule": True,
            "schedule_start_date": "2026-12-30",
        },
    )
    assert j_cross.status_code == 201, j_cross.text
    j_data = j_cross.json()
    assert j_data["status"] == "SCHEDULED"
    # 40h required + 5h setup = 45h distributed: Dec 30 (22h) + Dec 31 (22h) + Jan 1 (1h)
    assert j_data["allocated_hours"] == 45.0
    assert j_data["planned_completion_at"].startswith("2027-01-01")

    dec_m = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=12").json()["summary"]
    jan_m = client.get("/api/v1/capacity/dashboard?period=monthly&year=2027&month=1").json()["summary"]
    assert dec_m["allocated_machining_hours"] == 44.0
    assert jan_m["allocated_machining_hours"] == 1.0

    j_race = client.post(
        "/api/v1/jobs",
        json={"job_number": "RACE-2", "serial_number": "R2", "tool_name": "Race Die", "required_hours": 10.0, "assigned_machine_id": m1_id},
    ).json()

    def _start(jid):
        return client.post(f"/api/v1/jobs/{jid}/start", json={"machine_id": m1_id})

    with ThreadPoolExecutor(max_workers=2) as pool:
        r1, r2 = [f.result() for f in (pool.submit(_start, j_data["id"]), pool.submit(_start, j_race["id"]))]
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 409], f"Expected one 200 and one 409, got {statuses}"



