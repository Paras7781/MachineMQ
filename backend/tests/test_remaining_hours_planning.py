from tests.conftest import auth_headers
import csv
from datetime import date, datetime, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo

import openpyxl

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.models.job import DailyMachineAllocation
from app.scheduling.calculations import minutes_to_hours


def _today() -> date:
    return datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()


def _next_working_dates(start: date, count: int, holidays: set[date] | None = None) -> list[date]:
    hols = holidays or set()
    res: list[date] = []
    cur = start
    while len(res) < count:
        if cur.weekday() != 6 and cur not in hols:
            res.append(cur)
        cur += timedelta(days=1)
    return res


def _get_machine(client, code: str) -> dict:
    machines = client.get("/api/v1/machines").json()
    return next(m for m in machines if m["machine_code"] == code)


def _job_allocs_across_months(client, job_id: int, machine_id: int, dates: list[date]) -> dict[str, float]:
    ym_pairs = sorted({(d.year, d.month) for d in dates})
    merged: dict[str, float] = {}
    for y, m in ym_pairs:
        mat = client.get(f"/api/v1/planning/monthly?year={y}&month={m}").json()
        merged.update(mat["allocations"])
    out: dict[str, float] = {}
    for d in dates:
        key = f"{job_id}:{machine_id}:{d.isoformat()}"
        if key in merged:
            out[d.isoformat()] = merged[key]
    return out


def test_remaining_hours_100_req_30_comp_distributes_22_22_22_4_and_preserves_past(client):
    """Req 1, 2, 3, 5, 6: 100h req, 30h comp => 70h rem => 22, 22, 22, 4 while preserving historical (< today)."""
    auth_headers(client)
    today = _today()
    work_days = _next_working_dates(today, 5)
    yesterday = today - timedelta(days=1)
    if yesterday.weekday() == 6:
        yesterday -= timedelta(days=1)

    m1 = _get_machine(client, "M1")  # 22h/day
    j = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "REM-100",
            "serial_number": "1",
            "tool_name": "Remaining Dist Tool",
            "required_hours": 100.0,
            "setup_hours": 0.5,
            "assigned_machine_id": m1["id"],
        },
    ).json()

    # Initial creation auto-schedules 100.5h (remaining 100 + setup 0.5)
    assert j["status"] == "SCHEDULED"
    assert j["future_planned_hours"] == 100.5
    assert j["outstanding_setup_hours"] == 0.5

    # Seed a historical allocation (< today) directly in DB to verify preservation
    with get_session_factory()() as db:
        db.add(
            DailyMachineAllocation(
                machine_id=m1["id"],
                job_id=j["id"],
                allocation_date=yesterday,
                planned_minutes=22 * 60,
                is_locked=False,
                overload_approved=False,
                created_by_id=None,
            )
        )
        db.commit()

    # Start job and log 30h completed -> 70h remaining, 0h outstanding setup
    assert client.post(f"/api/v1/jobs/{j['id']}/start", json={"machine_id": m1["id"]}).status_code == 200
    prog = client.post(f"/api/v1/jobs/{j['id']}/progress", json={"hours_delta": 30.0})
    assert prog.status_code == 200

    j_after = client.get(f"/api/v1/jobs/{j['id']}").json()
    assert j_after["required_hours"] == 100.0
    assert j_after["completed_hours"] == 30.0
    assert j_after["remaining_hours"] == 70.0
    assert j_after["outstanding_setup_hours"] == 0.0
    assert j_after["future_planned_hours"] == 70.0

    # Verify exact 22, 22, 22, 4 distribution on next 4 working days
    dist = _job_allocs_across_months(client, j["id"], m1["id"], work_days[:4])
    expected = {
        work_days[0].isoformat(): 22.0,
        work_days[1].isoformat(): 22.0,
        work_days[2].isoformat(): 22.0,
        work_days[3].isoformat(): 4.0,
    }
    assert dist == expected

    # Verify historical record (< today) remained untouched!
    with get_session_factory()() as db:
        past_alloc = db.query(DailyMachineAllocation).filter_by(
            machine_id=m1["id"], job_id=j["id"], allocation_date=yesterday
        ).one()
        assert minutes_to_hours(past_alloc.planned_minutes) == 22.0


def test_urgent_20h_displaces_paused_70h_remaining_exact_20_plus_2_pattern(client):
    """Req 7 & 8: Urgent 20h + Original 70h remaining on 22h/d => Day1: 20+2, Day2..4: 22, Day5: 2."""
    auth_headers(client)
    today = _today()
    work_days = _next_working_dates(today, 6)
    m1 = _get_machine(client, "M1")  # 22h/day

    orig = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "ORIG-100",
            "serial_number": "1",
            "tool_name": "Original Part",
            "required_hours": 100.0,
            "setup_hours": 0.0,
            "assigned_machine_id": m1["id"],
        },
    ).json()
    assert client.post(f"/api/v1/jobs/{orig['id']}/start", json={"machine_id": m1["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{orig['id']}/progress", json={"hours_delta": 30.0}).status_code == 200

    # Insert urgent 20h job (setup 0h so exact Day1: 20+2 math matches Req 8)
    urg_resp = client.post(
        "/api/v1/jobs/urgent/insert",
        json={
            "job_number": "URG-20",
            "serial_number": "2",
            "tool_name": "Urgent Insert Part",
            "required_hours": 20.0,
            "setup_hours": 0.0,
            "machine_id": m1["id"],
            "reason": "Urgent die repair",
            "safe_stop_confirmed": True,
            "preview_only": False,
            "auto_start_urgent": False,
        },
    )
    assert urg_resp.status_code == 200, urg_resp.text
    urg_id = urg_resp.json()["urgent_job"]["id"]

    orig_after = client.get(f"/api/v1/jobs/{orig['id']}").json()
    assert orig_after["status"] == "PAUSED"
    assert orig_after["completed_hours"] == 30.0
    assert orig_after["remaining_hours"] == 70.0

    # Check exact day-by-day split: d0: urg=20 + orig=2, d1..d3: orig=22, d4: orig=2
    urg_dist = _job_allocs_across_months(client, urg_id, m1["id"], work_days[:5])
    orig_dist = _job_allocs_across_months(client, orig["id"], m1["id"], work_days[:5])
    assert urg_dist == {work_days[0].isoformat(): 20.0}
    assert orig_dist == {
        work_days[0].isoformat(): 2.0,
        work_days[1].isoformat(): 22.0,
        work_days[2].isoformat(): 22.0,
        work_days[3].isoformat(): 22.0,
        work_days[4].isoformat(): 2.0,
    }

    # Complete urgent job -> urgent future allocations cleared and original snaps back to [22, 22, 22, 4]
    assert client.post(f"/api/v1/jobs/{urg_id}/start", json={"machine_id": m1["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{urg_id}/complete", json={"final_hours_delta": 20.0}).status_code == 200
    urg_done = client.get(f"/api/v1/jobs/{urg_id}").json()
    assert urg_done["status"] == "COMPLETED"
    assert urg_done["future_planned_hours"] == 0.0

    orig_snapped = _job_allocs_across_months(client, orig["id"], m1["id"], work_days[:5])
    assert orig_snapped == {
        work_days[0].isoformat(): 22.0,
        work_days[1].isoformat(): 22.0,
        work_days[2].isoformat(): 22.0,
        work_days[3].isoformat(): 4.0,
    }


def test_overrun_50_req_66_comp_paused_job_workflow(client):
    """Req 9: Required 50h, Completed 66h => 0h rem, 16h overrun, 0h future plan, direct PAUSED completion."""
    auth_headers(client)
    today = _today()
    work_days = _next_working_dates(today, 3)
    m2 = _get_machine(client, "M2")

    job = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "OVR-66",
            "serial_number": "1",
            "tool_name": "Overrun Mold",
            "required_hours": 50.0,
            "setup_hours": 0.5,
            "assigned_machine_id": m2["id"],
        },
    ).json()

    assert client.post(f"/api/v1/jobs/{job['id']}/start", json={"machine_id": m2["id"]}).status_code == 200
    assert client.post(
        f"/api/v1/jobs/{job['id']}/pause",
        json={"pause_reason": "Extra hand finishing", "safe_stop_confirmed": True, "hours_completed_delta": 66.0},
    ).status_code == 200

    ovr = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert ovr["status"] == "PAUSED"
    assert ovr["required_hours"] == 50.0
    assert ovr["completed_hours"] == 66.0
    assert ovr["remaining_hours"] == 0.0
    assert ovr["overrun_hours"] == 16.0
    assert ovr["is_overrun"] is True
    assert ovr["future_planned_hours"] == 0.0
    assert _job_allocs_across_months(client, job["id"], m2["id"], work_days) == {}

    # Reject manual future allocation for 0h remaining job
    bad_alloc = client.put(
        "/api/v1/planning/allocations",
        json={"machine_id": m2["id"], "job_id": job["id"], "allocation_date": work_days[0].isoformat(), "planned_hours": 4.0},
    )
    assert bad_alloc.status_code == 400

    # Complete directly from PAUSED preserving 66h actual + 16h overrun
    comp = client.post(f"/api/v1/jobs/{job['id']}/complete", json={"final_hours_delta": 0.0})
    assert comp.status_code == 200
    done = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert done["status"] == "COMPLETED"
    assert done["completed_hours"] == 66.0
    assert done["overrun_hours"] == 16.0


def test_rebalance_on_capacity_holidays_downtime_and_required_hours_edits(client):
    """Req 4 & 14: Machine hours, holidays, overlapping downtime, required hours edit, and job cancel."""
    auth_headers(client)
    today = _today()
    work_days = _next_working_dates(today, 6)
    m3 = _get_machine(client, "M3")  # 22h/day initially

    job = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "DYN-TRIG",
            "serial_number": "1",
            "tool_name": "Dynamic Trigger Plate",
            "required_hours": 44.0,
            "setup_hours": 0.0,
            "assigned_machine_id": m3["id"],
        },
    ).json()
    assert _job_allocs_across_months(client, job["id"], m3["id"], work_days[:3]) == {
        work_days[0].isoformat(): 22.0,
        work_days[1].isoformat(): 22.0,
    }

    # 1. Edit required hours UP to 55h -> [22, 22, 11]
    assert client.patch(f"/api/v1/jobs/{job['id']}", json={"required_hours": 55.0}).status_code == 200
    assert _job_allocs_across_months(client, job["id"], m3["id"], work_days[:3]) == {
        work_days[0].isoformat(): 22.0,
        work_days[1].isoformat(): 22.0,
        work_days[2].isoformat(): 11.0,
    }

    # 2. Change machine daily capacity 22h -> 11h -> redistributes into 5 days of 11h!
    assert client.patch(f"/api/v1/machines/{m3['id']}", json={"daily_available_hours": 11.0}).status_code == 200
    assert _job_allocs_across_months(client, job["id"], m3["id"], work_days[:5]) == {
        d.isoformat(): 11.0 for d in work_days[:5]
    }

    # 3. Restore capacity to 22h and add Holiday on work_days[1] -> skips work_days[1]!
    assert client.patch(f"/api/v1/machines/{m3['id']}", json={"daily_available_hours": 22.0}).status_code == 200
    hol = client.post(
        "/api/v1/calendar/holidays",
        json={"holiday_date": work_days[1].isoformat(), "name": "Plant Shutdown", "holiday_type": "COMPANY_HOLIDAY"},
    )
    assert hol.status_code == 201
    hol_id = hol.json()["id"]
    assert _job_allocs_across_months(client, job["id"], m3["id"], work_days[:4]) == {
        work_days[0].isoformat(): 22.0,
        work_days[2].isoformat(): 22.0,
        work_days[3].isoformat(): 11.0,
    }

    # 4. Delete Holiday -> pulls back onto work_days[1]!
    assert client.delete(f"/api/v1/calendar/holidays/{hol_id}").status_code == 200
    assert _job_allocs_across_months(client, job["id"], m3["id"], work_days[:3]) == {
        work_days[0].isoformat(): 22.0,
        work_days[1].isoformat(): 22.0,
        work_days[2].isoformat(): 11.0,
    }

    # 5. Overlapping downtime on work_days[0]: 08:00-12:00 (4h) + 10:00-14:00 (4h) = union 6h deduction (NOT 8h!)
    # Net capacity on work_days[0] becomes 22 - 6 = 16h!
    dt1_start = datetime.combine(work_days[0], datetime.min.time(), tzinfo=ZoneInfo("UTC")) + timedelta(hours=8)
    dt2_start = datetime.combine(work_days[0], datetime.min.time(), tzinfo=ZoneInfo("UTC")) + timedelta(hours=10)
    # Use COMPANY_TIMEZONE so local date matches work_days[0]
    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    dt1_start = datetime.combine(work_days[0], datetime.min.time(), tzinfo=tz) + timedelta(hours=8)
    dt2_start = datetime.combine(work_days[0], datetime.min.time(), tzinfo=tz) + timedelta(hours=10)
    assert client.post(
        "/api/v1/calendar/downtime",
        json={
            "machine_id": m3["id"],
            "downtime_type": "PLANNED_MAINTENANCE",
            "reason": "PM Check",
            "start_at": dt1_start.isoformat(),
            "end_at": (dt1_start + timedelta(hours=4)).isoformat(),
        },
    ).status_code == 201
    assert client.post(
        "/api/v1/calendar/downtime",
        json={
            "machine_id": m3["id"],
            "downtime_type": "BREAKDOWN",
            "reason": "Coolant leak",
            "start_at": dt2_start.isoformat(),
            "end_at": (dt2_start + timedelta(hours=4)).isoformat(),
        },
    ).status_code == 201
    assert _job_allocs_across_months(client, job["id"], m3["id"], work_days[:3]) == {
        work_days[0].isoformat(): 16.0,
        work_days[1].isoformat(): 22.0,
        work_days[2].isoformat(): 17.0,
    }

    # 6. Cancel job clears all future allocations
    assert client.post(f"/api/v1/jobs/{job['id']}/cancel", json={"reason": "Customer hold"}).status_code == 200
    assert _job_allocs_across_months(client, job["id"], m3["id"], work_days[:4]) == {}


def test_locked_manual_cell_preserved_and_reports_synchronized(client):
    """Req 10, 11, 12: Locked manual allocation stays intact during rebalance & matches dashboard/reports."""
    auth_headers(client)
    today = _today()
    work_days = _next_working_dates(today, 4)
    m4 = _get_machine(client, "M4")  # 22h/day

    job = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "LOCK-50",
            "serial_number": "1",
            "tool_name": "Locked Manual Tool",
            "required_hours": 50.0,
            "setup_hours": 0.0,
            "assigned_machine_id": m4["id"],
        },
    ).json()

    # Manually set 10.0h on work_days[1] with is_locked=True -> d1=10.0 preserved, remainder 40h -> d0=22.0, d2=18.0!
    lock_resp = client.put(
        "/api/v1/planning/allocations",
        json={
            "machine_id": m4["id"],
            "job_id": job["id"],
            "allocation_date": work_days[1].isoformat(),
            "planned_hours": 10.0,
            "is_locked": True,
            "auto_rebalance": True,
        },
    )
    assert lock_resp.status_code == 200, lock_resp.text
    assert _job_allocs_across_months(client, job["id"], m4["id"], work_days[:3]) == {
        work_days[0].isoformat(): 22.0,
        work_days[1].isoformat(): 10.0,
        work_days[2].isoformat(): 18.0,
    }

    mat = client.get(f"/api/v1/planning/monthly?year={work_days[1].year}&month={work_days[1].month}").json()
    assert isinstance(mat["locked_cells"], list)
    assert f"{job['id']}:{m4['id']}:{work_days[1].isoformat()}" in mat["locked_cells"]

    # Check report generation & CSV/XLSX synchronization
    assert client.post(
        "/api/v1/reports/generate",
        json={"planning_year": work_days[0].year, "planning_month": work_days[0].month},
    ).status_code == 200
    xlsx = client.get(f"/api/v1/reports/download/latest?year={work_days[0].year}&month={work_days[0].month}&report_format=XLSX")
    assert xlsx.status_code == 200
    wb = openpyxl.load_workbook(BytesIO(xlsx.content), data_only=False)
    assert "Monthly Planning" in wb.sheetnames

    csv_util = client.get(
        f"/api/v1/reports/download/latest?year={work_days[0].year}&month={work_days[0].month}&report_format=CSV_UTILIZATION"
    )
    assert csv_util.status_code == 200
    rows = list(csv.reader(csv_util.content.decode("utf-8-sig").splitlines()))
    m4_row = next(r for r in rows if r[0] == "M4")
    # Allocated hours on M4 in month matches sum of allocations in that month!
    in_month_alloc = sum(
        v
        for k, v in _job_allocs_across_months(client, job["id"], m4["id"], work_days[:3]).items()
        if int(k[:4]) == work_days[0].year and int(k[5:7]) == work_days[0].month
    )
    assert abs(float(m4_row[5]) - in_month_alloc) < 0.01

    # Now unlock work_days[1] -> full auto-rebalance merges back to [22.0, 22.0, 6.0]!
    unlock_resp = client.put(
        "/api/v1/planning/allocations",
        json={
            "machine_id": m4["id"],
            "job_id": job["id"],
            "allocation_date": work_days[1].isoformat(),
            "planned_hours": 10.0,
            "is_locked": False,
            "auto_rebalance": True,
        },
    )
    assert unlock_resp.status_code == 200, unlock_resp.text
    assert _job_allocs_across_months(client, job["id"], m4["id"], work_days[:3]) == {
        work_days[0].isoformat(): 22.0,
        work_days[1].isoformat(): 22.0,
        work_days[2].isoformat(): 6.0,
    }
