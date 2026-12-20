import sys
import time
from pathlib import Path

import openpyxl

from tests.conftest import auth_headers

# Allow importing desktop sync_client modules alongside backend tests
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sync_client.api_client import SyncApiError
from sync_client.config import SyncConfig
from sync_client.local_store import LocalSyncStore
from sync_client.sync_engine import SyncEngine
from sync_client.workbook_io import compute_file_checksum


class _TestClientSyncApi:
    """In-process adapter routing SyncEngine API calls directly into FastAPI TestClient."""

    def __init__(self, test_client, token: str, fail_offline: bool = False) -> None:
        self.client = test_client
        self.token = token
        self.fail_offline = fail_offline

    def _headers(self):
        return {"X-Sync-Token": self.token}

    def fetch_state(self):
        if self.fail_offline:
            raise SyncApiError("Simulated network outage / Render sleep", retryable=True)
        resp = self.client.get("/api/v1/sync/state", headers=self._headers())
        if resp.status_code >= 500:
            raise SyncApiError(resp.text, status_code=resp.status_code, retryable=True)
        if resp.status_code >= 400:
            raise SyncApiError(resp.json().get("detail", resp.text), status_code=resp.status_code, retryable=False)
        return resp.json()

    def push_rows(self, payload):
        if self.fail_offline:
            raise SyncApiError("Simulated network outage / Render sleep", retryable=True)
        resp = self.client.post("/api/v1/sync/push", headers=self._headers(), json=payload)
        if resp.status_code >= 500:
            raise SyncApiError(resp.text, status_code=resp.status_code, retryable=True)
        if resp.status_code >= 400:
            raise SyncApiError(resp.json().get("detail", resp.text), status_code=resp.status_code, retryable=False)
        return resp.json()

    def confirm_delete(self, job_ids, reason):
        if self.fail_offline:
            raise SyncApiError("Simulated offline", retryable=True)
        resp = self.client.post(
            "/api/v1/sync/confirm-delete",
            headers=self._headers(),
            json={"job_ids": job_ids, "reason": reason},
        )
        if resp.status_code >= 400:
            raise SyncApiError(resp.json().get("detail", resp.text), status_code=resp.status_code, retryable=False)
        return resp.json()


def _create_machine(client, headers, code: str, name: str, daily_hours: float = 22.0):
    cats = client.get("/api/v1/machines/categories", headers=headers).json()
    r = client.post(
        "/api/v1/machines",
        headers=headers,
        json={"machine_code": code, "machine_name": name, "category_id": cats[0]["id"], "daily_available_hours": daily_hours},
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_sync_tokens_two_way_lifecycle_idempotency_conflicts_and_timer_protection(client, tmp_path):
    h = auth_headers(client)
    m1 = _create_machine(client, h, "OKUMA-01", "Okuma 1", 22.0)

    # 1. Register sync token & verify unauthorized / revoked handling
    unauth = client.get("/api/v1/sync/state")
    assert unauth.status_code == 401

    reg = client.post(
        "/api/v1/sync/clients",
        headers=h,
        json={"client_name": "ShopFloor-PC", "device_name": "WIN11-PLANNER", "workbook_path_hint": "Master.xlsx"},
    )
    assert reg.status_code == 201, reg.text
    sync_token = reg.json()["sync_token"]
    client_id = reg.json()["id"]

    # Token is masked in list
    listed = client.get("/api/v1/sync/clients", headers=h).json()
    assert len(listed) == 1
    assert "sync_token" not in listed[0]

    # Create initial job via website
    j1 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={
            "job_number": "ORD-100",
            "serial_number": "1",
            "tool_name": "Die Cavity",
            "required_hours": 44.0,
            "assigned_machine_id": m1["id"],
        },
    )
    assert j1.status_code == 201, j1.text
    j1_id = j1.json()["id"]

    # 2. Desktop SyncEngine pulls server state into a brand new local Excel file
    wb_path = tmp_path / "Master_Schedule_2026_12.xlsx"
    store = LocalSyncStore(tmp_path / "sync_state.db")
    offline_flag = {"off": False}
    cfg = SyncConfig(server_url="http://testserver", sync_token=sync_token, workbook_path=str(wb_path))
    engine = SyncEngine(
        config=cfg,
        store=store,
        api_factory=lambda _u, tok: _TestClientSyncApi(client, tok, fail_offline=offline_flag["off"]),
    )

    snap1 = engine.sync_once(force=True)
    assert snap1["state"] == "SYNCED"
    assert wb_path.exists()

    # Subsequent sync immediately -> no feedback loop / no duplicate push
    sha_after_pull = compute_file_checksum(wb_path)
    snap_idle = engine.sync_once(force=True)
    assert snap_idle["state"] == "SYNCED"
    assert compute_file_checksum(wb_path) == sha_after_pull

    # 3. Simulate Excel lock file (~$...) -> SyncEngine must refuse to overwrite open file
    lock_file = tmp_path / f"~${wb_path.name}"
    lock_file.write_text("locked", encoding="utf-8")
    snap_locked = engine.sync_once(force=True)
    assert snap_locked["state"] == "EXCEL_LOCKED"
    lock_file.unlink()

    # 4. Edit local Excel file: update ORD-100 to 60h and add ORD-100 Item 2 (20h)
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    ws.cell(3, 5, 60.0)  # Required hr for ORD-100 Item 1 -> 60h
    ws.append([2, "ORD-100", "Core Pin", 2, 20.0, 0.0, "=MAX(0,E4-F4)", "SCHEDULED", "Okuma 1"])
    wb.save(wb_path)
    wb.close()

    snap2 = engine.sync_once(force=True)
    assert snap2["state"] == "SYNCED"

    # Backup folder created automatically
    backups = list((tmp_path / "MachinaIQ_Sync_Backups").glob("*.xlsx"))
    assert len(backups) >= 1

    all_jobs = sorted(client.get("/api/v1/jobs", headers=h).json()["items"], key=lambda j: str(j.get("item_no") or ""))
    assert len(all_jobs) == 2
    assert all_jobs[0]["required_hours"] == 60.0
    assert all_jobs[0]["future_planned_hours"] == 60.0
    assert all_jobs[1]["tool_name"] == "Core Pin"
    assert all_jobs[1]["future_planned_hours"] == 20.0

    # 5. Idempotency replay test on /api/v1/sync/push
    idem_payload = {
        "idempotency_key": "idem-fixed-key-123",
        "base_revisions": {"ord-555::1": 1},
        "rows": [
            {
                "row_number": 5,
                "sr_no": 3,
                "job_order_no": "ORD-555",
                "item_description": "Idempotent Block",
                "item_no": "1",
                "required_hr": 12.0,
                "completed_hrs": 0.0,
                "work_status": "SCHEDULED",
                "machine_name": "Okuma 1",
            }
        ],
    }
    p1 = client.post("/api/v1/sync/push", headers={"X-Sync-Token": sync_token}, json=idem_payload)
    p2 = client.post("/api/v1/sync/push", headers={"X-Sync-Token": sync_token}, json=idem_payload)
    assert p1.status_code == 200 and p2.status_code == 200
    assert p1.json()["created_count"] == 1
    assert p2.json()["idempotent_replay"] is True
    assert p2.json()["created_count"] == 1
    # Verify only 1 ORD-555 job exists in DB
    assert len([j for j in client.get("/api/v1/jobs", headers=h).json()["items"] if j["job_order_no"] == "ORD-555"]) == 1

    # Sync down so local file has all 3 jobs cleanly
    snap3 = engine.sync_once(force=True)
    assert snap3["state"] == "SYNCED"

    # 6. Two-way conflict test: edit same job on website AND in local Excel concurrently
    upd_web = client.patch(
        f"/api/v1/jobs/{j1_id}",
        headers=h,
        json={"required_hours": 72.0},
    )
    assert upd_web.status_code == 200

    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    ws.cell(3, 5, 88.0)  # Local edit against stale base revision!
    wb.save(wb_path)
    wb.close()

    snap_conf = engine.sync_once(force=True)
    assert snap_conf["state"] == "CONFLICT"
    assert len(snap_conf["conflicts"]) == 1

    # Server preserved 72h instead of silent overwrite
    j1_after = client.get(f"/api/v1/jobs/{j1_id}", headers=h).json()
    assert j1_after["required_hours"] == 72.0

    # Resolve conflict -> APPLY_LOCAL -> DB updates to 88h & rebalances
    c_id = snap_conf["conflicts"][0]["conflict_id"]
    res_cf = client.post(
        f"/api/v1/sync/conflicts/{c_id}/resolve",
        headers=h,
        json={"resolution": "APPLY_LOCAL", "resolution_note": "Planner local revision approved"},
    )
    assert res_cf.status_code == 200, res_cf.text
    assert client.get(f"/api/v1/jobs/{j1_id}", headers=h).json()["required_hours"] == 88.0

    # Pull resolved state locally
    snap_resolved = engine.sync_once(force=True)
    assert snap_resolved["state"] == "SYNCED"

    # 7. Active RUNNING timer protection: start j1 -> spreadsheet edit to completed_hrs must NOT overwrite RUNNING state
    st_j1 = client.post(f"/api/v1/jobs/{j1_id}/start", headers=h, json={"machine_id": m1["id"]})
    assert st_j1.status_code == 200

    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    ws.cell(3, 6, 15.0)
    ws.cell(3, 8, "PAUSED")
    wb.save(wb_path)
    wb.close()

    snap_timer_guard = engine.sync_once(force=True)
    assert snap_timer_guard["state"] == "CONFLICT"
    assert len(snap_timer_guard["execution_warnings"]) == 1
    assert client.get(f"/api/v1/jobs/{j1_id}", headers=h).json()["status"] == "RUNNING"

    # Pause j1 cleanly & clean pending conflict via KEEP_SERVER
    pending_cfs = client.get("/api/v1/sync/conflicts?status=PENDING", headers=h).json()
    for cf in pending_cfs:
        client.post(f"/api/v1/sync/conflicts/{cf['id']}/resolve", headers=h, json={"resolution": "KEEP_SERVER"})
    client.post(f"/api/v1/jobs/{j1_id}/pause", headers=h, json={"reason": "Shift end", "safe_stop_confirmed": True})
    engine.sync_once(force=True)

    # 8. Row deletion safety: remove ORD-555 row in Excel -> DB job MUST NOT be auto-deleted!
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    for r_idx in range(ws.max_row, 2, -1):
        if str(ws.cell(r_idx, 2).value or "").strip() == "ORD-555":
            ws.delete_rows(r_idx, 1)
    wb.save(wb_path)
    wb.close()

    snap_del = engine.sync_once(force=True)
    assert len(snap_del["missing_in_file_jobs"]) == 1
    assert snap_del["missing_in_file_jobs"][0]["job_order_no"] == "ORD-555"
    # DB job still exists!
    assert len([j for j in client.get("/api/v1/jobs", headers=h).json()["items"] if j["job_order_no"] == "ORD-555"]) == 1

    # Confirm explicit delete -> cancels ORD-555 safely
    del_res = engine.confirm_delete_missing([snap_del["missing_in_file_jobs"][0]["job_id"]])
    assert len(del_res["cancelled_ids"]) == 1

    # 9. Offline queue + exponential backoff recovery
    offline_flag["off"] = True
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    ws.append([99, "ORD-OFFLINE", "Offline Die", 1, 16.0, 0.0, "=MAX(0,E5-F5)", "SCHEDULED", "Okuma 1"])
    wb.save(wb_path)
    wb.close()

    snap_off = engine.sync_once(force=True)
    assert snap_off["state"] == "OFFLINE_QUEUED"
    assert store.count_queue() == 1

    # Network restored -> flush queued item cleanly!
    offline_flag["off"] = False
    snap_rec = engine.sync_once(force=True)
    assert snap_rec["state"] in {"SYNCED", "PARTIAL_ERROR"}
    assert store.count_queue() == 0
    assert any(j["job_order_no"] == "ORD-OFFLINE" for j in client.get("/api/v1/jobs", headers=h).json()["items"])

    # 10. Revoke sync token -> subsequent token use rejected 401
    rv = client.post(f"/api/v1/sync/clients/{client_id}/revoke", headers=h)
    assert rv.status_code == 200 and rv.json()["is_active"] is False
    assert client.get("/api/v1/sync/state", headers={"X-Sync-Token": sync_token}).status_code == 401


def test_optional_shared_workspace_passcode_security(client):
    # Open workspace by default
    assert client.get("/api/v1/workspace/security").json()["passcode_enabled"] is False
    assert client.get("/api/v1/machines").status_code == 200

    # Enable shared company passcode (enabling sets HttpOnly cookie for the configuring browser)
    sec_on = client.put(
        "/api/v1/workspace/security",
        json={"enabled": True, "passcode": "ShopFloor@2026"},
    )
    assert sec_on.status_code == 200
    assert sec_on.json()["passcode_enabled"] is True
    assert "machinaiq_ws_access=" in sec_on.headers.get("set-cookie", "").lower()

    # Simulate another unauthenticated client (no cookie, no header)
    client.cookies.clear()

    # Unauthenticated calls blocked cleanly with 401 (including security mutation, SSE, reports, sync admin)
    assert client.get("/api/v1/machines").status_code == 401
    assert client.post("/api/v1/machines", json={"machine_code": "X", "machine_name": "X"}).status_code == 401
    assert client.put("/api/v1/workspace/security", json={"enabled": False}).status_code == 401
    assert client.get("/api/v1/events/stream").status_code == 401
    assert client.get("/api/v1/reports/download/latest?year=2026&month=12&report_format=XLSX").status_code == 401
    assert client.get("/api/v1/reports/templates/client-schedule?format=xlsx").status_code == 401
    assert client.get("/api/v1/sync/clients").status_code == 401
    assert client.get("/api/v1/sync/conflicts").status_code == 401
    assert client.get("/api/v1/sync/logs").status_code == 401
    # Health/ready still accessible
    assert client.get("/api/health").status_code == 200

    # Wrong passcode rejected
    bad = client.post("/api/v1/workspace/unlock", json={"passcode": "wrong"})
    assert bad.status_code == 401

    # Valid passcode grants session token & HttpOnly cookie; passcode hash NEVER leaked in /settings
    good = client.post("/api/v1/workspace/unlock", json={"passcode": "ShopFloor@2026"})
    assert good.status_code == 200
    ws_token = good.json()["access_token"]
    assert ws_token
    set_cookie = good.headers.get("set-cookie", "").lower()
    assert "machinaiq_ws_access=" in set_cookie and "httponly" in set_cookie

    # Header access succeeds
    ok_machines = client.get("/api/v1/machines", headers={"X-Workspace-Access": ws_token})
    assert ok_machines.status_code == 200
    settings_rows = client.get("/api/v1/settings", headers={"X-Workspace-Access": ws_token}).json()
    assert all(r["key"] != "workspace_passcode_hash" for r in settings_rows)

    # Cookie-only access succeeds (for EventSource SSE and downloads)
    client.cookies.set("machinaiq_ws_access", ws_token)
    assert client.get("/api/v1/machines").status_code == 200
    assert client.get("/api/v1/reports/templates/client-schedule?format=csv").status_code == 200
    assert client.get("/api/v1/workspace/security").json()["unlocked"] is True

    # Sync client token still works independently when browser passcode is enabled
    reg = client.post("/api/v1/sync/clients", json={"client_name": "Cookie-Issued-Client"})
    assert reg.status_code == 201
    tok = reg.json()["sync_token"]
    client.cookies.clear()
    assert client.get("/api/v1/sync/state").status_code == 401
    assert client.get("/api/v1/sync/state", headers={"X-Sync-Token": tok}).status_code == 200

    # Lock endpoint clears cookie
    lock_resp = client.post("/api/v1/workspace/lock")
    assert lock_resp.status_code == 200

    # Restore open workspace mode
    off = client.put(
        "/api/v1/workspace/security",
        headers={"X-Workspace-Access": ws_token},
        json={"enabled": False},
    )
    assert off.status_code == 200 and off.json()["passcode_enabled"] is False
    assert client.get("/api/v1/machines").status_code == 200
