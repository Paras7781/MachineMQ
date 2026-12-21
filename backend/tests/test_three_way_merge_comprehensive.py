"""Comprehensive three-way merge, conflict resolution, XLSX/CSV full lifecycle, and recovery tests."""
import csv
import io
import json
import sys
from pathlib import Path

import openpyxl

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sync_client.api_client import SyncApiError
from sync_client.config import SyncConfig
from sync_client.local_store import LocalSyncStore
from sync_client.merge import build_push_plan, compute_file_rows, norm_vals, row_key
from sync_client.sync_engine import SyncEngine
from sync_client.workbook_io import compute_file_checksum
from tests.conftest import auth_headers


class _FullSyncApi:
    """In-process adapter supporting ETag/304, transient failures, and full push/pull."""

    def __init__(self, test_client, token: str) -> None:
        self.client = test_client
        self.token = token
        self.offline = False
        self.fail_429 = False
        self.push_calls = 0

    def _hdr(self, extra=None):
        h = {"X-Sync-Token": self.token}
        if extra:
            h.update(extra)
        return h

    def fetch_state(self, etag=None):
        if self.offline:
            raise SyncApiError("Network unreachable", retryable=True)
        if self.fail_429:
            raise SyncApiError("Rate limited (429)", status_code=429, retryable=True, retry_after_seconds=5.0)
        r = self.client.get("/api/v1/sync/state", headers=self._hdr({"If-None-Match": etag} if etag else None))
        if r.status_code == 304:
            return None
        if r.status_code >= 400:
            raise SyncApiError(r.text, status_code=r.status_code, retryable=r.status_code >= 500)
        return r.json()

    def push_rows(self, payload):
        if self.offline:
            raise SyncApiError("Network unreachable", retryable=True)
        if self.fail_429:
            raise SyncApiError("Rate limited (429)", status_code=429, retryable=True, retry_after_seconds=5.0)
        self.push_calls += 1
        r = self.client.post("/api/v1/sync/push", headers=self._hdr(), json=payload)
        if r.status_code >= 400:
            raise SyncApiError(r.text, status_code=r.status_code, retryable=r.status_code >= 500)
        return r.json()

    def confirm_delete(self, job_ids, reason):
        if self.offline:
            raise SyncApiError("Network unreachable", retryable=True)
        r = self.client.post(
            "/api/v1/sync/confirm-delete",
            headers=self._hdr(),
            json={"job_ids": job_ids, "reason": reason},
        )
        if r.status_code >= 400:
            raise SyncApiError(r.text, status_code=r.status_code, retryable=r.status_code >= 500)
        return r.json()


def _setup_env(client, tmp_path, filename="Master_Schedule.xlsx"):
    h = auth_headers(client)
    cats = client.get("/api/v1/machines/categories", headers=h).json()
    if not cats:
        cats = [client.post("/api/v1/machines/categories", headers=h, json={"code": "VMC", "name": "VMC"}).json()]
    existing = client.get("/api/v1/machines", headers=h).json()
    if len(existing) < 2:
        m1 = client.post("/api/v1/machines", headers=h, json={"machine_code": "T-M1", "machine_name": "Okuma 1", "category_id": cats[0]["id"], "daily_available_hours": 22.0}).json()
        m2 = client.post("/api/v1/machines", headers=h, json={"machine_code": "T-M2", "machine_name": "SNK", "category_id": cats[0]["id"], "daily_available_hours": 20.0}).json()
    else:
        m1, m2 = existing[0], existing[1]
    tok = client.post("/api/v1/sync/clients", headers=h, json={"client_name": f"Suite-{filename}"}).json()["sync_token"]
    wb_path = tmp_path / filename
    db_path = tmp_path / f"{Path(filename).stem}_state.db"
    store = LocalSyncStore(db_path)
    cfg = SyncConfig(server_url="http://testserver", sync_token=tok, workbook_path=str(wb_path))
    api = _FullSyncApi(client, tok)
    engine = SyncEngine(config=cfg, store=store, api_factory=lambda _u, _t: api)
    return h, m1, m2, wb_path, db_path, store, cfg, api, engine


def _read_xlsx_rows(path: Path):
    wb = openpyxl.load_workbook(path, data_only=False)
    ws = wb["Sheet1"]
    out = {}
    for r in range(3, ws.max_row + 1):
        jo = ws.cell(r, 2).value
        if jo:
            out[str(jo)] = {
                "row": r,
                "desc": ws.cell(r, 3).value,
                "item": str(ws.cell(r, 4).value or "1"),
                "req": ws.cell(r, 5).value,
                "comp": ws.cell(r, 6).value,
                "bal_formula": ws.cell(r, 7).value,
                "status": ws.cell(r, 8).value,
                "machine": ws.cell(r, 9).value,
            }
    lists = [wb["_Lists"].cell(r, 1).value for r in range(2, 50) if wb["_Lists"].cell(r, 1).value] if "_Lists" in wb.sheetnames else []
    wb.close()
    return out, lists


def _read_csv_rows(path: Path):
    raw = path.read_bytes().decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(raw)))
    out = {}
    for r in rows[1:]:
        if len(r) >= 9 and r[1]:
            out[r[1]] = {
                "desc": r[2],
                "item": r[3],
                "req": float(r[4]),
                "comp": float(r[5]),
                "bal": float(r[6]),
                "status": r[7],
                "machine": r[8],
            }
    return out


def test_resave_after_website_edit_never_spawns_spurious_conflict(client, tmp_path):
    """Core root-cause regression: Excel re-saving untouched workbook after website edit must pull cleanly with 0 conflicts."""
    h, m1, _m2, wb_path, _db, store, _cfg, api, engine = _setup_env(client, tmp_path)
    j1 = client.post("/api/v1/jobs", headers=h, json={"job_number": "DEMO-261221-001", "serial_number": "1", "tool_name": "Lower Die", "required_hours": 40.0, "assigned_machine_id": m1["id"]}).json()
    j2 = client.post("/api/v1/jobs", headers=h, json={"job_number": "DEMO-261221-002", "serial_number": "1", "tool_name": "Upper Die", "required_hours": 50.0, "assigned_machine_id": m1["id"]}).json()

    assert engine.sync_once(force=True)["state"] == "SYNCED"

    # Website changes DEMO-261221-001 40 -> 100
    assert client.patch(f"/api/v1/jobs/{j1['id']}", headers=h, json={"required_hours": 100.0}).status_code == 200

    # User presses Ctrl+S in Excel (file checksum changes even though NO cell changed!)
    wb = openpyxl.load_workbook(wb_path)
    wb.save(wb_path)
    wb.close()

    pushes_before = api.push_calls
    snap = engine.sync_once(force=True)
    assert snap["state"] == "SYNCED", snap
    assert api.push_calls == pushes_before, "Untouched re-save should NOT push stale rows!"
    assert client.get("/api/v1/sync/conflicts?status=PENDING", headers=h).json() == []
    rows, _ = _read_xlsx_rows(wb_path)
    assert rows["DEMO-261221-001"]["req"] == 100.0
    assert rows["DEMO-261221-002"]["req"] == 50.0

    # Simultaneous edits to DIFFERENT fields on the SAME job merge cleanly without conflict!
    assert client.patch(f"/api/v1/jobs/{j2['id']}", headers=h, json={"required_hours": 75.0}).status_code == 200
    wb = openpyxl.load_workbook(wb_path)
    wb["Sheet1"].cell(rows["DEMO-261221-002"]["row"], 3, "Upper Die Rev B")
    wb.save(wb_path)
    wb.close()

    snap_merge = engine.sync_once(force=True)
    assert snap_merge["state"] == "SYNCED", snap_merge
    assert client.get("/api/v1/sync/conflicts?status=PENDING", headers=h).json() == []
    j2_srv = client.get(f"/api/v1/jobs/{j2['id']}", headers=h).json()
    assert j2_srv["required_hours"] == 75.0
    assert j2_srv["tool_name"] == "Upper Die Rev B"
    rows_after, _ = _read_xlsx_rows(wb_path)
    assert rows_after["DEMO-261221-002"]["req"] == 75.0
    assert rows_after["DEMO-261221-002"]["desc"] == "Upper Die Rev B"


def test_demo_261221_001_conflict_keep_server_apply_local_legacy_and_no_reappear(client, tmp_path):
    """Exact reproduction of DEMO-261221-001 (Excel 40h vs Website 100h), Keep Server, Apply Local, legacy DB upgrade, and restart."""
    h, m1, _m2, wb_path, db_path, store, cfg, api, engine = _setup_env(client, tmp_path, "ConflictDemo.xlsx")
    j1 = client.post("/api/v1/jobs", headers=h, json={"job_number": "DEMO-261221-001", "serial_number": "1", "tool_name": "Lower Die", "required_hours": 50.0, "assigned_machine_id": m1["id"]}).json()
    j2 = client.post("/api/v1/jobs", headers=h, json={"job_number": "DEMO-261221-002", "serial_number": "1", "tool_name": "Upper Die", "required_hours": 30.0, "assigned_machine_id": m1["id"]}).json()

    assert engine.sync_once(force=True)["state"] == "SYNCED"

    # 1. Create conflict on DEMO-261221-001: Website -> 100h, Excel -> 40h
    assert client.patch(f"/api/v1/jobs/{j1['id']}", headers=h, json={"required_hours": 100.0}).status_code == 200
    wb = openpyxl.load_workbook(wb_path)
    wb["Sheet1"].cell(3, 5, 40.0)
    wb.save(wb_path)
    wb.close()

    snap = engine.sync_once(force=True)
    assert snap["state"] == "CONFLICT"
    conflicts = client.get("/api/v1/sync/conflicts?status=PENDING", headers=h).json()
    assert len(conflicts) == 1 and conflicts[0]["job_order_no"] == "DEMO-261221-001"

    # Unrelated DEMO-261221-002 edited on website still pulls immediately!
    assert client.patch(f"/api/v1/jobs/{j2['id']}", headers=h, json={"required_hours": 44.0}).status_code == 200
    snap_part = engine.sync_once(force=True)
    assert snap_part["state"] == "CONFLICT"
    rows, _ = _read_xlsx_rows(wb_path)
    assert rows["DEMO-261221-001"]["req"] == 40.0  # preserved
    assert rows["DEMO-261221-002"]["req"] == 44.0  # NOT blocked

    # 2. Simulate legacy upgrade (conflict_local_vals_json empty!) and resolve KEEP_SERVER -> Excel MUST update to 100!
    store.set_kv("conflict_local_vals_json", "")
    cid = conflicts[0]["id"]
    assert client.post(f"/api/v1/sync/conflicts/{cid}/resolve", headers=h, json={"resolution": "KEEP_SERVER"}).status_code == 200

    # Restart SyncEngine fresh against same SQLite DB
    engine2 = SyncEngine(config=cfg, store=LocalSyncStore(db_path), api_factory=lambda _u, _t: api)
    snap_res = engine2.sync_once(force=True)
    assert snap_res["state"] == "SYNCED", snap_res
    assert client.get("/api/v1/sync/conflicts?status=PENDING", headers=h).json() == []
    rows2, _ = _read_xlsx_rows(wb_path)
    assert rows2["DEMO-261221-001"]["req"] == 100.0

    # Re-save Excel (Ctrl+S) -> conflict MUST NOT reappear!
    wb = openpyxl.load_workbook(wb_path)
    wb.save(wb_path)
    wb.close()
    assert engine2.sync_once(force=True)["state"] == "SYNCED"
    assert client.get("/api/v1/sync/conflicts?status=PENDING", headers=h).json() == []

    # 3. Reproduce again and resolve APPLY_LOCAL -> website MUST update to 40!
    assert client.patch(f"/api/v1/jobs/{j1['id']}", headers=h, json={"required_hours": 110.0}).status_code == 200
    wb = openpyxl.load_workbook(wb_path)
    wb["Sheet1"].cell(rows2["DEMO-261221-001"]["row"], 5, 40.0)
    wb.save(wb_path)
    wb.close()

    assert engine2.sync_once(force=True)["state"] == "CONFLICT"
    c2 = client.get("/api/v1/sync/conflicts?status=PENDING", headers=h).json()
    assert len(c2) == 1
    assert client.post(f"/api/v1/sync/conflicts/{c2[0]['id']}/resolve", headers=h, json={"resolution": "APPLY_LOCAL"}).status_code == 200

    snap_al = engine2.sync_once(force=True)
    assert snap_al["state"] == "SYNCED"
    assert client.get(f"/api/v1/jobs/{j1['id']}", headers=h).json()["required_hours"] == 40.0
    rows3, _ = _read_xlsx_rows(wb_path)
    assert rows3["DEMO-261221-001"]["req"] == 40.0

    # Re-save Excel again -> still clean, 0 conflicts, 0 duplicates
    wb = openpyxl.load_workbook(wb_path)
    wb.save(wb_path)
    wb.close()
    assert engine2.sync_once(force=True)["state"] == "SYNCED"
    assert client.get("/api/v1/sync/conflicts?status=PENDING", headers=h).json() == []
    assert client.get("/api/v1/jobs?search=DEMO-261221-001", headers=h).json()["total"] == 1


def test_full_website_execution_lifecycle_and_offline_v2_queue_merge(client, tmp_path):
    """Website start/pause/resume/complete, urgent insert/complete, machine dropdown refresh, delete/archive, and v2 offline merge."""
    h, m1, m2, wb_path, db_path, store, cfg, api, engine = _setup_env(client, tmp_path, "FullLifecycle.xlsx")
    j_norm = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "NORM-100", "serial_number": "1", "tool_name": "Main Die", "required_hours": 50.0, "assigned_machine_id": m1["id"]},
    ).json()

    assert engine.sync_once(force=True)["state"] == "SYNCED"

    # Start -> Pause (with 10h progress) -> syncs to Excel
    assert client.post(f"/api/v1/jobs/{j_norm['id']}/start", headers=h, json={"machine_id": m1["id"]}).status_code == 200
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    rows, _ = _read_xlsx_rows(wb_path)
    assert rows["NORM-100"]["status"] == "RUNNING"

    assert client.post(f"/api/v1/jobs/{j_norm['id']}/pause", headers=h, json={"safe_stop_confirmed": True, "pause_reason": "Shift", "hours_completed_delta": 10.0}).status_code == 200
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    rows, _ = _read_xlsx_rows(wb_path)
    assert rows["NORM-100"]["status"] == "PAUSED"
    assert rows["NORM-100"]["comp"] == 10.0

    # Insert urgent job on website -> appears in Excel; complete urgent -> status updates cleanly
    urg_resp = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=h,
        json={
            "job_number": "URG-005",
            "serial_number": "1",
            "tool_name": "Urgent Pin",
            "required_hours": 5.0,
            "machine_id": m1["id"],
            "reason": "Critical customer breakdown",
            "preview_only": False,
        },
    )
    assert urg_resp.status_code == 200, urg_resp.text
    urg_id = urg_resp.json()["urgent_job"]["id"]
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    rows, _ = _read_xlsx_rows(wb_path)
    assert "URG-005" in rows

    assert client.post(f"/api/v1/jobs/{urg_id}/start", headers=h, json={"machine_id": m1["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{urg_id}/complete", headers=h, json={"final_hours_delta": 5.0}).status_code == 200
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    rows, _ = _read_xlsx_rows(wb_path)
    assert rows["URG-005"]["status"] == "COMPLETED"
    assert rows["URG-005"]["comp"] == 5.0

    # Add a new machine -> _Lists dropdown updates automatically in Excel
    cats = client.get("/api/v1/machines/categories", headers=h).json()
    m3 = client.post("/api/v1/machines", headers=h, json={"machine_code": "T-M3", "machine_name": "Makino 3", "category_id": cats[0]["id"], "daily_available_hours": 18.0}).json()
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    _, lists = _read_xlsx_rows(wb_path)
    assert "Makino 3" in lists

    # Offline v2 queue + simultaneous edit to DIFFERENT field on website -> merges seamlessly upon reconnect!
    api.offline = True
    wb = openpyxl.load_workbook(wb_path)
    wb["Sheet1"].cell(rows["NORM-100"]["row"], 3, "Main Die Offline Edit")
    wb.save(wb_path)
    wb.close()
    assert engine.sync_once(force=True)["state"] == "OFFLINE_QUEUED"
    assert store.count_queue() == 1

    # Meanwhile website changes NORM-100 required_hr 50 -> 62 AND reassigns machine to Makino 3
    assert client.patch(f"/api/v1/jobs/{j_norm['id']}", headers=h, json={"required_hours": 62.0, "assigned_machine_id": m3["id"]}).status_code == 200

    # Reconnect with transient 429 first -> stays queued cleanly
    api.offline = False
    api.fail_429 = True
    assert engine.sync_once(force=False)["state"] == "RATE_LIMITED"
    assert store.count_queue() == 1

    # Recover -> merges BOTH edits cleanly without conflict!
    api.fail_429 = False
    snap_ok = engine.sync_once(force=True)
    assert snap_ok["state"] == "SYNCED", snap_ok
    assert store.count_queue() == 0
    j_srv = client.get(f"/api/v1/jobs/{j_norm['id']}", headers=h).json()
    assert j_srv["tool_name"] == "Main Die Offline Edit"
    assert j_srv["required_hours"] == 62.0
    assert j_srv["assigned_machine_id"] == m3["id"]
    rows_end, _ = _read_xlsx_rows(wb_path)
    assert rows_end["NORM-100"]["desc"] == "Main Die Offline Edit"
    assert rows_end["NORM-100"]["req"] == 62.0
    assert rows_end["NORM-100"]["machine"] == "Makino 3"

    # Delete/archive URG-005 on website -> removed cleanly from Excel on next pull
    assert client.delete(f"/api/v1/jobs/{urg_id}?reason=Cleanup", headers=h).status_code == 200
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    rows_del, _ = _read_xlsx_rows(wb_path)
    assert "URG-005" not in rows_del


def test_csv_full_lifecycle_including_multi_row_edit_and_delete_confirm(client, tmp_path):
    h, m1, m2, csv_path, _db, store, _cfg, api, engine = _setup_env(client, tmp_path, "Schedule.csv")
    client.post("/api/v1/jobs", headers=h, json={"job_number": "CSV-A", "serial_number": "1", "tool_name": "Plate A", "required_hours": 20.0, "assigned_machine_id": m1["id"]})
    client.post("/api/v1/jobs", headers=h, json={"job_number": "CSV-B", "serial_number": "1", "tool_name": "Plate B", "required_hours": 30.0, "assigned_machine_id": m1["id"]})

    assert engine.sync_once(force=True)["state"] == "SYNCED"
    rows = _read_csv_rows(csv_path)
    assert rows["CSV-A"]["req"] == 20.0 and rows["CSV-B"]["req"] == 30.0

    # Edit multiple rows + add CSV-C simultaneously
    raw = list(csv.reader(io.StringIO(csv_path.read_bytes().decode("utf-8-sig"))))
    for r in raw[1:]:
        if r[1] == "CSV-A":
            r[2] = "Plate A Updated"
            r[4] = "28"
            r[5] = "4"
            r[7] = "PAUSED"
            r[8] = m2["machine_name"]
        if r[1] == "CSV-B":
            r[4] = "35"
    raw.append(["3", "CSV-C", "Plate C New", "1", "14", "0", "", "SCHEDULED", m1["machine_name"]])
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(raw)

    assert engine.sync_once(force=True)["state"] == "SYNCED"
    post = _read_csv_rows(csv_path)
    assert post["CSV-A"]["desc"] == "Plate A Updated"
    assert post["CSV-A"]["bal"] == 24.0
    assert post["CSV-A"]["machine"] == m2["machine_name"]
    assert post["CSV-B"]["req"] == 35.0
    assert post["CSV-C"]["req"] == 14.0

    # Remove CSV-C locally -> stays hidden locally & preserved in DB until confirm_delete_missing
    raw2 = [r for r in list(csv.reader(io.StringIO(csv_path.read_bytes().decode("utf-8-sig")))) if len(r) < 2 or r[1] != "CSV-C"]
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(raw2)
    snap_miss = engine.sync_once(force=True)
    assert len(snap_miss["missing_in_file_jobs"]) == 1
    assert snap_miss["missing_in_file_jobs"][0]["job_order_no"] == "CSV-C"
    assert "CSV-C" not in _read_csv_rows(csv_path)  # NOT silently resurrected!
    assert client.get("/api/v1/jobs?search=CSV-C", headers=h).json()["total"] == 1

    # Confirm deletion -> cancels cleanly
    del_res = engine.confirm_delete_missing([snap_miss["missing_in_file_jobs"][0]["job_id"]])
    assert len(del_res["cancelled_ids"]) == 1
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    assert client.get("/api/v1/jobs?search=CSV-C", headers=h).json()["total"] == 0
