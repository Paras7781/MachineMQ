import csv
import io
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sync_client.api_client import SyncApiClient, SyncApiError
from sync_client.config import SyncConfig
from sync_client.local_store import LocalSyncStore
from sync_client.sync_engine import SyncEngine
from sync_client.workbook_io import CLIENT_CSV_HEADERS, is_excel_locked, read_local_workbook
from tests.conftest import auth_headers


class _ClientApiAdapter:
    """Routes desktop SyncEngine HTTP calls directly through FastAPI TestClient."""

    def __init__(self, test_client: TestClient, token: str, *, offline: bool = False) -> None:
        self.client = test_client
        self.token = token
        self.offline = offline

    def _headers(self) -> dict:
        return {"X-Sync-Token": self.token}

    def fetch_state(self) -> dict:
        if self.offline:
            raise SyncApiError("Network unreachable", retryable=True)
        resp = self.client.get("/api/v1/sync/state", headers=self._headers())
        if resp.status_code >= 400:
            raise SyncApiError(resp.text, status_code=resp.status_code, retryable=resp.status_code >= 500)
        return resp.json()

    def push_rows(self, payload: dict) -> dict:
        if self.offline:
            raise SyncApiError("Network unreachable", retryable=True)
        resp = self.client.post("/api/v1/sync/push", json=payload, headers=self._headers())
        if resp.status_code >= 400:
            raise SyncApiError(resp.text, status_code=resp.status_code, retryable=resp.status_code >= 500)
        return resp.json()

    def confirm_delete(self, job_ids: list[int], reason: str) -> dict:
        if self.offline:
            raise SyncApiError("Network unreachable", retryable=True)
        resp = self.client.post(
            "/api/v1/sync/confirm-delete",
            json={"job_ids": job_ids, "reason": reason},
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            raise SyncApiError(resp.text, status_code=resp.status_code, retryable=resp.status_code >= 500)
        return resp.json()


def _read_raw_csv(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "Expected UTF-8 BOM encoding on synced CSV"
    text = raw.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


def test_automatic_two_way_csv_sync_lifecycle(client, tmp_path):
    h = auth_headers(client)
    reg = client.post(
        "/api/v1/sync/clients",
        headers=h,
        json={"client_name": "CSV-Sync-PC", "device_name": "WIN11", "workbook_path_hint": "Schedule.csv"},
    ).json()
    sync_token = reg["sync_token"]

    csv_path = tmp_path / "Master_Schedule.csv"
    store = LocalSyncStore(tmp_path / "sync_state.db")
    cfg = SyncConfig(server_url="http://testserver", sync_token=sync_token, workbook_path=str(csv_path))

    adapter = _ClientApiAdapter(client, sync_token)
    engine = SyncEngine(config=cfg, store=store, api_factory=lambda _u, _t: adapter)

    # 1. Seed a job with quoted comma, embedded quote, and machine assignment -> initial CSV pull creates file
    machines = client.get("/api/v1/machines", headers=h).json()
    m1 = next(m for m in machines if m["machine_code"] == "M1")
    m2 = next(m for m in machines if m["machine_code"] == "M2")

    j1 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={
            "job_number": "JO-CSV-100",
            "serial_number": "1",
            "tool_name": 'Valve, "3/4" Die Block',
            "required_hours": 40.0,
            "assigned_machine_id": m1["id"],
        },
    ).json()

    snap = engine.sync_once(force=True)
    assert snap["state"] == "SYNCED", snap
    assert csv_path.exists()

    rows_raw = _read_raw_csv(csv_path)
    assert rows_raw[0] == CLIENT_CSV_HEADERS
    assert rows_raw[1][1] == "JO-CSV-100"
    assert rows_raw[1][2] == 'Valve, "3/4" Die Block'
    assert rows_raw[1][4] == "40.00"
    assert rows_raw[1][6] == "40.00"
    assert rows_raw[1][8] == "Okoma 1"

    # 2. Local CSV text edit: change Required hr 40 -> 55, Completed hrs 0 -> 10, Work status -> PAUSED,
    # Machine name -> Okoma 2, AND add a brand-new row JO-CSV-200
    rows_raw[1][4] = "55"
    rows_raw[1][5] = "10"
    rows_raw[1][7] = "PAUSED"
    rows_raw[1][8] = "Okoma 2"
    rows_raw.append(["2", "JO-CSV-200", 'Spacer "B", 20mm', "1", "16", "0", "", "PENDING", "Okoma 1"])
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, quoting=csv.QUOTE_MINIMAL).writerows(rows_raw)

    snap = engine.sync_once(force=True)
    assert snap["state"] == "SYNCED", snap

    j1_after = client.get(f"/api/v1/jobs/{j1['id']}", headers=h).json()
    assert j1_after["required_hours"] == 55.0
    assert j1_after["completed_hours"] == 10.0
    assert j1_after["remaining_hours"] == 45.0
    assert j1_after["status"] == "PAUSED"
    assert j1_after["assigned_machine_id"] == m2["id"]

    j2_search = client.get("/api/v1/jobs?search=JO-CSV-200", headers=h).json()["items"]
    assert len(j2_search) == 1
    j2 = j2_search[0]
    assert j2["tool_name"] == 'Spacer "B", 20mm'
    assert j2["required_hours"] == 16.0

    # Verify Balance Hrs in CSV automatically recalculated by backend (55 - 10 = 45.00)
    rows_post = _read_raw_csv(csv_path)
    r_j1 = next(r for r in rows_post[1:] if r[1] == "JO-CSV-100")
    assert r_j1[6] == "45.00"
    assert r_j1[2] == 'Valve, "3/4" Die Block'

    # 3. Website update + new job on website -> automatically updates local CSV
    assert client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "JO-WEB-300", "serial_number": "1", "tool_name": "Web Added Plate", "required_hours": 12.0, "assigned_machine_id": m1["id"]},
    ).status_code == 201
    snap = engine.sync_once(force=True)
    assert snap["state"] == "SYNCED"
    rows_web = _read_raw_csv(csv_path)
    assert any(r[1] == "JO-WEB-300" and r[4] == "12.00" for r in rows_web[1:])

    # Verify no feedback loop on immediate subsequent sync
    snap_idle = engine.sync_once(force=True)
    assert snap_idle["state"] == "SYNCED"

    # 4. Duplicate row prevention in CSV
    dup_rows = list(rows_web)
    dup_rows.append(list(rows_web[1]))
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, quoting=csv.QUOTE_MINIMAL).writerows(dup_rows)
    snap_dup = engine.sync_once(force=True)
    assert snap_dup["state"] == "PARTIAL_ERROR"
    assert any("Duplicate Job order no" in e["message"] for e in snap_dup["validation_errors"])
    assert client.get("/api/v1/jobs?search=JO-CSV-100", headers=h).json()["total"] == 1

    # Restore clean CSV before deleting on website
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, quoting=csv.QUOTE_MINIMAL).writerows(rows_web)
    assert engine.sync_once(force=True)["state"] == "SYNCED"

    # 5. Website deletion -> removes from CSV AND stale offline CSV cannot resurrect deleted tombstoned job!
    stale_csv_bytes = csv_path.read_bytes()
    assert client.delete(f"/api/v1/jobs/{j2['id']}", headers=h).status_code == 200
    snap_del = engine.sync_once(force=True)
    assert snap_del["state"] == "SYNCED"
    rows_after_del = _read_raw_csv(csv_path)
    assert all(r[1] != "JO-CSV-200" for r in rows_after_del[1:])

    # Simulate stale copy with deleted JO-CSV-200 modified -> must trigger deleted_on_server conflict, never recreate silently!
    csv_path.write_bytes(stale_csv_bytes)
    rows_stale = _read_raw_csv(csv_path)
    for r in rows_stale[1:]:
        if r[1] == "JO-CSV-200":
            r[4] = "99"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, quoting=csv.QUOTE_MINIMAL).writerows(rows_stale)
    snap_tomb = engine.sync_once(force=True)
    assert snap_tomb["state"] == "CONFLICT"
    assert any("deleted_on_server" in c["conflicting_fields"] for c in snap_tomb["conflicts"])
    assert client.get("/api/v1/jobs?search=JO-CSV-200", headers=h).json()["total"] == 0

    # Resolve conflict KEEP_SERVER -> CSV cleans up deleted row automatically
    c_id = snap_tomb["conflicts"][0]["conflict_id"]
    assert client.post(f"/api/v1/sync/conflicts/{c_id}/resolve", headers=h, json={"resolution": "KEEP_SERVER"}).status_code == 200
    snap_clean = engine.sync_once(force=True)
    assert snap_clean["state"] == "SYNCED"
    assert all(r[1] != "JO-CSV-200" for r in _read_raw_csv(csv_path)[1:])


def test_csv_offline_queue_conflict_incomplete_writes_and_locking(client, tmp_path):
    h = auth_headers(client)
    machines = client.get("/api/v1/machines", headers=h).json()
    m1 = next(m for m in machines if m["machine_code"] == "M1")

    reg = client.post(
        "/api/v1/sync/clients",
        headers=h,
        json={"client_name": "CSV-Offline-PC", "device_name": "WIN11", "workbook_path_hint": "Offline.csv"},
    ).json()
    sync_token = reg["sync_token"]

    j_base = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "JO-OFF-1", "serial_number": "1", "tool_name": "Offline Die", "required_hours": 30.0, "assigned_machine_id": m1["id"]},
    ).json()

    csv_path = tmp_path / "Offline.csv"
    store = LocalSyncStore(tmp_path / "offline_state.db")
    cfg = SyncConfig(server_url="http://testserver", sync_token=sync_token, workbook_path=str(csv_path))
    adapter = _ClientApiAdapter(client, sync_token, offline=False)
    engine = SyncEngine(config=cfg, store=store, api_factory=lambda _u, _t: adapter)

    assert engine.sync_once(force=True)["state"] == "SYNCED"

    # 1. Incomplete 0-byte / NUL write protection
    good_bytes = csv_path.read_bytes()
    csv_path.write_bytes(b"")
    snap_empty = engine.sync_once(force=True)
    assert snap_empty["state"] == "EXCEL_LOCKED"
    assert "write in progress" in snap_empty["last_error"].lower()

    csv_path.write_bytes(b"Sr no,Job order no\x00\x00")
    snap_nul = engine.sync_once(force=True)
    assert snap_nul["state"] == "VALIDATION_ERROR"

    # Restore valid file and verify file-lock detection (~$ sidecar & exclusive handle)
    csv_path.write_bytes(good_bytes)
    sidecar = csv_path.with_name(f"~${csv_path.name}")
    sidecar.write_text("lock")
    assert is_excel_locked(csv_path)[0] is True
    assert engine.sync_once(force=True)["state"] == "EXCEL_LOCKED"
    sidecar.unlink()

    # 2. Offline CSV edit queues locally; concurrent server edit creates SyncConflict upon reconnect
    adapter.offline = True
    rows = _read_raw_csv(csv_path)
    rows[1][4] = "77"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, quoting=csv.QUOTE_MINIMAL).writerows(rows)

    snap_off = engine.sync_once(force=True)
    assert snap_off["state"] == "OFFLINE_QUEUED"
    assert snap_off["offline_queue_count"] == 1

    # Meanwhile edit same job on website -> 44h (bumps sync_revision!)
    assert client.patch(f"/api/v1/jobs/{j_base['id']}", headers=h, json={"required_hours": 44.0}).status_code == 200

    # Reconnect: offline queue flushes cleanly & detects simultaneous conflict (77 vs 44)
    adapter.offline = False
    snap_rec = engine.sync_once(force=True)
    assert snap_rec["offline_queue_count"] == 0
    assert snap_rec["state"] == "CONFLICT"
    assert len(snap_rec["conflicts"]) == 1

    # Resolve APPLY_LOCAL -> 77h applied to DB and written back to CSV!
    c_id = snap_rec["conflicts"][0]["conflict_id"]
    assert client.post(f"/api/v1/sync/conflicts/{c_id}/resolve", headers=h, json={"resolution": "APPLY_LOCAL"}).status_code == 200
    assert client.get(f"/api/v1/jobs/{j_base['id']}", headers=h).json()["required_hours"] == 77.0
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    assert _read_raw_csv(csv_path)[1][4] == "77.00"
