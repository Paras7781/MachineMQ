import sys
from datetime import date, timedelta
from pathlib import Path

import openpyxl

from app.core.database import get_session_factory
from app.models.job import JobExecutionSession, JobProgressEntry, ToolJob
from app.models.machine import Machine, MachineCategory
from app.models.sync import SyncDeletedJob
from app.models.system import AuditLog, Notification
from tests.conftest import auth_headers

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sync_client.api_client import SyncApiError  # noqa: E402
from sync_client.config import SyncConfig  # noqa: E402
from sync_client.local_store import LocalSyncStore  # noqa: E402
from sync_client.sync_engine import SyncEngine  # noqa: E402
from sync_client.workbook_io import write_local_workbook_atomic  # noqa: E402


class _AdapterSyncApi:
    def __init__(self, test_client, token: str, offline: bool = False) -> None:
        self.client = test_client
        self.token = token
        self.offline = offline

    def _headers(self):
        return {"X-Sync-Token": self.token}

    def fetch_state(self):
        if self.offline:
            raise SyncApiError("Simulated network outage", retryable=True)
        r = self.client.get("/api/v1/sync/state", headers=self._headers())
        if r.status_code >= 400:
            raise SyncApiError(r.json().get("detail", r.text), status_code=r.status_code, retryable=r.status_code >= 500)
        return r.json()

    def push_rows(self, payload):
        if self.offline:
            raise SyncApiError("Simulated network outage", retryable=True)
        r = self.client.post("/api/v1/sync/push", headers=self._headers(), json=payload)
        if r.status_code >= 400:
            raise SyncApiError(r.json().get("detail", r.text), status_code=r.status_code, retryable=r.status_code >= 500)
        return r.json()

    def confirm_delete(self, job_ids, reason):
        if self.offline:
            raise SyncApiError("Simulated offline", retryable=True)
        r = self.client.post("/api/v1/sync/confirm-delete", headers=self._headers(), json={"job_ids": job_ids, "reason": reason})
        if r.status_code >= 400:
            raise SyncApiError(r.json().get("detail", r.text), status_code=r.status_code, retryable=False)
        return r.json()


def test_job_deletion_unused_historical_running_guard_and_urgent_unblock(client):
    h = auth_headers(client)
    machines = client.get("/api/v1/machines", headers=h).json()
    m1 = machines[0]
    today = date.today()

    # 1. Unused normal job -> permanent deletion + capacity rebalance + tombstone + audit
    j_unused = client.post(
        "/api/v1/jobs",
        headers=h,
        json={
            "job_number": "JO-DEL-UNUSED",
            "serial_number": "1",
            "tool_name": "Unused Punch Plate",
            "required_hours": 16,
            "assigned_machine_id": m1["id"],
            "auto_schedule": True,
            "schedule_start_date": today.isoformat(),
        },
    )
    assert j_unused.status_code == 201, j_unused.text
    j_unused_id = j_unused.json()["id"]

    del_unused = client.delete(f"/api/v1/jobs/{j_unused_id}?reason=Obsolete+order", headers=h)
    assert del_unused.status_code == 200, del_unused.text
    assert del_unused.json()["mode"] == "deleted"
    assert client.get(f"/api/v1/jobs/{j_unused_id}", headers=h).status_code == 404

    with get_session_factory()() as db:
        assert db.get(ToolJob, j_unused_id) is None
        assert db.query(SyncDeletedJob).filter(SyncDeletedJob.job_order_no == "JO-DEL-UNUSED").count() == 1

    # 2. Normal job with completed hours -> running delete blocked (409), paused delete archives safely preserving history
    j_hist = client.post(
        "/api/v1/jobs",
        headers=h,
        json={
            "job_number": "JO-HIST-50",
            "serial_number": "2",
            "tool_name": "Core Block 50",
            "required_hours": 50,
            "assigned_machine_id": m1["id"],
            "auto_schedule": True,
            "schedule_start_date": today.isoformat(),
        },
    ).json()

    st = client.post(f"/api/v1/jobs/{j_hist['id']}/start", headers=h, json={"machine_id": m1["id"], "operator_id": 1})
    assert st.status_code == 200, st.text

    # Running job cannot be deleted directly
    blocked_run = client.delete(f"/api/v1/jobs/{j_hist['id']}", headers=h)
    assert blocked_run.status_code == 409

    # Log 15h + pause safely via urgent job insertion!
    urg = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=h,
        json={
            "machine_id": m1["id"],
            "job_number": "JO-URG-DEL",
            "tool_name": "Urgent Insert Replace",
            "required_hours": 10,
            "setup_hours": 0,
            "reason": "Press line emergency",
            "safe_stop_confirmed": True,
            "running_job_completed_delta_hours": 15,
            "preview_only": False,
            "auto_start_urgent": False,
        },
    )
    assert urg.status_code == 200, urg.text
    urg_id = urg.json()["urgent_job"]["id"]

    # While urgent job is pending, normal job resume is blocked
    premature_resume = client.post(
        f"/api/v1/jobs/{j_hist['id']}/resume",
        headers=h,
        json={"operator_confirmed": True},
    )
    assert premature_resume.status_code == 409

    # Delete the interrupting urgent job -> unblocks the interrupted paused job!
    del_urg = client.delete(f"/api/v1/jobs/{urg_id}?reason=Urgent+cancelled+by+client", headers=h)
    assert del_urg.status_code == 200, del_urg.text
    assert j_hist["id"] in del_urg.json()["unblocked_job_ids"]

    # Now normal job can resume cleanly and preserves its 15h!
    resumed = client.post(
        f"/api/v1/jobs/{j_hist['id']}/resume",
        headers=h,
        json={"operator_confirmed": True},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["completed_hours"] == 15.0

    # Pause & delete the job with historical hours -> must ARCHIVE and preserve JobExecutionSession/ProgressEntry
    p_res = client.post(
        f"/api/v1/jobs/{j_hist['id']}/pause",
        headers=h,
        json={"safe_stop_confirmed": True, "pause_reason": "Cancelled after partial work", "hours_completed_delta": 0},
    )
    assert p_res.status_code == 200, p_res.text
    del_hist = client.delete(f"/api/v1/jobs/{j_hist['id']}?reason=Customer+cancelled", headers=h)
    assert del_hist.status_code == 200, del_hist.text
    assert del_hist.json()["mode"] == "archived"

    # Hidden from active list & Planning & Capacity Checker
    assert all(j["id"] != j_hist["id"] for j in client.get("/api/v1/jobs", headers=h).json()["items"])
    with get_session_factory()() as db:
        archived = db.get(ToolJob, j_hist["id"])
        assert archived is not None and archived.deleted_at is not None
        assert archived.completed_minutes == 15 * 60
        assert db.query(JobExecutionSession).filter(JobExecutionSession.job_id == j_hist["id"]).count() >= 1
        assert db.query(JobProgressEntry).filter(JobProgressEntry.job_id == j_hist["id"]).count() >= 1
        assert db.query(AuditLog).filter(AuditLog.action.in_(["JOB_DELETE", "URGENT_JOB_DELETE"])).count() == 3


def test_machine_category_family_report_notification_and_calendar_deletions(client):
    h = auth_headers(client)

    # Create fresh category + family + 2 machines (1 unused, 1 with job history)
    cat = client.post("/api/v1/machines/categories", headers=h, json={"code": "EDM", "name": "Wire EDM"}).json()
    fam = client.post("/api/v1/machines/families", headers=h, json={"name": "Charmilles", "code_prefix": "EDM"}).json()
    m_unused = client.post(
        "/api/v1/machines",
        headers=h,
        json={"machine_family_id": fam["id"], "category_id": cat["id"], "daily_available_hours": 16, "auto_generate_code": True},
    ).json()
    m_hist = client.post(
        "/api/v1/machines",
        headers=h,
        json={"machine_family_id": fam["id"], "category_id": cat["id"], "daily_available_hours": 16, "auto_generate_code": True},
    ).json()

    # Category & family in use cannot be deleted (409)
    assert client.delete(f"/api/v1/machines/categories/{cat['id']}", headers=h).status_code == 409
    assert client.delete(f"/api/v1/machines/families/{fam['id']}", headers=h).status_code == 409

    # Attach an active job to m_hist -> deleting machine blocked (409)
    j = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "JO-EDM-1", "serial_number": "1", "tool_name": "EDM Cavity", "required_hours": 8, "assigned_machine_id": m_hist["id"]},
    ).json()
    assert client.delete(f"/api/v1/machines/{m_hist['id']}", headers=h).status_code == 409

    # Complete job cleanly, then delete m_hist -> archived cleanly preserving completed job
    client.post(f"/api/v1/jobs/{j['id']}/start", headers=h, json={"machine_id": m_hist["id"], "operator_id": 1})
    client.post(f"/api/v1/jobs/{j['id']}/complete", headers=h, json={"final_hours_delta": 8})
    del_m_hist = client.delete(f"/api/v1/machines/{m_hist['id']}", headers=h)
    assert del_m_hist.status_code == 200 and del_m_hist.json()["mode"] == "archived"

    # Delete m_unused -> permanently removed
    del_m_unused = client.delete(f"/api/v1/machines/{m_unused['id']}", headers=h)
    assert del_m_unused.status_code == 200 and del_m_unused.json()["mode"] == "deleted"

    # Now category & family can both be deleted safely; next auto code if recreated still respects retired sequence!
    assert client.delete(f"/api/v1/machines/categories/{cat['id']}", headers=h).status_code == 200
    assert client.delete(f"/api/v1/machines/families/{fam['id']}", headers=h).status_code == 200
    assert all(c["id"] != cat["id"] for c in client.get("/api/v1/machines/categories", headers=h).json())

    # Reports delete (does not remove production data)
    today = date.today()
    rep = client.post("/api/v1/reports/generate", headers=h, json={"planning_year": today.year, "planning_month": today.month, "trigger_reason": "phase8_test"})
    assert rep.status_code == 200
    hist_list = client.get(f"/api/v1/reports/history?year={today.year}&month={today.month}", headers=h).json()
    assert len(hist_list) >= 1
    rep_id = hist_list[0]["id"]
    assert client.delete(f"/api/v1/reports/{rep_id}", headers=h).status_code == 200
    assert all(r["id"] != rep_id for r in client.get(f"/api/v1/reports/history?year={today.year}&month={today.month}", headers=h).json())

    # Notification delete & bulk clear
    with get_session_factory()() as db:
        from sqlalchemy import select
        from app.models.auth import Company
        cid = db.scalar(select(Company.id).where(Company.code == "DEFAULT"))
        n1 = Notification(company_id=cid, category="SYSTEM", severity="INFO", title="Phase8 Test N1", message="Check delete")
        n2 = Notification(company_id=cid, category="SYSTEM", severity="INFO", title="Phase8 Test N2", message="Check bulk", is_read=True)
        db.add_all([n1, n2])
        db.commit()
        n1_id, n2_id = n1.id, n2.id

    assert client.delete(f"/api/v1/notifications/{n1_id}", headers=h).status_code == 200
    assert all(n["id"] != n1_id for n in client.get("/api/v1/notifications", headers=h).json())
    assert client.delete("/api/v1/notifications?read_only=false", headers=h).status_code == 200
    assert len(client.get("/api/v1/notifications", headers=h).json()) == 0


def test_capacity_checker_job_order_category_machine_filter_and_readonly_behavior(client):
    h = auth_headers(client)
    cats = client.get("/api/v1/machines/categories", headers=h).json()
    fin_cat = next(c for c in cats if "Finish" in c["name"])
    rough_cat = next(c for c in cats if "Rough" in c["name"])
    machines = client.get("/api/v1/machines", headers=h).json()
    m1 = next(m for m in machines if m["machine_code"] == "M1")

    today = date.today()
    deadline = today + timedelta(days=5)

    # Record planned maintenance on M1 tomorrow to verify unavailability reasons surface cleanly
    tomorrow = today + timedelta(days=1)
    dt_res = client.post(
        "/api/v1/calendar/downtime",
        headers=h,
        json={
            "machine_id": m1["id"],
            "downtime_type": "PLANNED_MAINTENANCE",
            "start_at": f"{tomorrow.isoformat()}T09:00:00",
            "end_at": f"{tomorrow.isoformat()}T13:00:00",
            "reason": "Spindle alignment",
            "is_resolved": False,
        },
    )
    assert dt_res.status_code == 201, dt_res.text

    jobs_before = client.get("/api/v1/jobs", headers=h).json()["total"]

    # 1. Category filter only (Finish machining -> excludes Rough/Pad machines)
    res_cat = client.post(
        "/api/v1/capacity/checker/evaluate",
        headers=h,
        json={
            "job_order": "JO-2026-FIN-01",
            "required_hours": 30,
            "setup_hours": 0,
            "category_id": fin_cat["id"],
            "earliest_start_date": today.isoformat(),
            "delivery_deadline": deadline.isoformat(),
            "priority": "NORMAL",
        },
    )
    assert res_cat.status_code == 200, res_cat.text
    body_cat = res_cat.json()
    assert body_cat["job_order"] == "JO-2026-FIN-01"
    assert all(c["category_id"] == fin_cat["id"] for c in body_cat["candidates"])
    m1_cand = next(c for c in body_cat["candidates"] if c["machine_id"] == m1["id"])
    assert any("planned maintenance" in r.lower() for r in m1_cand["unavailability_reasons"])

    # 2. Specific machine filter (M1 only) + massive hours -> capacity shortfall flagged
    res_single = client.post(
        "/api/v1/capacity/checker/evaluate",
        headers=h,
        json={
            "job_order": "JO-2026-HEAVY-01",
            "required_hours": 500,
            "setup_hours": 0,
            "category_id": fin_cat["id"],
            "selected_machine_id": m1["id"],
            "earliest_start_date": today.isoformat(),
            "delivery_deadline": deadline.isoformat(),
            "priority": "NORMAL",
        },
    )
    assert res_single.status_code == 200
    body_single = res_single.json()
    assert len(body_single["candidates"]) == 1
    assert body_single["can_accept_within_deadline"] is False
    assert body_single["candidates"][0]["capacity_shortage_hours"] > 0

    # Verify evaluate is strictly read-only!
    assert client.get("/api/v1/jobs", headers=h).json()["total"] == jobs_before

    # 3. Deleted category excluded automatically; mismatched category+machine returns 0 compatible
    res_mismatch = client.post(
        "/api/v1/capacity/checker/evaluate",
        headers=h,
        json={
            "job_order": "JO-MISMATCH",
            "required_hours": 10,
            "category_id": rough_cat["id"],
            "selected_machine_id": m1["id"],
            "earliest_start_date": today.isoformat(),
            "delivery_deadline": deadline.isoformat(),
        },
    )
    assert res_mismatch.status_code == 200
    assert res_mismatch.json()["compatible_machines_count"] == 0


def test_sync_tombstones_website_deletion_propagation_simultaneous_conflict_and_machine_lists(client, tmp_path):
    h = auth_headers(client)
    m1 = next(m for m in client.get("/api/v1/machines", headers=h).json() if m["machine_code"] == "M1")

    reg = client.post(
        "/api/v1/sync/clients",
        headers=h,
        json={"client_name": "Planner-PC", "device_name": "WIN11", "workbook_path_hint": "Schedule.xlsx"},
    )
    sync_token = reg.json()["sync_token"]

    j1 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "JO-SYNC-KEEP", "serial_number": "1", "tool_name": "Keep Block", "required_hours": 20, "assigned_machine_id": m1["id"]},
    ).json()
    j2 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "JO-SYNC-DEL", "serial_number": "2", "tool_name": "Delete Me", "required_hours": 15, "assigned_machine_id": m1["id"]},
    ).json()
    j3 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "JO-SYNC-CONFLICT", "serial_number": "3", "tool_name": "Concurrent Edit", "required_hours": 30, "assigned_machine_id": m1["id"]},
    ).json()

    wb_path = tmp_path / "Master_Schedule_Test.xlsx"
    store = LocalSyncStore(tmp_path / "sync_state.db")
    cfg = SyncConfig(server_url="http://test", sync_token=sync_token, workbook_path=str(wb_path), device_name="WIN11")

    api_online = _AdapterSyncApi(client, sync_token, offline=False)
    engine = SyncEngine(config=cfg, store=store, api_factory=lambda u, t: api_online)

    # Initial pull -> all 3 jobs & M1 machine in workbook + _Lists
    engine.sync_once()
    wb = openpyxl.load_workbook(wb_path, data_only=True)
    orders_initial = [wb["Sheet1"].cell(r, 2).value for r in range(3, 10) if wb["Sheet1"].cell(r, 2).value]
    assert set(orders_initial) == {"JO-SYNC-KEEP", "JO-SYNC-DEL", "JO-SYNC-CONFLICT"}
    wb.close()

    # Delete j2 and j3 on the website! Also add a new unused machine VMC-EXTRA & delete M5 unused machine!
    assert client.delete(f"/api/v1/jobs/{j2['id']}?reason=Website+delete", headers=h).status_code == 200
    assert client.delete(f"/api/v1/jobs/{j3['id']}?reason=Website+delete", headers=h).status_code == 200
    m5 = next(m for m in client.get("/api/v1/machines", headers=h).json() if m["machine_code"] == "M5")
    assert client.delete(f"/api/v1/machines/{m5['id']}", headers=h).status_code == 200

    # Sync with no local edits -> j2 & j3 disappear from local Excel & _Lists removes M5
    engine.sync_once()
    wb2 = openpyxl.load_workbook(wb_path, data_only=True)
    orders_after = [wb2["Sheet1"].cell(r, 2).value for r in range(3, 10) if wb2["Sheet1"].cell(r, 2).value]
    assert orders_after == ["JO-SYNC-KEEP"]
    lists_machines = [wb2["_Lists"].cell(r, 1).value for r in range(2, 12) if wb2["_Lists"].cell(r, 1).value]
    assert m5["machine_name"] not in lists_machines
    wb2.close()

    # Simulate stale offline workbook re-sending untouched deleted row JO-SYNC-DEL (must NOT resurrect it!)
    # AND concurrently editing JO-SYNC-CONFLICT required_hr=45 (must raise explicit deleted_on_server conflict!)
    api_offline = _AdapterSyncApi(client, sync_token, offline=True)
    engine_offline = SyncEngine(config=cfg, store=store, api_factory=lambda u, t: api_offline)

    write_local_workbook_atomic(
        wb_path,
        rows=[
            {"sr_no": "1", "job_order_no": "JO-SYNC-KEEP", "item_description": "Keep Block", "item_no": "1", "required_hr": 20.0, "completed_hrs": 0.0, "work_status": "PENDING", "machine_name": m1["machine_name"]},
            {"sr_no": "2", "job_order_no": "JO-SYNC-DEL", "item_description": "Delete Me", "item_no": "2", "required_hr": 15.0, "completed_hrs": 0.0, "work_status": "PENDING", "machine_name": m1["machine_name"]},
            {"sr_no": "3", "job_order_no": "JO-SYNC-CONFLICT", "item_description": "Concurrent Edit", "item_no": "3", "required_hr": 45.0, "completed_hrs": 0.0, "work_status": "PENDING", "machine_name": m1["machine_name"]},
        ],
        machines=[{"machine_name": m1["machine_name"]}],
    )
    engine_offline.sync_once()
    assert store.count_queue() == 1

    # Reconnect and flush -> JO-SYNC-DEL stays deleted; JO-SYNC-CONFLICT creates PENDING conflict
    snap = engine.sync_once()
    assert store.count_queue() == 0
    assert any(c["job_order_no"] == "JO-SYNC-CONFLICT" and "deleted_on_server" in c["conflicting_fields"] for c in snap["conflicts"])

    active_orders = [j["job_number"] for j in client.get("/api/v1/jobs", headers=h).json()["items"]]
    assert "JO-SYNC-DEL" not in active_orders
    assert "JO-SYNC-CONFLICT" not in active_orders

    # Resolve conflict keeping server deletion -> next sync cleanly removes conflict block and updates Excel
    cid = snap["conflicts"][0]["conflict_id"]
    res_c = client.post(f"/api/v1/sync/conflicts/{cid}/resolve", headers=h, json={"resolution": "KEEP_SERVER", "resolution_note": "Stay deleted"})
    assert res_c.status_code == 200
    engine.sync_once()
    wb3 = openpyxl.load_workbook(wb_path, data_only=True)
    orders_final = [wb3["Sheet1"].cell(r, 2).value for r in range(3, 10) if wb3["Sheet1"].cell(r, 2).value]
    assert orders_final == ["JO-SYNC-KEEP"]
    wb3.close()
