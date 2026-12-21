import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from tests.conftest import auth_headers

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sync_client.api_client import SyncApiClient, SyncApiError, parse_retry_after
from sync_client.config import SyncConfig
from sync_client.excel_com import ExcelComState
from sync_client.local_store import LocalSyncStore
from sync_client.sync_engine import SyncEngine
from sync_client.workbook_io import compute_file_checksum, read_local_workbook_snapshot, write_local_workbook_atomic


class _EtagTestApi:
    """Adapter forwarding If-None-Match & simulating HTTP 429 Retry-After cleanly."""

    def __init__(self, test_client, token: str) -> None:
        self.client = test_client
        self.token = token
        self.force_429 = False
        self.calls: list[tuple[str, int]] = []

    def _headers(self, extra=None):
        h = {"X-Sync-Token": self.token}
        if extra:
            h.update(extra)
        return h

    def fetch_state(self, etag=None):
        if self.force_429:
            raise SyncApiError("Server rate limit (429)", status_code=429, retryable=True, retry_after_seconds=25.0)
        hdrs = self._headers({"If-None-Match": etag} if etag else None)
        resp = self.client.get("/api/v1/sync/state", headers=hdrs)
        self.calls.append(("GET /state", resp.status_code))
        if resp.status_code == 304:
            return None
        if resp.status_code >= 400:
            raise SyncApiError(resp.text, status_code=resp.status_code, retryable=resp.status_code >= 500)
        return resp.json()

    def push_rows(self, payload):
        if self.force_429:
            raise SyncApiError("Server rate limit (429)", status_code=429, retryable=True, retry_after_seconds=25.0)
        resp = self.client.post("/api/v1/sync/push", headers=self._headers(), json=payload)
        self.calls.append(("POST /push", resp.status_code))
        if resp.status_code >= 400:
            raise SyncApiError(resp.text, status_code=resp.status_code, retryable=resp.status_code >= 500)
        return resp.json()

    def confirm_delete(self, job_ids, reason):
        resp = self.client.post("/api/v1/sync/confirm-delete", headers=self._headers(), json={"job_ids": job_ids, "reason": reason})
        self.calls.append(("POST /confirm-delete", resp.status_code))
        return resp.json()


def test_etag_304_http_429_backoff_and_retry_after(client, tmp_path):
    h = auth_headers(client)
    machines = client.get("/api/v1/machines", headers=h).json()
    m1 = machines[0]
    reg = client.post("/api/v1/sync/clients", headers=h, json={"client_name": "Etag429PC"}).json()
    tok = reg["sync_token"]

    j1 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "ETAG-001", "serial_number": "1", "tool_name": "Valve Housing", "required_hours": 10.0, "assigned_machine_id": m1["id"]},
    ).json()

    # Direct API ETag + 304 check
    r1 = client.get("/api/v1/sync/state", headers={"X-Sync-Token": tok})
    assert r1.status_code == 200
    etag = r1.headers.get("etag")
    assert etag
    r2 = client.get("/api/v1/sync/state", headers={"X-Sync-Token": tok, "If-None-Match": etag})
    assert r2.status_code == 304

    # parse_retry_after check & SyncApiClient persistent session (when requests installed)
    assert parse_retry_after("42") == 42.0
    api_cli = SyncApiClient("https://example.invalid", tok)
    if api_cli._session is not None:
        assert api_cli._session.headers["X-Sync-Token"] == tok

    # SyncEngine ETag 304 idle efficiency + HTTP 429 exponential backoff + offline queue recovery
    wb_path = tmp_path / "EtagSchedule.xlsx"
    store = LocalSyncStore(tmp_path / "sync.db")
    cfg = SyncConfig(server_url="http://testserver", sync_token=tok, workbook_path=str(wb_path), sync_interval_seconds=10)
    adapter = _EtagTestApi(client, tok)
    engine = SyncEngine(config=cfg, store=store, api_factory=lambda _u, _t: adapter)

    assert engine.sync_once(force=True)["state"] == "SYNCED"
    snap_idle = engine.sync_once(force=False)
    assert snap_idle["state"] == "SYNCED"
    assert ("GET /state", 304) in adapter.calls

    # Edit locally during simulated 429 -> RATE_LIMITED + queued safely + backoff window respected
    wb = openpyxl.load_workbook(wb_path)
    wb["Sheet1"].cell(3, 5, 18.0)
    wb.save(wb_path)
    wb.close()

    adapter.force_429 = True
    snap_429 = engine.sync_once(force=False)
    assert snap_429["state"] == "RATE_LIMITED"
    assert snap_429["retry_in_seconds"] >= 25
    assert snap_429["offline_queue_count"] == 1
    assert engine._backoff_until > time.monotonic()

    # Clear 429 & force sync -> queued push delivers cleanly
    adapter.force_429 = False
    snap_ok = engine.sync_once(force=True)
    assert snap_ok["state"] == "SYNCED"
    assert snap_ok["offline_queue_count"] == 0
    assert client.get(f"/api/v1/jobs/{j1['id']}", headers=h).json()["required_hours"] == 18.0


def test_status_transition_validation_and_machine_unassignment(client, tmp_path):
    h = auth_headers(client)
    m1 = client.get("/api/v1/machines", headers=h).json()[0]
    reg = client.post("/api/v1/sync/clients", headers=h, json={"client_name": "ValidationPC"}).json()
    tok = reg["sync_token"]

    wb_path = tmp_path / "Validation.xlsx"
    store = LocalSyncStore(tmp_path / "sync.db")
    cfg = SyncConfig(server_url="http://testserver", sync_token=tok, workbook_path=str(wb_path))
    adapter = _EtagTestApi(client, tok)
    engine = SyncEngine(config=cfg, store=store, api_factory=lambda _u, _t: adapter)

    # Seed COMPLETED job & unassigned PENDING job via API
    j_done = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "STAT-DONE", "serial_number": "1", "tool_name": "Finished Part", "required_hours": 10.0, "assigned_machine_id": m1["id"]},
    ).json()
    assert client.post(f"/api/v1/jobs/{j_done['id']}/start", headers=h, json={"machine_id": m1["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{j_done['id']}/complete", headers=h, json={"final_hours_delta": 10.0, "notes": "Done"}).status_code == 200

    assert engine.sync_once(force=True)["state"] == "SYNCED"

    # Attempt 3 invalid status transitions / machine rule violations in Excel:
    # 1) Set STAT-DONE back to PENDING while Balance Hrs == 0
    # 2) Add new row with RUNNING without active timer
    # 3) Add new row with SCHEDULED without Machine name
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    ws.cell(3, 8, "PENDING")
    ws.append([2, "NEW-RUN", "No Timer Run", 1, 15.0, 0.0, "=MAX(0,E4-F4)", "RUNNING", m1["machine_name"]])
    ws.append([3, "NEW-SCHED-NOMACH", "No Machine Sched", 1, 12.0, 0.0, "=MAX(0,E5-F5)", "SCHEDULED", ""])
    wb.save(wb_path)
    wb.close()

    snap_bad = engine.sync_once(force=True)
    assert snap_bad["state"] == "PARTIAL_ERROR"
    errs = snap_bad["validation_errors"]
    assert len(errs) == 3
    msgs = " | ".join(e["message"] for e in errs)
    assert "Increase Required hr above Completed hrs" in msgs
    assert "Live Production timer" in msgs
    assert "requires a valid active Machine name" in msgs

    # Verify NEW-RUN & NEW-SCHED-NOMACH were NOT created, and STAT-DONE stays COMPLETED
    assert client.get(f"/api/v1/jobs/{j_done['id']}", headers=h).json()["status"] == "COMPLETED"
    all_orders = {j["job_order_no"] for j in client.get("/api/v1/jobs", headers=h).json()["items"]}
    assert "NEW-RUN" not in all_orders and "NEW-SCHED-NOMACH" not in all_orders

    # Now legitimately reopen STAT-DONE by increasing Required hr 10 -> 15 and fix new rows cleanly
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    ws.cell(3, 5, 15.0)
    ws.cell(3, 8, "PAUSED")
    ws.cell(4, 8, "SCHEDULED")
    ws.cell(5, 9, m1["machine_name"])
    wb.save(wb_path)
    wb.close()

    assert engine.sync_once(force=True)["state"] == "SYNCED"
    assert client.get(f"/api/v1/jobs/{j_done['id']}", headers=h).json()["status"] == "PAUSED"

    # Unassign machine on website -> verify local Excel cell I4 clears to None cleanly (no openpyxl value=None bug!)
    j_run_id = next(j["id"] for j in client.get("/api/v1/jobs", headers=h).json()["items"] if j["job_order_no"] == "NEW-RUN")
    assert client.patch(f"/api/v1/jobs/{j_run_id}", headers=h, json={"assigned_machine_id": None}).status_code == 200
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    wb_after = openpyxl.load_workbook(wb_path, data_only=True)
    ws_after = wb_after["Sheet1"]
    mach_by_order = {ws_after.cell(r, 2).value: ws_after.cell(r, 9).value for r in range(3, ws_after.max_row + 1)}
    wb_after.close()
    assert mach_by_order["NEW-RUN"] is None


def test_preserve_custom_formatting_extra_sheet_and_unsaved_com_guard(client, tmp_path):
    wb_path = tmp_path / "CustomClientMaster.xlsx"

    # Create a customized client workbook with custom Row 1 title banner, styles, borders, & extra Notes sheet
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.cell(1, 1, "ACME TOOLING - MASTER SHOP SCHEDULE")
    ws.cell(1, 1).font = Font(name="Calibri", size=14, bold=True, color="FF0F2744")
    headers = ["Sr no ", "Job order no", "Item description", "Item no ", "Required hr", "Completed hrs", "Balance Hrs", "Work status", "Machine name "]
    hdr_fill = PatternFill("solid", fgColor="FF1E3A8A")
    thin = Side(style="thin", color="FFCBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for c_i, h_lbl in enumerate(headers, start=1):
        cell = ws.cell(2, c_i, h_lbl)
        cell.font = Font(name="Calibri", size=11, bold=True, color="FFFFFFFF")
        cell.fill = hdr_fill
        cell.border = border
    row_fill = PatternFill("solid", fgColor="FFF8FAFC")
    for c_i in range(1, 10):
        cell = ws.cell(3, c_i, None)
        cell.fill = row_fill
        cell.border = border
    ws.column_dimensions["B"].width = 28.5
    ws_notes = wb.create_sheet("PlanningNotes")
    ws_notes.cell(1, 1, "Important client SOP notes")
    wb.save(wb_path)
    wb.close()

    # Sync down rows into existing formatted workbook
    rows_srv = [
        {"sr_no": 1, "job_order_no": "FMT-01", "item_description": "Block A", "item_no": "1", "required_hr": 20.0, "completed_hrs": 5.0, "balance_hrs": 15.0, "work_status": "PAUSED", "machine_name": "Okoma 1"},
        {"sr_no": 2, "job_order_no": "FMT-02", "item_description": "Block B", "item_no": "1", "required_hr": 30.0, "completed_hrs": 0.0, "balance_hrs": 30.0, "work_status": "PENDING", "machine_name": ""},
    ]
    write_local_workbook_atomic(wb_path, rows=rows_srv, machines=[{"machine_name": "Okoma 1"}])

    wb_check = openpyxl.load_workbook(wb_path, data_only=False)
    assert wb_check["Sheet1"].cell(1, 1).value == "ACME TOOLING - MASTER SHOP SCHEDULE"
    assert wb_check["Sheet1"].cell(2, 1).fill.fgColor.rgb == "FF1E3A8A"
    assert wb_check["Sheet1"].cell(4, 2).fill.fgColor.rgb == "FFF8FAFC"  # Copied template row style!
    assert wb_check["Sheet1"].column_dimensions["B"].width == 28.5
    assert wb_check["Sheet1"].cell(3, 7).value == "=MAX(0,E3-F3)"
    assert wb_check["Sheet1"].cell(4, 7).value == "=MAX(0,E4-F4)"
    assert "PlanningNotes" in wb_check.sheetnames
    assert wb_check["PlanningNotes"].cell(1, 1).value == "Important client SOP notes"
    wb_check.close()

    # Verify unsaved Excel COM protection in SyncEngine (never overwrites wb.Saved == False!)
    h = auth_headers(client)
    m1 = client.get("/api/v1/machines", headers=h).json()[0]
    tok = client.post("/api/v1/sync/clients", headers=h, json={"client_name": "ComGuardPC"}).json()["sync_token"]
    store = LocalSyncStore(tmp_path / "com_sync.db")
    cfg = SyncConfig(server_url="http://testserver", sync_token=tok, workbook_path=str(wb_path))
    adapter = _EtagTestApi(client, tok)
    engine = SyncEngine(config=cfg, store=store, api_factory=lambda _u, _t: adapter)

    # First baseline sync
    write_local_workbook_atomic(wb_path, rows=[], machines=[{"machine_name": m1["machine_name"]}])
    with patch("sync_client.sync_engine.inspect_open_excel_workbook", return_value=ExcelComState(is_open=False)):
        assert engine.sync_once(force=True)["state"] == "SYNCED"

    # Now create job on website while COM says Excel has unsaved changes (Saved == False)
    client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "COM-GUARD-1", "serial_number": "1", "tool_name": "Protected Row", "required_hours": 10.0, "assigned_machine_id": m1["id"]},
    )
    sha_before = compute_file_checksum(wb_path)
    with patch(
        "sync_client.sync_engine.inspect_open_excel_workbook",
        return_value=ExcelComState(is_open=True, has_unsaved_changes=True, reason="Excel has unsaved changes — press Ctrl+S in Excel to sync."),
    ), patch("sync_client.sync_engine.update_open_workbook_via_com") as com_write_mock:
        snap_unsaved = engine.sync_once(force=True)
        assert snap_unsaved["state"] == "EXCEL_LOCKED"
        assert snap_unsaved["unsaved_excel_changes"] is True
        assert snap_unsaved["pending_changes_count"] >= 1
        assert com_write_mock.call_count == 0
        assert compute_file_checksum(wb_path) == sha_before

    # Once user saves / closes unsaved edits, live COM update applies without closing Excel!
    with patch(
        "sync_client.sync_engine.inspect_open_excel_workbook",
        return_value=ExcelComState(is_open=True, has_unsaved_changes=False, busy=False),
    ), patch(
        "sync_client.sync_engine.update_open_workbook_via_com",
        return_value=(True, compute_file_checksum(wb_path), "Live-updated open Excel workbook cleanly."),
    ) as com_live_mock:
        snap_live = engine.sync_once(force=True)
        assert snap_live["state"] == "SYNCED"
        assert snap_live["unsaved_excel_changes"] is False
        assert snap_live["pending_pull"] is False
        assert com_live_mock.call_count == 1


def test_non_conflicted_website_edits_still_pull_while_one_row_is_in_conflict(client, tmp_path):
    h = auth_headers(client)
    m1 = client.get("/api/v1/machines", headers=h).json()[0]
    tok = client.post("/api/v1/sync/clients", headers=h, json={"client_name": "PartialConflictPC"}).json()["sync_token"]

    j_conf = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "PC-001", "serial_number": "1", "tool_name": "Conflict Row", "required_hours": 40.0, "assigned_machine_id": m1["id"]},
    ).json()
    j_other = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "PC-002", "serial_number": "1", "tool_name": "Healthy Row", "required_hours": 50.0, "assigned_machine_id": m1["id"]},
    ).json()

    wb_path = tmp_path / "PartialConflict.xlsx"
    store = LocalSyncStore(tmp_path / "pc_sync.db")
    cfg = SyncConfig(server_url="http://testserver", sync_token=tok, workbook_path=str(wb_path))
    adapter = _EtagTestApi(client, tok)
    engine = SyncEngine(config=cfg, store=store, api_factory=lambda _u, _t: adapter)

    assert engine.sync_once(force=True)["state"] == "SYNCED"

    # Trigger conflict on PC-001 only (website 60h vs local 45h)
    assert client.patch(f"/api/v1/jobs/{j_conf['id']}", headers=h, json={"required_hours": 60.0}).status_code == 200
    wb = openpyxl.load_workbook(wb_path)
    wb["Sheet1"].cell(3, 5, 45.0)
    wb.save(wb_path)
    wb.close()

    snap_c = engine.sync_once(force=True)
    assert snap_c["state"] == "CONFLICT"
    assert len(snap_c["conflicts"]) == 1

    # Now edit non-conflicted PC-002 on website (50 -> 88h) while PC-001 conflict stays unresolved!
    assert client.patch(f"/api/v1/jobs/{j_other['id']}", headers=h, json={"required_hours": 88.0}).status_code == 200

    snap_merged = engine.sync_once(force=True)
    assert snap_merged["state"] == "CONFLICT"
    assert len(snap_merged["conflicts"]) == 1  # Preserved across cycle!

    wb_chk = openpyxl.load_workbook(wb_path, data_only=True)
    req_by_order = {wb_chk["Sheet1"].cell(r, 2).value: wb_chk["Sheet1"].cell(r, 5).value for r in range(3, 6)}
    wb_chk.close()
    assert req_by_order["PC-001"] == 45.0  # Conflicted local edit preserved!
    assert req_by_order["PC-002"] == 88.0  # Healthy job updated live from website!
