from tests.conftest import auth_headers
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.models.job import DailyMachineAllocation, JobExecutionSession
from app.scheduling import engine as sched_engine
from app.scheduling.calculations import get_machine_current_day_remaining_minutes


def _get_machine(client, code: str) -> dict:
    return next(m for m in client.get("/api/v1/machines").json() if m["machine_code"] == code)


def test_urgent_auto_resume_with_readiness_and_ready_queue_without_readiness(client):
    """
    Section 4 & 10B:
    - Normal job A (100h, 30h done) is paused automatically on urgent job U1 (20h) insertion.
    - Nested urgent job U2 (5h) pauses U1; U2 completion with physical_readiness_confirmed=False places U1 next in queue (awaiting_resume=True) while A stays blocked.
    - Completing U2 cannot resume A prematurely; completing U1 with physical_readiness_confirmed=True auto-resumes A with 70h remaining & 30h completed preserved, zero fake machining minutes added, and creates a new execution session + audit log.
    """
    auth_headers(client)
    m1 = _get_machine(client, "M1")

    job_a = client.post(
        "/api/v1/jobs",
        json={"job_number": "JOB-A100", "serial_number": "1", "tool_name": "Main Cavity", "required_hours": 100.0, "assigned_machine_id": m1["id"]},
    ).json()
    assert client.post(f"/api/v1/jobs/{job_a['id']}/start", json={"machine_id": m1["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{job_a['id']}/progress", json={"hours_delta": 30.0}).status_code == 200

    # Insert urgent U1 and start immediately
    u1_res = client.post(
        "/api/v1/jobs/urgent/insert",
        json={
            "machine_id": m1["id"],
            "job_number": "URG-B20",
            "tool_name": "Urgent Tool B",
            "required_hours": 20.0,
            "setup_hours": 0.0,
            "safe_stop_confirmed": True,
            "auto_start_urgent": True,
            "preview_only": False,
            "reason": "Customer emergency",
        },
    )
    assert u1_res.status_code == 200
    u1_id = u1_res.json()["urgent_job"]["id"]

    # Job A automatically paused with 30h done / 70h remaining preserved
    a_paused = client.get(f"/api/v1/jobs/{job_a['id']}").json()
    assert a_paused["status"] == "PAUSED"
    assert a_paused["completed_hours"] == 30.0
    assert a_paused["remaining_hours"] == 70.0

    # Insert nested urgent U2 on top of running U1
    u2_res = client.post(
        "/api/v1/jobs/urgent/insert",
        json={
            "machine_id": m1["id"],
            "job_number": "URG-C05",
            "tool_name": "Nested Urgent C",
            "required_hours": 5.0,
            "setup_hours": 0.0,
            "safe_stop_confirmed": True,
            "auto_start_urgent": True,
            "preview_only": False,
            "reason": "Nested urgent line stop",
        },
    )
    assert u2_res.status_code == 200
    u2_id = u2_res.json()["urgent_job"]["id"]

    # Complete U2 WITHOUT physical readiness -> U1 is queued #1 as PAUSED ready-to-resume (no fake session started), A remains blocked by U1
    comp_u2 = client.post(
        f"/api/v1/jobs/{u2_id}/complete",
        json={"final_hours_delta": 5.0, "physical_readiness_confirmed": False},
    )
    assert comp_u2.status_code == 200
    assert comp_u2.json()["auto_resumed"] is False
    assert comp_u2.json()["offered_resume_job"]["id"] == u1_id
    assert client.get(f"/api/v1/jobs/{u1_id}").json()["status"] == "PAUSED"

    q_after_u2 = client.get(f"/api/v1/machines/{m1['id']}/queue").json()["queue"]
    assert q_after_u2[0]["job_number"] == "URG-B20"
    assert client.post(f"/api/v1/jobs/{job_a['id']}/resume", json={"operator_confirmed": True}).status_code == 409

    # Resume U1, then complete U1 WITH physical_readiness_confirmed=True -> Job A auto-resumes!
    assert client.post(f"/api/v1/jobs/{u1_id}/resume", json={"operator_confirmed": True}).status_code == 200
    comp_u1 = client.post(
        f"/api/v1/jobs/{u1_id}/complete",
        json={"final_hours_delta": 20.0, "physical_readiness_confirmed": True},
    )
    assert comp_u1.status_code == 200
    c1_data = comp_u1.json()
    assert c1_data["auto_resumed"] is True
    assert c1_data["offered_resume_job"]["id"] == job_a["id"]
    assert c1_data["resumed_session_id"] is not None

    a_resumed = client.get(f"/api/v1/jobs/{job_a['id']}").json()
    assert a_resumed["status"] == "RUNNING"
    assert a_resumed["completed_hours"] == 30.0
    assert a_resumed["remaining_hours"] == 70.0

    # Independently paused job must NOT be auto-resumed when an unrelated urgent finishes
    m2 = _get_machine(client, "M2")
    ind_job = client.post(
        "/api/v1/jobs",
        json={"job_number": "IND-PAUSE", "serial_number": "2", "tool_name": "Independent Part", "required_hours": 40.0, "assigned_machine_id": m2["id"]},
    ).json()
    assert client.post(f"/api/v1/jobs/{ind_job['id']}/start", json={"machine_id": m2["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{ind_job['id']}/pause", json={"pause_reason": "Waiting tooling", "safe_stop_confirmed": True}).status_code == 200
    u_m2 = client.post(
        "/api/v1/jobs/urgent/insert",
        json={"machine_id": m2["id"], "job_number": "URG-M2", "tool_name": "M2 Urgent", "required_hours": 4.0, "setup_hours": 0.0, "safe_stop_confirmed": True, "auto_start_urgent": True, "preview_only": False, "reason": "Quick job"},
    ).json()["urgent_job"]["id"]
    comp_m2 = client.post(f"/api/v1/jobs/{u_m2}/complete", json={"final_hours_delta": 4.0, "physical_readiness_confirmed": True}).json()
    assert comp_m2["auto_resumed"] is False
    assert client.get(f"/api/v1/jobs/{ind_job['id']}").json()["status"] == "PAUSED"

    # Concurrent duplicate completion attempts: only 1 succeeds, no double-counted final_hours_delta
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: client.post(f"/api/v1/jobs/{job_a['id']}/complete", json={"final_hours_delta": 10.0}).status_code,
                [1, 2],
            )
        )
    assert results.count(200) == 1
    assert any(code in (400, 409) for code in results)
    assert client.get(f"/api/v1/jobs/{job_a['id']}").json()["completed_hours"] == 40.0

    # Verify JOB_AUTO_RESUME recorded in Audit Logs
    logs = client.get("/api/v1/audit-logs?page_size=100").json()
    assert any(l["action"] == "JOB_AUTO_RESUME" and str(job_a["id"]) == str(l["entity_id"]) for l in logs)


def _next_workdays(start: date, count: int) -> list[date]:
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() != 6:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def test_carry_forward_reconciliation_unallocated_hours_and_current_day_elapsed_shifts(client):
    """
    Section 6, 7 & 10D:
    - Simulate the exact live Future Plan discrepancy (100h req, 30h comp = 70h balance, 1.5h stranded yesterday -> 68.5h future planned, 1.5h unallocated).
    - Verify unallocated_hours = 1.5h and is_under_scheduled=True before reconciliation.
    - Trigger automatic reconciliation (rollover recovery) -> carries 1.5h forward so Future Planned Hours == 70.0h and Unallocated Hours == 0.0h, while yesterday's historical 1.5h allocation remains preserved!
    - Verify idempotency (second reconcile produces 0 changes).
    - Verify current-day remaining shift capacity (including overnight shift continuation) and job filter independence in planning summary rows.
    """
    auth_headers(client)
    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    yesterday = today - timedelta(days=1)
    while yesterday.weekday() == 6:
        yesterday -= timedelta(days=1)
    work_days = _next_workdays(today, 4)

    m1 = _get_machine(client, "M1")  # 22h/day

    j = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "D321-CARRY",
            "serial_number": "1",
            "tool_name": "Upper Die Carry",
            "required_hours": 100.0,
            "setup_hours": 2.0,
            "assigned_machine_id": m1["id"],
            "auto_schedule": False,
        },
    ).json()
    # Log 30h completed (so setup is consumed -> outstanding_setup = 0h, balance = 70h)
    assert client.post(f"/api/v1/jobs/{j['id']}/progress", json={"hours_delta": 30.0, "is_correction": True, "reason": "Prior work"}).status_code == 200

    # Replace allocations directly in DB so yesterday has 1.5h uncompleted and next 4 work_days have 68.5h
    with get_session_factory()() as db:
        db.query(DailyMachineAllocation).filter_by(job_id=j["id"]).delete()
        db.add_all(
            [
                DailyMachineAllocation(machine_id=m1["id"], job_id=j["id"], allocation_date=yesterday, planned_minutes=90, is_locked=False, overload_approved=False),
                DailyMachineAllocation(machine_id=m1["id"], job_id=j["id"], allocation_date=work_days[0], planned_minutes=22 * 60, is_locked=False, overload_approved=False),
                DailyMachineAllocation(machine_id=m1["id"], job_id=j["id"], allocation_date=work_days[1], planned_minutes=22 * 60, is_locked=False, overload_approved=False),
                DailyMachineAllocation(machine_id=m1["id"], job_id=j["id"], allocation_date=work_days[2], planned_minutes=22 * 60, is_locked=False, overload_approved=False),
                DailyMachineAllocation(machine_id=m1["id"], job_id=j["id"], allocation_date=work_days[3], planned_minutes=150, is_locked=False, overload_approved=False),
            ]
        )
        db.commit()

    # Check before reconciliation via Job Master API (doesn't run lazy reconcile)
    j_before = client.get(f"/api/v1/jobs/{j['id']}").json()
    assert j_before["remaining_hours"] == 70.0
    assert j_before["outstanding_setup_hours"] == 0.0
    assert j_before["future_planned_hours"] == 68.5
    assert j_before["unallocated_hours"] == 1.5
    assert j_before["is_under_scheduled"] is True

    # Run schedule reconciliation -> carries missed 1.5h forward cleanly!
    rec1 = client.post("/api/v1/planning/reconcile", json={"account_elapsed_today": False})
    assert rec1.status_code == 200
    assert rec1.json()["machines_reconciled"] >= 1

    j_after = client.get(f"/api/v1/jobs/{j['id']}").json()
    assert j_after["future_planned_hours"] == 70.0
    assert j_after["unallocated_hours"] == 0.0
    assert j_after["is_under_scheduled"] is False

    # Yesterday's historical record (1.5h) must remain intact
    with get_session_factory()() as db:
        y_alloc = db.query(DailyMachineAllocation).filter_by(job_id=j["id"], allocation_date=yesterday).one()
        assert y_alloc.planned_minutes == 90

    # Idempotency check: second reconcile sees 0 work needing change
    rec2 = client.post("/api/v1/planning/reconcile", json={"account_elapsed_today": False})
    assert rec2.status_code == 200
    assert rec2.json()["machines_reconciled"] == 0

    # Planning summary rows remain intact even when job search filter returns 0 jobs!
    filtered_mat = client.get(f"/api/v1/planning/monthly?year={work_days[0].year}&month={work_days[0].month}&search=NONEXISTENT_FILTER").json()
    assert filtered_mat["jobs"] == []
    m1_w0 = next(d for d in filtered_mat["daily_summaries"] if d["machine_id"] == m1["id"] and d["date"] == work_days[0].isoformat())
    assert m1_w0["planned_hours"] == 22.0

    # Verify shift & overnight current-day remaining capacity calculation
    day_s = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "ELAP-D", "name": "Day Shift 8-18", "start_time": "08:00", "end_time": "18:00", "is_overnight": False, "break_minutes": 60},
    ).json()
    night_s = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "ELAP-N", "name": "Night Shift 22-06", "start_time": "22:00", "end_time": "06:00", "is_overnight": True, "break_minutes": 0},
    ).json()
    # Assign Day shift on Friday (weekday=4, Dec 18 2026) and Night shift on Thursday (weekday=3, Dec 17 2026)
    assert client.post("/api/v1/calendar/machine-shifts", json={"machine_id": m1["id"], "shift_id": day_s["id"], "day_of_week": 4, "is_working": True}).status_code == 200
    assert client.post("/api/v1/calendar/machine-shifts", json={"machine_id": m1["id"], "shift_id": night_s["id"], "day_of_week": 3, "is_working": True}).status_code == 200

    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    with get_session_factory()() as db:
        m1_obj = db.get(sched_engine.Machine, m1["id"])
        # At 13:00 on Friday Dec 18 (half of 08:00-18:00 left -> 4.5h of 9h net remains; net cap=9h)
        rem_midday = get_machine_current_day_remaining_minutes(db, m1_obj, datetime(2026, 12, 18, 13, 0, tzinfo=tz), "Asia/Kolkata")
        assert rem_midday == 270  # 4.5h remaining!
        # At 02:00 on Friday Dec 18 -> still has 4h from Thu overnight tail + full 9h Day shift -> clamped to Fri net_minutes (9h = 540m)
        rem_early = get_machine_current_day_remaining_minutes(db, m1_obj, datetime(2026, 12, 18, 2, 0, tzinfo=tz), "Asia/Kolkata")
        assert rem_early == 540
