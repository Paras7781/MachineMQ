from tests.conftest import auth_headers
import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

import openpyxl

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.models.job import (
    DailyMachineAllocation,
    JobExecutionSession,
    JobProgressEntry,
    MachineJobQueue,
)
from app.scheduling import engine as sched_engine


def _get_machine(client, code: str) -> dict:
    machines = client.get("/api/v1/machines").json()
    return next(m for m in machines if m["machine_code"] == code)


def test_machine_queue_exclusivity_reassign_complete_and_urgent_order(client):
    """
    Bug fix verification:
    - Assigning/reassigning an urgent job (like 777) from M2 -> M1 deletes stale M2 queue entries.
    - Stale DB queue rows (mismatched machine_id) are filtered & cleaned automatically.
    - URGENT jobs appear ahead of PAUSED normal jobs on M1.
    - Completing or cancelling a job removes all queue entries across machines.
    """
    auth_headers(client)
    m1 = _get_machine(client, "M1")
    m2 = _get_machine(client, "M2")

    # Normal job J1 on M1 -> start and pause it so M1 has a PAUSED job at front
    j1 = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "D321",
            "serial_number": "1",
            "tool_name": "Upper Die",
            "required_hours": 100.0,
            "assigned_machine_id": m1["id"],
        },
    ).json()
    assert client.post(f"/api/v1/jobs/{j1['id']}/start", json={}).status_code == 200
    assert (
        client.post(
            f"/api/v1/jobs/{j1['id']}/pause",
            json={
                "pause_reason": "Safe stop for urgent",
                "safe_stop_confirmed": True,
                "hours_completed_delta": 30.0,
            },
        ).status_code
        == 200
    )

    # Create urgent job U777 initially on M2, then reassign to M1
    u777 = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "777",
            "serial_number": "U1",
            "tool_name": "Urgent Insert",
            "required_hours": 20.0,
            "setup_hours": 0.5,
            "priority": "URGENT",
            "is_urgent": True,
            "assigned_machine_id": m2["id"],
        },
    ).json()

    m2_q_before = client.get(f"/api/v1/machines/{m2['id']}/queue").json()["queue"]
    assert [row["job_number"] for row in m2_q_before] == ["777"]

    # Reassign U777 from M2 -> M1 via PATCH
    upd = client.patch(f"/api/v1/jobs/{u777['id']}", json={"assigned_machine_id": m1["id"]})
    assert upd.status_code == 200

    # Inject a simulated legacy stale queue entry on M2 to prove read endpoint prunes/filters it
    with get_session_factory()() as db:
        db.add(MachineJobQueue(machine_id=m2["id"], job_id=u777["id"], queue_position=99))
        db.commit()

    m2_q_after = client.get(f"/api/v1/machines/{m2['id']}/queue").json()["queue"]
    assert m2_q_after == []

    # On M1, URGENT job 777 MUST appear strictly ahead of PAUSED normal job D321
    m1_q = client.get(f"/api/v1/machines/{m1['id']}/queue").json()["queue"]
    assert [row["job_number"] for row in m1_q] == ["777", "D321"]
    assert m1_q[0]["is_urgent"] is True

    # Start and complete U777 -> completely removed from all queues
    assert client.post(f"/api/v1/jobs/{u777['id']}/start", json={"machine_id": m1["id"]}).status_code == 200
    assert (
        client.post(
            f"/api/v1/jobs/{u777['id']}/complete",
            json={"final_hours_delta": 20.0, "notes": "Urgent finished"},
        ).status_code
        == 200
    )
    m1_q_done = client.get(f"/api/v1/machines/{m1['id']}/queue").json()["queue"]
    assert [row["job_number"] for row in m1_q_done] == ["D321"]


def test_urgent_lifecycle_blocks_premature_resume_and_allows_post_urgent_resume(client):
    """
    Urgent interruption & safe resume workflow:
    - Normal job (100h, 30h done) is paused on urgent insertion (20h).
    - Trying to resume the paused normal job while urgent is SCHEDULED or RUNNING returns 409 Conflict.
    - Dashboard overview exposes pending_urgent_job & resume_blocked_by_urgent.
    - Once urgent job finishes, normal job resumes cleanly with 30h done / 70h rem preserved.
    - Attempting to start the already-running job on another machine simultaneously returns 409/400.
    """
    auth_headers(client)
    m1 = _get_machine(client, "M1")
    m2 = _get_machine(client, "M2")

    norm = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "NORM-100",
            "serial_number": "1",
            "tool_name": "Core Block",
            "required_hours": 100.0,
            "assigned_machine_id": m1["id"],
        },
    ).json()
    assert client.post(f"/api/v1/jobs/{norm['id']}/start", json={}).status_code == 200

    # Insert urgent job on M1 without auto-start first
    ins = client.post(
        "/api/v1/jobs/urgent/insert",
        json={
            "machine_id": m1["id"],
            "job_number": "URG-20",
            "tool_name": "Urgent Cavity",
            "required_hours": 20.0,
            "setup_hours": 0.5,
            "running_job_completed_delta_hours": 30.0,
            "safe_stop_confirmed": True,
            "auto_start_urgent": False,
            "preview_only": False,
            "reason": "Line stop replacement",
        },
    )
    assert ins.status_code == 200
    urg_id = ins.json()["urgent_job"]["id"]

    # Overview card for M1 should show pending urgent job and block resume
    ov1 = client.get("/api/v1/dashboard/overview").json()
    m1_card = next(c for c in ov1["machine_cards"] if c["machine_id"] == m1["id"])
    assert m1_card["pending_urgent_job"]["job_number"] == "URG-20"
    assert m1_card["next_scheduled_job"]["job_number"] == "URG-20"
    assert m1_card["resume_blocked_by_urgent"]["job_number"] == "URG-20"

    # Premature resume of NORM-100 must be rejected while URG-20 is pending/scheduled
    res_block = client.post(f"/api/v1/jobs/{norm['id']}/resume", json={"operator_confirmed": True})
    assert res_block.status_code == 409

    # Start urgent job URG-20 -> now RUNNING on M1
    assert client.post(f"/api/v1/jobs/{urg_id}/start", json={"machine_id": m1["id"]}).status_code == 200

    # Still blocked from resuming NORM-100 while URG-20 is running
    assert client.post(f"/api/v1/jobs/{norm['id']}/resume", json={"operator_confirmed": True}).status_code == 409

    # Also cannot simultaneously start URG-20 on M2
    assert client.post(f"/api/v1/jobs/{urg_id}/start", json={"machine_id": m2["id"]}).status_code in (400, 409)

    # Complete URG-20 -> NORM-100 can now resume cleanly with 30h completed / 70h remaining
    assert (
        client.post(
            f"/api/v1/jobs/{urg_id}/complete",
            json={"final_hours_delta": 20.0, "notes": "Done"},
        ).status_code
        == 200
    )

    ov2 = client.get("/api/v1/dashboard/overview").json()
    m1_card2 = next(c for c in ov2["machine_cards"] if c["machine_id"] == m1["id"])
    assert m1_card2["pending_urgent_job"] is None
    assert m1_card2["resume_blocked_by_urgent"] is None

    res_ok = client.post(f"/api/v1/jobs/{norm['id']}/resume", json={"operator_confirmed": True})
    assert res_ok.status_code == 200
    norm_after = client.get(f"/api/v1/jobs/{norm['id']}").json()
    assert norm_after["status"] == "RUNNING"
    assert norm_after["completed_hours"] == 30.0
    assert norm_after["remaining_hours"] == 70.0


def test_dec17_to_dec22_urgent_plus_normal_exact_distribution(client, monkeypatch):
    """
    Exact Dec 17-22, 2026 distribution requirement:
    - M1 capacity: 22h/day Mon-Sat, Sunday Dec 20 = 0h.
    - Normal job: 100h required, 30h completed -> 70h remaining.
    - Urgent job: 20h required + 0.5h setup = 20.5h.
    Expected allocations:
      Dec 17 (Thu): Urgent 20.5h + Normal 1.5h = 22.0h
      Dec 18 (Fri): Normal 22.0h
      Dec 19 (Sat): Normal 22.0h
      Dec 20 (Sun): 0h
      Dec 21 (Mon): Normal 22.0h
      Dec 22 (Tue): Normal 2.5h
    Totals: Urgent = 20.5h, Normal = 70.0h, Combined = 90.5h.
    """
    auth_headers(client)
    monkeypatch.setattr(sched_engine, "_local_today", lambda tz="Asia/Kolkata": date(2026, 12, 17))
    m1 = _get_machine(client, "M1")

    norm = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "D321-EX",
            "serial_number": "1",
            "tool_name": "Normal 70h Rem",
            "required_hours": 100.0,
            "assigned_machine_id": m1["id"],
        },
    ).json()
    assert client.post(f"/api/v1/jobs/{norm['id']}/start", json={}).status_code == 200
    assert (
        client.post(
            f"/api/v1/jobs/{norm['id']}/pause",
            json={
                "pause_reason": "Urgent arrived",
                "safe_stop_confirmed": True,
                "hours_completed_delta": 30.0,
                "work_date": "2026-12-16",
            },
        ).status_code
        == 200
    )

    ins = client.post(
        "/api/v1/jobs/urgent/insert",
        json={
            "machine_id": m1["id"],
            "job_number": "URG-777",
            "tool_name": "Urgent 20.5h",
            "required_hours": 20.0,
            "setup_hours": 0.5,
            "safe_stop_confirmed": True,
            "auto_start_urgent": False,
            "preview_only": False,
            "reason": "Priority schedule check",
        },
    )
    assert ins.status_code == 200
    urg_id = ins.json()["urgent_job"]["id"]

    mat = client.get("/api/v1/planning/monthly?year=2026&month=12").json()
    allocs = mat["allocations"]

    def get_h(job_id: int, d: str) -> float:
        return round(float(allocs.get(f"{job_id}:{m1['id']}:{d}", 0.0)), 2)

    assert get_h(urg_id, "2026-12-17") == 20.5
    assert get_h(norm["id"], "2026-12-17") == 1.5
    assert get_h(norm["id"], "2026-12-18") == 22.0
    assert get_h(norm["id"], "2026-12-19") == 22.0
    assert get_h(norm["id"], "2026-12-20") == 0.0
    assert get_h(norm["id"], "2026-12-21") == 22.0
    assert get_h(norm["id"], "2026-12-22") == 2.5

    urg_total = sum(get_h(urg_id, f"2026-12-{d:02d}") for d in range(17, 23))
    norm_total = sum(get_h(norm["id"], f"2026-12-{d:02d}") for d in range(17, 23))
    assert urg_total == 20.5
    assert norm_total == 70.0
    assert round(urg_total + norm_total, 2) == 90.5


def test_overrun_unplanned_execution_estimate_revision_and_dashboard_kpis(client):
    """
    Verify:
    - D322 (50h req, 66h comp -> 0h rem, 16h overrun, 132%) stays RUNNING without auto-completion.
    - Unplanned execution flag appears when machine has 0 planned hours today.
    - Dashboard summary KPIs compute per-job remaining cleanly (100/30 + 50/66 + 20/0 => 170 / 96 / 90).
    - Estimate revision adds remaining work while preserving 66h completed.
    """
    auth_headers(client)
    m1 = _get_machine(client, "M1")
    m2 = _get_machine(client, "M2")

    # D321: 100h req, 30h comp -> 70h rem
    d321 = client.post(
        "/api/v1/jobs",
        json={"job_number": "D321", "serial_number": "1", "tool_name": "Upper", "required_hours": 100.0, "assigned_machine_id": m1["id"]},
    ).json()
    assert (
        client.post(
            f"/api/v1/jobs/{d321['id']}/progress",
            json={"hours_delta": 30.0, "is_correction": True, "reason": "Prior work"},
        ).status_code
        == 200
    )

    # 777: 20h req, 0h comp -> 20h rem
    client.post(
        "/api/v1/jobs",
        json={"job_number": "777", "serial_number": "2", "tool_name": "Urgent", "required_hours": 20.0, "priority": "URGENT", "is_urgent": True, "assigned_machine_id": m1["id"]},
    )

    # D322 on M2: created unscheduled (auto_schedule=False) so today planned == 0, then assigned & started -> 66h logged
    d322 = client.post(
        "/api/v1/jobs",
        json={"job_number": "D322", "serial_number": "3", "tool_name": "Lower Die", "required_hours": 50.0, "auto_schedule": False},
    ).json()
    assert client.patch(f"/api/v1/jobs/{d322['id']}", json={"assigned_machine_id": m2["id"], "auto_schedule": False}).status_code == 200
    assert client.post(f"/api/v1/jobs/{d322['id']}/start", json={"machine_id": m2["id"]}).status_code == 200
    upd_prog = client.post(f"/api/v1/jobs/{d322['id']}/progress", json={"hours_delta": 66.0, "reason": "Actual machining"})
    assert upd_prog.status_code == 200

    d322_state = client.get(f"/api/v1/jobs/{d322['id']}").json()
    assert d322_state["status"] == "RUNNING"  # Not auto-completed
    assert d322_state["required_hours"] == 50.0
    assert d322_state["completed_hours"] == 66.0
    assert d322_state["remaining_hours"] == 0.0
    assert d322_state["is_overrun"] is True
    assert d322_state["overrun_hours"] == 16.0
    assert d322_state["progress_pct"] == 132.0

    # Verify Dashboard KPIs and M2 unplanned execution + overrun indicators
    ov = client.get("/api/v1/dashboard/overview").json()
    assert ov["kpis"]["total_required_hours"] == 170.0
    assert ov["kpis"]["completed_hours"] == 96.0
    assert ov["kpis"]["remaining_hours"] == 90.0

    m2_card = next(c for c in ov["machine_cards"] if c["machine_id"] == m2["id"])
    assert m2_card["current_job"]["is_overrun"] is True
    assert m2_card["current_job"]["overrun_hours"] == 16.0
    assert m2_card["current_job"]["is_unplanned_execution"] is True

    # Revise estimate by adding +10h remaining work -> 76h req, 66h comp preserved, 10h rem, 0 overrun
    rev = client.post(
        f"/api/v1/jobs/{d322['id']}/revise-estimate",
        json={"additional_remaining_hours": 10.0, "reason": "Extra finishing passes needed"},
    )
    assert rev.status_code == 200
    rev_job = client.get(f"/api/v1/jobs/{d322['id']}").json()
    assert rev_job["completed_hours"] == 66.0
    assert rev_job["required_hours"] == 76.0
    assert rev_job["remaining_hours"] == 10.0
    assert rev_job["overrun_hours"] == 0.0
    assert rev_job["future_planned_hours"] == 10.0


def test_historical_multiday_range_midnight_split_and_reattribute(client):
    """
    Verify multi-day historical actual hour attribution (no more forced 66h on one single date),
    per-entry reattribution, and automatic overnight session splitting across midnight.
    """
    auth_headers(client)
    m1 = _get_machine(client, "M1")
    j = client.post(
        "/api/v1/jobs",
        json={"job_number": "HIST-66", "serial_number": "1", "tool_name": "Multi-Day Die", "required_hours": 80.0, "assigned_machine_id": m1["id"]},
    ).json()

    # Attribute 66h over Mon Dec 14 .. Thu Dec 17 2026 (all 22h capacity days -> distributed cleanly, not 66h on one day)
    res = client.post(
        f"/api/v1/jobs/{j['id']}/progress",
        json={
            "hours_delta": 66.0,
            "work_date_start": "2026-12-14",
            "work_date_end": "2026-12-17",
            "is_correction": True,
            "reason": "Four-day machining shift span",
        },
    )
    assert res.status_code == 200

    with get_session_factory()() as db:
        entries = db.query(JobProgressEntry).filter(JobProgressEntry.job_id == j["id"]).order_by(JobProgressEntry.work_date).all()
        assert len(entries) >= 3
        assert sum(e.minutes_delta for e in entries) == 66 * 60
        assert max(e.minutes_delta for e in entries) <= 22 * 60
        first_entry_id = entries[0].id

    # Reattribute an entry to a 2-day subrange without altering job total
    reat = client.patch(
        f"/api/v1/jobs/{j['id']}/progress/{first_entry_id}/reattribute",
        json={
            "work_date_start": "2026-12-11",
            "work_date_end": "2026-12-12",
            "reason": "Shift correction",
        },
    )
    assert reat.status_code == 200
    assert reat.json()["completed_hours"] == 66.0

    # Test overnight active session split on pause when no explicit work_date is provided
    j2 = client.post(
        "/api/v1/jobs",
        json={"job_number": "NIGHT-1", "serial_number": "2", "tool_name": "Night Shift Part", "required_hours": 20.0, "assigned_machine_id": m1["id"]},
    ).json()
    assert client.post(f"/api/v1/jobs/{j2['id']}/start", json={"machine_id": m1["id"]}).status_code == 200
    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    now_local = datetime.now(tz)
    yesterday_22 = datetime.combine(now_local.date() - timedelta(days=1), datetime.min.time(), tzinfo=tz) + timedelta(hours=22)

    with get_session_factory()() as db:
        sess = db.query(JobExecutionSession).filter(JobExecutionSession.job_id == j2["id"], JobExecutionSession.session_status == "ACTIVE").first()
        sess.started_at = yesterday_22.astimezone(timezone.utc)
        db.commit()

    p = client.post(
        f"/api/v1/jobs/{j2['id']}/pause",
        json={"pause_reason": "Morning handover", "safe_stop_confirmed": True, "hours_completed_delta": 6.0},
    )
    assert p.status_code == 200
    with get_session_factory()() as db:
        night_entries = db.query(JobProgressEntry).filter(JobProgressEntry.job_id == j2["id"]).all()
        distinct_dates = {e.work_date for e in night_entries}
        assert len(distinct_dates) == 2
        assert sum(e.minutes_delta for e in night_entries) == 360


def test_reports_export_reflects_overrun_remaining_and_concurrent_start_safe(client):
    """
    Verify generated XLSX & CSV reports match updated remaining/completed/overrun values
    and concurrent start requests on the same machine only let one job run.
    """
    auth_headers(client)
    m1 = _get_machine(client, "M1")
    j1 = client.post(
        "/api/v1/jobs",
        json={"job_number": "CONC-1", "serial_number": "1", "tool_name": "Part A", "required_hours": 10.0, "assigned_machine_id": m1["id"]},
    ).json()
    j2 = client.post(
        "/api/v1/jobs",
        json={"job_number": "CONC-2", "serial_number": "2", "tool_name": "Part B", "required_hours": 12.0, "assigned_machine_id": m1["id"]},
    ).json()

    # Record 14h on CONC-1 (4h overrun -> 0h rem)
    assert (
        client.post(
            f"/api/v1/jobs/{j1['id']}/progress",
            json={"hours_delta": 14.0, "is_correction": True, "reason": "Confirmed run"},
        ).status_code
        == 200
    )

    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    gen = client.post(
        "/api/v1/reports/generate",
        json={"planning_year": today.year, "planning_month": today.month},
    )
    assert gen.status_code == 200
    reports = gen.json()["reports"]

    xlsx_meta = next(r for r in reports if r["format"] == "XLSX")
    csv_plan_meta = next(r for r in reports if r["format"] == "CSV_PLANNING")
    csv_util_meta = next(r for r in reports if r["format"] == "CSV_UTILIZATION")

    xlsx_bytes = client.get(
        f"/api/v1/reports/download/latest?year={today.year}&month={today.month}&report_format=XLSX"
    ).content
    wb = openpyxl.load_workbook(BytesIO(xlsx_bytes), data_only=False)
    ws = wb["Monthly Planning"]
    found_row = None
    for row in range(13, ws.max_row + 1):
        if ws.cell(row=row, column=2).value == "Part A":
            found_row = row
            break
    assert found_row is not None
    assert float(ws.cell(row=found_row, column=3).value) == 10.0  # Required
    assert float(ws.cell(row=found_row, column=4).value) == 14.0  # Completed
    assert ws.cell(row=found_row, column=5).value == f"=MAX(0,C{found_row}-D{found_row})"

    plan_csv = client.get(
        f"/api/v1/reports/download/latest?year={today.year}&month={today.month}&report_format=CSV_PLANNING"
    ).text
    plan_rows = list(csv.reader(plan_csv.splitlines()))
    part_a_row = next(r for r in plan_rows if len(r) >= 5 and r[1] == "Part A")
    assert float(part_a_row[2]) == 10.0
    assert float(part_a_row[3]) == 14.0
    assert float(part_a_row[4]) == 0.0

    util_csv = client.get(
        f"/api/v1/reports/download/latest?year={today.year}&month={today.month}&report_format=CSV_UTILIZATION"
    ).text.lstrip("\ufeff")
    util_rows = list(csv.DictReader(util_csv.splitlines()))
    m1_util = next(r for r in util_rows if r["Machine"] == "M1")
    assert float(m1_util["Actual Hours"]) == 14.0

    # Concurrent start attempt on same machine -> only one active session can win
    def _try_start(jid: int) -> int:
        return client.post(f"/api/v1/jobs/{jid}/start", json={"machine_id": m1["id"]}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(_try_start, [j1["id"], j2["id"]]))
    assert codes.count(200) == 1
    assert any(c in (400, 409) for c in codes)
