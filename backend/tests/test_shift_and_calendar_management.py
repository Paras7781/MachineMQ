from tests.conftest import auth_headers
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.models.job import DailyMachineAllocation


def _today() -> date:
    return datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()


def _next_monday(start: date) -> date:
    cur = start
    while cur.weekday() != 0:
        cur += timedelta(days=1)
    return cur


def _get_machine(client, code: str) -> dict:
    return next(m for m in client.get("/api/v1/machines").json() if m["machine_code"] == code)


def test_shift_validation_ampm_overnight_auto_net_hours_and_overlaps(client):
    auth_headers(client)
    m1 = _get_machine(client, "M1")

    # 1. Identical start/end -> 400
    bad_same = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "SAME", "name": "Same Time", "start_time": "08:00", "end_time": "08:00", "is_overnight": False, "break_minutes": 0},
    )
    assert bad_same.status_code == 400

    # 2. End < start without overnight (AM/PM mistake) -> 400
    bad_ampm = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "AMPM", "name": "AM/PM Mistake", "start_time": "16:00", "end_time": "08:00", "is_overnight": False, "break_minutes": 0},
    )
    assert bad_ampm.status_code == 400

    # 3. End > start WITH overnight checked -> 400
    bad_night = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "BADN", "name": "Invalid Overnight", "start_time": "08:00", "end_time": "16:00", "is_overnight": True, "break_minutes": 0},
    )
    assert bad_night.status_code == 400

    # 4. Break >= gross duration -> 400
    bad_brk = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "BRK", "name": "Break Too Long", "start_time": "08:00", "end_time": "10:00", "is_overnight": False, "break_minutes": 120},
    )
    assert bad_brk.status_code == 400

    # 5. Valid Day shift (08:00-18:00, 60m break -> auto 9.0h net) & Overnight Night shift (22:00-06:00, 30m break -> auto 7.5h net)
    day_s = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "DAY-A", "name": "Day Shift A", "start_time": "08:00", "end_time": "18:00", "is_overnight": False, "break_minutes": 60},
    )
    assert day_s.status_code == 201, day_s.text
    assert day_s.json()["net_capacity_hours"] == 9.0

    night_s = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "NGT-B", "name": "Night Shift B", "start_time": "22:00", "end_time": "06:00", "is_overnight": True, "break_minutes": 30},
    )
    assert night_s.status_code == 201, night_s.text
    assert night_s.json()["net_capacity_hours"] == 7.5

    overlap_s = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "OVL-C", "name": "Overlap Shift", "start_time": "14:00", "end_time": "21:00", "is_overnight": False, "break_minutes": 0},
    ).json()

    # Assign DAY-A on Monday (0) and NGT-B on Monday (0) -> valid (08-18 and 22-06 do not overlap!)
    assert client.post("/api/v1/calendar/machine-shifts", json={"machine_id": m1["id"], "shift_id": day_s.json()["id"], "day_of_week": 0, "is_working": True}).status_code == 200
    assert client.post("/api/v1/calendar/machine-shifts", json={"machine_id": m1["id"], "shift_id": night_s.json()["id"], "day_of_week": 0, "is_working": True}).status_code == 200

    # Assigning OVL-C (14:00-21:00) on Monday -> 409 Conflict!
    ovl_resp = client.post("/api/v1/calendar/machine-shifts", json={"machine_id": m1["id"], "shift_id": overlap_s["id"], "day_of_week": 0, "is_working": True})
    assert ovl_resp.status_code == 409

    # Cross-midnight tail check: Monday NGT-B ends Tue 06:00 -> Tuesday 04:00-12:00 conflicts with 409!
    early_tue = client.post(
        "/api/v1/calendar/shifts",
        json={"code": "EARLY", "name": "Early Shift", "start_time": "04:00", "end_time": "12:00", "is_overnight": False, "break_minutes": 0},
    ).json()
    tail_ovl = client.post("/api/v1/calendar/machine-shifts", json={"machine_id": m1["id"], "shift_id": early_tue["id"], "day_of_week": 1, "is_working": True})
    assert tail_ovl.status_code == 409

    # Editing DAY-A to 23:00 would overlap NGT-B (22:00-06:00) on Monday -> 409!
    bad_edit = client.patch(f"/api/v1/calendar/shifts/{day_s.json()['id']}", json={"end_time": "23:00"})
    assert bad_edit.status_code == 409


def test_shift_edit_delete_reassignment_recalculates_capacity_planning_reports_and_preserves_history(client):
    auth_headers(client)
    today = _today()
    # Pick the next working day (Mon..Sat) after today so 100h remaining at 22h/day always covers it regardless of weekday
    mon = today + timedelta(days=1)
    if mon.weekday() == 6:  # Sunday is non-working
        mon += timedelta(days=1)
    yesterday = today - timedelta(days=1)
    m1 = _get_machine(client, "M1")  # default 22h/d

    # Create job with 20h historical actual progress (< today) + 100h remaining so it spans past target working day
    job = client.post(
        "/api/v1/jobs",
        json={"job_number": "SHF-J1", "serial_number": "1", "tool_name": "Shift Plan Tool", "required_hours": 120.0, "setup_hours": 0.0, "assigned_machine_id": m1["id"]},
    ).json()
    with get_session_factory()() as db:
        db.add(DailyMachineAllocation(machine_id=m1["id"], job_id=job["id"], allocation_date=yesterday, planned_minutes=20 * 60, is_locked=False, overload_approved=False, created_by_id=None))
        db.commit()
    assert client.post(f"/api/v1/jobs/{job['id']}/start", json={"machine_id": m1["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{job['id']}/progress", json={"hours_delta": 20.0}).status_code == 200

    # Create 10h shift (07:00-17:30, 30m break = 10h) and backup 8h shift (08:00-16:30, 30m break = 8h)
    s1 = client.post("/api/v1/calendar/shifts", json={"code": "S10", "name": "Ten Hour Shift", "start_time": "07:00", "end_time": "17:30", "is_overnight": False, "break_minutes": 30}).json()
    s2 = client.post("/api/v1/calendar/shifts", json={"code": "S8", "name": "Eight Hour Shift", "start_time": "08:00", "end_time": "16:30", "is_overnight": False, "break_minutes": 30}).json()
    assert s1["net_capacity_hours"] == 10.0

    # Assign S10 to M1 for target working day's weekday
    assign_res = client.post("/api/v1/calendar/machine-shifts", json={"machine_id": m1["id"], "shift_id": s1["id"], "day_of_week": mon.weekday(), "is_working": True})
    assert assign_res.status_code == 200

    # Verify M1 capacity on `mon` became 10.0h and job future allocation on `mon` capped at 10.0h
    mat1 = client.get(f"/api/v1/planning/monthly?year={mon.year}&month={mon.month}").json()
    assert mat1["allocations"][f"{job['id']}:{m1['id']}:{mon.isoformat()}"] == 10.0
    m1_mon_summary = next(r for r in mat1["daily_summaries"] if r["date"] == mon.isoformat() and r["machine_id"] == m1["id"])
    assert m1_mon_summary["available_hours"] == 10.0

    # Edit S10 -> break 90m (now 9.0h net) & code S9 -> recalculates M1 `mon` capacity to 9.0h AND future allocation to 9.0h!
    upd = client.patch(f"/api/v1/calendar/shifts/{s1['id']}", json={"code": "S9", "name": "Nine Hour Shift", "break_minutes": 90})
    assert upd.status_code == 200
    assert upd.json()["net_capacity_hours"] == 9.0

    mat2 = client.get(f"/api/v1/planning/monthly?year={mon.year}&month={mon.month}").json()
    assert mat2["allocations"][f"{job['id']}:{m1['id']}:{mon.isoformat()}"] == 9.0
    # Preserved historical 20h completed progress
    j_now = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert j_now["completed_hours"] == 20.0
    assert j_now["remaining_hours"] == 100.0

    # Delete S9 WITHOUT confirm=true -> 409 warning with dependency info
    no_conf = client.delete(f"/api/v1/calendar/shifts/{s1['id']}")
    assert no_conf.status_code == 409
    deps = client.get(f"/api/v1/calendar/shifts/{s1['id']}/dependencies").json()
    assert len(deps["affected_assignments"]) == 1
    assert deps["affected_assignments"][0]["machine_code"] == "M1"

    # Reassign S9 -> S8 during confirmed deletion -> M1 `mon` becomes 8.0h!
    reass_del = client.delete(f"/api/v1/calendar/shifts/{s1['id']}?confirm=true&action=reassign&replacement_shift_id={s2['id']}")
    assert reass_del.status_code == 200
    mat3 = client.get(f"/api/v1/planning/monthly?year={mon.year}&month={mon.month}").json()
    assert mat3["allocations"][f"{job['id']}:{m1['id']}:{mon.isoformat()}"] == 8.0

    # Reports regenerated cleanly in storage
    rep_status = client.get(f"/api/v1/reports/status?year={mon.year}&month={mon.month}").json()
    assert rep_status["queue_status"] in ("PENDING", "RUNNING", "SUCCESS") or len(rep_status["latest_reports"]) > 0


def test_crud_and_audit_logs_for_assignments_holidays_exceptions_and_maintenance(client):
    auth_headers(client)
    today = _today()
    mon = _next_monday(today)
    m2 = _get_machine(client, "M2")  # 22h

    shift = client.post("/api/v1/calendar/shifts", json={"code": "SH-CRUD", "name": "CRUD Shift", "start_time": "08:00", "end_time": "18:00", "is_overnight": False, "break_minutes": 0}).json()

    # 1. Machine shift assign -> edit -> delete
    ms = client.post("/api/v1/calendar/machine-shifts", json={"machine_id": m2["id"], "shift_id": shift["id"], "day_of_week": 0, "is_working": True}).json()
    ms_list = client.get("/api/v1/calendar/machine-shifts").json()
    assert len(ms_list) == 1
    assert client.patch(f"/api/v1/calendar/machine-shifts/{ms['id']}", json={"day_of_week": 1, "is_working": True}).status_code == 200
    assert client.delete(f"/api/v1/calendar/machine-shifts/{ms['id']}").status_code == 200
    assert client.get("/api/v1/calendar/machine-shifts").json() == []

    # 2. Holiday -> Special Working Day Edit -> Delete
    hol = client.post("/api/v1/calendar/holidays", json={"holiday_date": mon.isoformat(), "name": "Festival Day", "is_working_day": False}).json()
    assert client.patch(f"/api/v1/calendar/holidays/{hol['id']}", json={"name": "Special Shift Sunday", "is_working_day": True}).json()["is_working_day"] is True
    assert client.delete(f"/api/v1/calendar/holidays/{hol['id']}").status_code == 200

    # 3. Capacity Exception -> Edit -> Delete
    exc = client.post("/api/v1/calendar/exceptions", json={"machine_id": m2["id"], "exception_date": mon.isoformat(), "exception_type": "OVERTIME", "delta_minutes": 120, "reason": "Rush order"}).json()
    assert client.patch(f"/api/v1/calendar/exceptions/{exc['id']}", json={"exception_type": "REDUCED", "delta_minutes": -60, "reason": "Tool change"}).status_code == 200
    assert client.delete(f"/api/v1/calendar/exceptions/{exc['id']}").status_code == 200

    # 4. Planned Maintenance -> Edit -> Delete
    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    st = datetime.combine(mon, datetime.min.time(), tzinfo=tz) + timedelta(hours=8)
    dt = client.post("/api/v1/calendar/downtime", json={"machine_id": m2["id"], "downtime_type": "PLANNED_MAINTENANCE", "start_at": st.isoformat(), "end_at": (st + timedelta(hours=2)).isoformat(), "reason": "Monthly grease"}).json()
    upd_dt = client.patch(f"/api/v1/calendar/downtime/{dt['id']}", json={"end_at": (st + timedelta(hours=4)).isoformat(), "reason": "Extended PM"}).json()
    assert upd_dt["duration_hours"] == 4.0
    assert client.delete(f"/api/v1/calendar/downtime/{dt['id']}").status_code == 200

    # Verify all modifications and deletions recorded in Audit Logs!
    logs = client.get("/api/v1/audit-logs?page_size=100").json()
    actions = {item["action"] for item in logs}
    expected_actions = {
        "SHIFT_CREATE",
        "MACHINE_SHIFT_ASSIGN",
        "MACHINE_SHIFT_UPDATE",
        "MACHINE_SHIFT_DELETE",
        "HOLIDAY_CREATE",
        "HOLIDAY_UPDATE",
        "HOLIDAY_DELETE",
        "CAPACITY_EXCEPTION_CREATE",
        "CAPACITY_EXCEPTION_UPDATE",
        "CAPACITY_EXCEPTION_DELETE",
        "MACHINE_DOWNTIME_SCHEDULED",
        "MACHINE_DOWNTIME_UPDATE",
        "MACHINE_DOWNTIME_DELETE",
    }
    assert expected_actions.issubset(actions), f"Missing audit actions: {expected_actions - actions}"
