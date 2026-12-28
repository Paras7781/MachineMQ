"""Comprehensive tests for multi-tenant isolation, owner Super Admin panel, licensing, and Alembic upgrade."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import re
import zipfile

from sqlalchemy import create_engine, text

from app.core.database import get_session_factory
from app.models.auth import Company
from app.services import email_service
from tests.conftest import auth_headers


def _login(client, username: str, password: str):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def _owner_headers(client) -> dict:
    r = _login(client, "test_owner", "OwnerTestPass!9")
    assert r.status_code == 200, r.text
    assert r.json()["is_super_admin"] is True
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _create_client_workspace(client, owner_h: dict, code: str, name: str, username: str, license_type: str = "DEMO", duration_days: int = 15):
    captured = {}

    def _fake_send(to_email, subject, body_text):
        captured["to"] = to_email
        captured["text"] = body_text
        m = re.search(r"token=([A-Za-z0-9_\-]+)", body_text)
        if m:
            captured["token"] = m.group(1)
        return {"email_sent": True, "delivery_status": "SENT", "message": "Email dispatched successfully."}

    orig_cfg = email_service.is_email_configured
    orig_send = email_service._send_smtp
    email_service.is_email_configured = lambda: True
    email_service._send_smtp = _fake_send
    try:
        r = client.post(
            "/api/v1/admin/clients",
            headers=owner_h,
            json={
                "code": code,
                "name": name,
                "contact_name": f"{name} Manager",
                "contact_email": f"admin@{code.lower()}.example.com",
                "license_type": license_type,
                "duration_days": duration_days,
                "admin_username": username,
            },
        )
    finally:
        email_service.is_email_configured = orig_cfg
        email_service._send_smtp = orig_send

    assert r.status_code == 201, r.text
    data = r.json()
    # Owner NEVER receives a password or raw activation token!
    assert "credentials" not in data
    assert "temporary_password" not in json.dumps(data)
    raw_token = captured["token"]
    assert raw_token not in json.dumps(data)
    assert data["admin_account"]["activation_status"] == "PENDING_ACTIVATION"
    assert data["email_delivery"]["email_sent"] is True
    chosen_pass = f"{code}Private!99"
    act = client.post("/api/v1/auth/activate", json={"token": raw_token, "new_password": chosen_pass, "confirm_password": chosen_pass})
    assert act.status_code == 200, act.text
    return data["client"], data["admin_account"]["username"], chosen_pass


def test_multi_tenant_isolation_and_owner_security(client):
    # 1. Unauthenticated requests rejected everywhere
    for path in ["/api/v1/machines", "/api/v1/jobs", "/api/v1/jobs/spreadsheet", "/api/v1/admin/clients", "/api/v1/events/since"]:
        assert client.get(path).status_code == 401, path

    owner_h = _owner_headers(client)

    # Owner cannot accidentally access client operational endpoints directly
    assert client.get("/api/v1/machines", headers=owner_h).status_code == 403

    # 2. Owner creates two independent demo clients: ALPHA & BETA
    alpha, a_user, a_pass = _create_client_workspace(client, owner_h, "ALPHA", "Alpha Gears Pvt Ltd", "alpha_admin", "DEMO", 15)
    beta, b_user, b_pass = _create_client_workspace(client, owner_h, "BETA", "Beta Dies Pvt Ltd", "beta_admin", "DEMO", 7)
    assert alpha["access_state"] == "ACTIVE_DEMO" and alpha["days_remaining"] >= 14
    assert beta["access_state"] == "ACTIVE_DEMO" and beta["days_remaining"] >= 6

    a_h = auth_headers(client, a_user, a_pass)
    b_h = auth_headers(client, b_user, b_pass)

    # 3. Ordinary clients CANNOT access Super Admin Panel APIs
    for admin_path in ["/api/v1/admin/overview", "/api/v1/admin/clients", f"/api/v1/admin/clients/{alpha['company_id']}/export"]:
        assert client.get(admin_path, headers=a_h).status_code == 403, admin_path

    # 4. Seed distinct data inside ALPHA and BETA
    a_cat = client.post("/api/v1/machines/categories", headers=a_h, json={"code": "VMC", "name": "Alpha VMC"}).json()
    b_cat = client.post("/api/v1/machines/categories", headers=b_h, json={"code": "CNC", "name": "Beta CNC"}).json()
    a_m = client.post("/api/v1/machines", headers=a_h, json={"machine_code": "A-M1", "machine_name": "Alpha Okuma", "category_id": a_cat["id"], "daily_available_hours": 20}).json()
    b_m = client.post("/api/v1/machines", headers=b_h, json={"machine_code": "B-M1", "machine_name": "Beta Makino", "category_id": b_cat["id"], "daily_available_hours": 18}).json()

    a_ss = client.post("/api/v1/jobs/spreadsheet/batch-save", headers=a_h, json={
        "rows": [{"client_row_id": "a1", "job_order_no": "ALP-001", "item_description": "Alpha Secret Shaft", "item_no": "1", "required_hr": 30, "completed_hrs": 5, "work_status": "PAUSED", "machine_name": "Alpha Okuma"}]
    }).json()
    b_ss = client.post("/api/v1/jobs/spreadsheet/batch-save", headers=b_h, json={
        "rows": [{"client_row_id": "b1", "job_order_no": "BET-001", "item_description": "Beta Secret Cavity", "item_no": "1", "required_hr": 40, "completed_hrs": 10, "work_status": "PAUSED", "machine_name": "Beta Makino"}]
    }).json()
    a_job_id = a_ss["results"][0]["job_id"]
    b_job_id = b_ss["results"][0]["job_id"]

    # Settings isolation (same key, different values!)
    assert client.put("/api/v1/settings", headers=a_h, json={"settings": {"csv_export_profile": "MULTI_ROW"}}).status_code == 200
    assert client.put("/api/v1/settings", headers=b_h, json={"settings": {"csv_export_profile": "FLATTENED"}}).status_code == 200
    a_prof = next(s["value"] for s in client.get("/api/v1/settings", headers=a_h).json() if s["key"] == "csv_export_profile")
    b_prof = next(s["value"] for s in client.get("/api/v1/settings", headers=b_h).json() if s["key"] == "csv_export_profile")
    assert a_prof == "MULTI_ROW" and b_prof == "FLATTENED"

    # Generate reports in both companies
    a_rep = client.post("/api/v1/reports/generate", headers=a_h, json={"planning_year": 2026, "planning_month": 12}).json()
    b_rep = client.post("/api/v1/reports/generate", headers=b_h, json={"planning_year": 2026, "planning_month": 12}).json()
    b_rep_id = b_rep["reports"][0]["id"]

    # Sync tokens in both companies
    a_tok = client.post("/api/v1/sync/clients", headers=a_h, json={"client_name": "Alpha PC"}).json()["sync_token"]
    b_tok = client.post("/api/v1/sync/clients", headers=b_h, json={"client_name": "Beta PC"}).json()["sync_token"]

    # 5. VERIFY ZERO CROSS-TENANT LEAKAGE across lists, direct IDs, spreadsheet, reports, audit, SSE & sync!
    assert {m["machine_code"] for m in client.get("/api/v1/machines", headers=a_h).json()} == {"A-M1"}
    assert {m["machine_code"] for m in client.get("/api/v1/machines", headers=b_h).json()} == {"B-M1"}
    assert {j["job_order_no"] for j in client.get("/api/v1/jobs/spreadsheet", headers=a_h).json()["rows"]} == {"ALP-001"}
    assert {j["job_order_no"] for j in client.get("/api/v1/jobs/spreadsheet", headers=b_h).json()["rows"]} == {"BET-001"}

    # Direct URL / ID tampering -> 404
    assert client.get(f"/api/v1/jobs/{b_job_id}", headers=a_h).status_code == 404
    assert client.patch(f"/api/v1/jobs/{b_job_id}", headers=a_h, json={"required_hours": 999}).status_code == 404
    assert client.delete(f"/api/v1/jobs/{b_job_id}", headers=a_h).status_code == 404
    assert client.post(f"/api/v1/jobs/{b_job_id}/resume", headers=a_h, json={"operator_confirmed": True}).status_code == 404
    assert client.patch(f"/api/v1/machines/{b_m['id']}", headers=a_h, json={"machine_name": "Hacked"}).status_code == 404
    assert client.delete(f"/api/v1/machines/{b_m['id']}", headers=a_h).status_code == 404
    assert client.get(f"/api/v1/reports/download/{b_rep_id}", headers=a_h).status_code == 404
    assert client.delete(f"/api/v1/reports/{b_rep_id}", headers=a_h).status_code == 404

    # Spreadsheet batch-save cannot tamper with another company's job
    tamper = client.post("/api/v1/jobs/spreadsheet/batch-save", headers=a_h, json={
        "rows": [{"client_row_id": f"db-{b_job_id}", "job_id": b_job_id, "job_order_no": "BET-001", "item_description": "Hacked", "item_no": "1", "required_hr": 1, "completed_hrs": 0, "work_status": "PENDING", "machine_name": ""}]
    }).json()
    assert tamper["results"][0]["status"] in ("error", "conflict")
    assert client.get(f"/api/v1/jobs/{b_job_id}", headers=b_h).json()["tool_name"] == "Beta Secret Cavity"

    # SSE event history & Audit Logs are strictly isolated
    a_evts = client.get("/api/v1/events/since?last_id=0", headers=a_h).json()
    b_evts = client.get("/api/v1/events/since?last_id=0", headers=b_h).json()
    assert all(e["company_id"] == alpha["company_id"] for e in a_evts)
    assert all(e["company_id"] == beta["company_id"] for e in b_evts)
    assert "Beta Secret Cavity" not in json.dumps(client.get("/api/v1/audit-logs", headers=a_h).json())
    assert "Alpha Secret Shaft" not in json.dumps(client.get("/api/v1/audit-logs", headers=b_h).json())

    # Sync token isolation
    a_sync = client.get("/api/v1/sync/state", headers={"X-Sync-Token": a_tok})
    b_sync = client.get("/api/v1/sync/state", headers={"X-Sync-Token": b_tok})
    assert a_sync.status_code == 200 and {r["job_order_no"] for r in a_sync.json()["rows"]} == {"ALP-001"}
    assert b_sync.status_code == 200 and {r["job_order_no"] for r in b_sync.json()["rows"]} == {"BET-001"}

    # Owner ZIP export BLOCKED (403) — Client Admin self-service export ALLOWED & isolated (200)
    assert client.get(f"/api/v1/admin/clients/{alpha['company_id']}/export", headers=owner_h).status_code == 403
    exp = client.get("/api/v1/workspace/export", headers=a_h)
    assert exp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exp.content)) as zf:
        jobs_json = zf.read("jobs.json").decode("utf-8")
        assert "ALP-001" in jobs_json and "BET-001" not in jobs_json

    # 6. Demo EXPIRY enforcement on existing session, new login & desktop sync token (without deleting data!)
    with get_session_factory()() as db:
        comp_a = db.get(Company, alpha["company_id"])
        comp_a.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()

    exp_api = client.get("/api/v1/machines", headers=a_h)
    assert exp_api.status_code == 403 and exp_api.json()["access_state"] == "EXPIRED"
    exp_login = _login(client, a_user, a_pass)
    assert exp_login.status_code == 403 and exp_login.json()["detail"]["access_state"] == "EXPIRED"
    exp_sync = client.get("/api/v1/sync/state", headers={"X-Sync-Token": a_tok})
    assert exp_sync.status_code == 403 and exp_sync.json()["access_state"] == "EXPIRED"

    # Extend demo -> access restored immediately with ALL data intact!
    ext = client.post(f"/api/v1/admin/clients/{alpha['company_id']}/extend-demo", headers=owner_h, json={"days": 15})
    assert ext.status_code == 200 and ext.json()["access_state"] == "ACTIVE_DEMO"
    a_h2 = auth_headers(client, a_user, a_pass)
    assert len(client.get("/api/v1/jobs/spreadsheet", headers=a_h2).json()["rows"]) == 1

    # 7. Manual SUSPENSION during active session -> immediately blocks session, login & sync token!
    susp = client.post(f"/api/v1/admin/clients/{beta['company_id']}/suspend", headers=owner_h, json={"reason": "Invoice pending"})
    assert susp.status_code == 200 and susp.json()["access_state"] == "SUSPENDED"
    assert client.get("/api/v1/machines", headers=b_h).status_code in (401, 403)
    assert _login(client, b_user, b_pass).status_code == 403
    assert client.get("/api/v1/sync/state", headers={"X-Sync-Token": b_tok}).status_code == 403

    # Reactivate Beta -> data still intact!
    react = client.post(f"/api/v1/admin/clients/{beta['company_id']}/reactivate", headers=owner_h, json={})
    assert react.status_code == 200 and react.json()["access_state"] == "ACTIVE_DEMO"
    b_h2 = auth_headers(client, b_user, b_pass)
    assert {j["job_order_no"] for j in client.get("/api/v1/jobs/spreadsheet", headers=b_h2).json()["rows"]} == {"BET-001"}

    # 8. Convert Demo -> Purchased (Lifetime) with 100% data preservation!
    conv = client.post(
        f"/api/v1/admin/clients/{alpha['company_id']}/convert-purchased",
        headers=owner_h,
        json={"is_lifetime": True, "note": "Paid annual enterprise"},
    )
    assert conv.status_code == 200
    assert conv.json()["access_state"] == "ACTIVE_PURCHASED"
    assert conv.json()["is_lifetime"] is True
    assert conv.json()["jobs_count"] == 1
    assert conv.json()["machines_count"] == 1
    assert {j["job_order_no"] for j in client.get("/api/v1/jobs/spreadsheet", headers=a_h2).json()["rows"]} == {"ALP-001"}
    assert client.get(f"/api/v1/jobs/{a_job_id}", headers=a_h2).json()["completed_hours"] == 5.0


def test_alembic_upgrade_preserves_legacy_default_production_data():
    """Verify backward-compatible upgrade from g7c3d4e5f601 -> h8d4e5f6a701 preserves every record under DEFAULT."""
    backend_dir = Path(__file__).resolve().parents[1]
    py_exe = backend_dir / ".venv" / "Scripts" / "python.exe"
    with tempfile.TemporaryDirectory(prefix="machinaiq_mig_") as tmp:
        db_file = Path(tmp) / "legacy.db"
        env = os.environ.copy()
        env["APP_ENV"] = "development"
        env["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
        env["SECRET_KEY"] = "mig-test-secret-key-at-least-32-chars"

        # 1. Create schema at previous revision g7c3d4e5f601
        r1 = subprocess.run([str(py_exe), "-m", "alembic", "upgrade", "g7c3d4e5f601"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
        assert r1.returncode == 0, f"alembic g7c failed: {r1.stdout}\n{r1.stderr}"

        # 2. Insert legacy records under DEFAULT company
        eng = create_engine(f"sqlite:///{db_file.as_posix()}")
        try:
            with eng.begin() as conn:
                conn.execute(text("INSERT INTO companies (code, name, timezone, default_daily_capacity_minutes, is_active, created_at, updated_at) VALUES ('DEFAULT', 'Legacy Shop', 'Asia/Kolkata', 0, 1, datetime('now'), datetime('now'))"))
                cid = conn.execute(text("SELECT id FROM companies WHERE code='DEFAULT'")).scalar()
                conn.execute(text("INSERT INTO machine_categories (company_id, code, name, sort_order, created_at, updated_at) VALUES (:c, 'VMC', 'VMC', 1, datetime('now'), datetime('now'))"), {"c": cid})
                cat_id = conn.execute(text("SELECT id FROM machine_categories LIMIT 1")).scalar()
                conn.execute(text("INSERT INTO machines (company_id, category_id, machine_code, machine_name, daily_available_minutes, operational_status, is_active, sort_order, created_at, updated_at) VALUES (:c, :cat, 'LEG-M1', 'Legacy Okuma', 1320, 'IDLE', 1, 1, datetime('now'), datetime('now'))"), {"c": cid, "cat": cat_id})
                conn.execute(text("INSERT INTO tool_jobs (company_id, job_number, serial_number, tool_name, operation_type, required_minutes, completed_minutes, remaining_minutes, setup_minutes, is_overrun, overrun_minutes, priority, status, awaiting_resume, is_urgent, sync_revision, created_at, updated_at) VALUES (:c, 'LEG-J1', '1', 'Legacy Die', 'VMC', 3000, 1200, 1800, 0, 0, 0, 'NORMAL', 'PAUSED', 0, 0, 1, datetime('now'), datetime('now'))"), {"c": cid})
                conn.execute(text("INSERT INTO application_settings (key, value, value_type, created_at, updated_at) VALUES ('csv_export_profile', 'FLATTENED', 'STRING', datetime('now'), datetime('now'))"))
                conn.execute(text("INSERT INTO audit_logs (actor_username, action, entity_type, correlation_id, created_at) VALUES ('legacy', 'LEGACY_OP', 'machine', 'cid-1', datetime('now'))"))
                conn.execute(text("INSERT INTO notifications (category, severity, title, message, is_read, created_at) VALUES ('INFO', 'INFO', 'Legacy Notif', 'Preserved', 0, datetime('now'))"))

            # 3. Upgrade to head (h8d4e5f6a701)
            r2 = subprocess.run([str(py_exe), "-m", "alembic", "upgrade", "head"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
            assert r2.returncode == 0, f"alembic head failed: {r2.stdout}\n{r2.stderr}"

            # 4. Assert 100% data preservation & DEFAULT license ACTIVE/PURCHASED/LIFETIME
            with eng.connect() as conn:
                comp = conn.execute(text("SELECT id, license_type, license_status, is_lifetime FROM companies WHERE code='DEFAULT'")).fetchone()
                assert comp is not None and comp[1] == "PURCHASED" and comp[2] == "ACTIVE" and bool(comp[3]) is True
                assert conn.execute(text("SELECT COUNT(*) FROM machines WHERE company_id=:c AND machine_code='LEG-M1'"), {"c": comp[0]}).scalar() == 1
                assert conn.execute(text("SELECT completed_minutes FROM tool_jobs WHERE company_id=:c AND job_number='LEG-J1'"), {"c": comp[0]}).scalar() == 1200
                assert conn.execute(text("SELECT company_id FROM application_settings WHERE key='csv_export_profile'")).scalar() == comp[0]
                assert conn.execute(text("SELECT company_id FROM audit_logs WHERE action='LEGACY_OP'")).scalar() == comp[0]
                assert conn.execute(text("SELECT company_id FROM notifications WHERE title='Legacy Notif'")).scalar() == comp[0]
            # Confirm second run (idempotency check) succeeds cleanly
            r3 = subprocess.run([str(py_exe), "-m", "alembic", "upgrade", "head"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
            assert r3.returncode == 0
        finally:
            eng.dispose()


def test_capacity_and_planning_tenant_isolation(client):
    """Regression test: Capacity Dashboard, Machine Capacity, Capacity Checker & Planning strictly isolate tenants."""
    owner_h = _owner_headers(client)
    _, a_user, a_pass = _create_client_workspace(client, owner_h, "CAPA", "Cap Alpha Co", "capa_admin", "DEMO", 15)
    _, b_user, b_pass = _create_client_workspace(client, owner_h, "CAPB", "Cap Beta Co", "capb_admin", "DEMO", 15)
    a_h = auth_headers(client, a_user, a_pass)
    b_h = auth_headers(client, b_user, b_pass)

    a_cat = client.post("/api/v1/machines/categories", headers=a_h, json={"code": "VMC-A", "name": "Alpha VMC"}).json()
    b_cat = client.post("/api/v1/machines/categories", headers=b_h, json={"code": "VMC-B", "name": "Beta VMC"}).json()
    a_m = client.post("/api/v1/machines", headers=a_h, json={"machine_code": "A-M1", "machine_name": "Alpha Mill", "category_id": a_cat["id"], "daily_available_hours": 20}).json()
    b_m = client.post("/api/v1/machines", headers=b_h, json={"machine_code": "B-M1", "machine_name": "Beta Mill", "category_id": b_cat["id"], "daily_available_hours": 18}).json()

    a_job = client.post("/api/v1/jobs", headers=a_h, json={"job_number": "CAPA-1", "serial_number": "1", "tool_name": "Alpha Shaft", "operation_type": "VMC", "required_hours": 30, "assigned_machine_id": a_m["id"]}).json()
    b_job = client.post("/api/v1/jobs", headers=b_h, json={"job_number": "CAPB-1", "serial_number": "1", "tool_name": "Beta Cavity", "operation_type": "VMC", "required_hours": 50, "assigned_machine_id": b_m["id"]}).json()

    # 1. Capacity Dashboard isolates machines, remaining workload & upcoming jobs
    a_dash = client.get("/api/v1/capacity/dashboard?period=monthly", headers=a_h).json()
    b_dash = client.get("/api/v1/capacity/dashboard?period=monthly", headers=b_h).json()
    assert {m["machine_code"] for m in a_dash["machine_capacity_rows"]} == {"A-M1"}
    assert {m["machine_code"] for m in b_dash["machine_capacity_rows"]} == {"B-M1"}
    assert a_dash["summary"]["remaining_job_workload_hours"] == 30.0
    assert b_dash["summary"]["remaining_job_workload_hours"] == 50.0
    assert "CAPB-1" not in json.dumps(a_dash)
    assert "CAPA-1" not in json.dumps(b_dash)

    # 2. Machine Capacity isolates machines & rejects foreign machine_id filter (empty list)
    a_mc = client.get("/api/v1/capacity/machines", headers=a_h).json()
    assert {m["machine_code"] for m in a_mc["machines"]} == {"A-M1"}
    assert "CAPB-1" not in json.dumps(a_mc)
    assert client.get(f"/api/v1/capacity/machines?machine_id={b_m['id']}", headers=a_h).json()["machines"] == []

    # 3. Capacity Checker evaluate isolates candidates & blocks foreign machine/category IDs (404)
    from datetime import date, timedelta
    d_start = date.today().isoformat()
    d_end = (date.today() + timedelta(days=10)).isoformat()
    ev_a = client.post("/api/v1/capacity/checker/evaluate", headers=a_h, json={
        "job_order": "ALPHA-FREE-TEXT-01", "required_hours": 10, "setup_hours": 0,
        "earliest_start_date": d_start, "delivery_deadline": d_end,
    })
    assert ev_a.status_code == 200
    assert {c["machine_code"] for c in ev_a.json()["candidates"]} == {"A-M1"}
    assert client.post("/api/v1/capacity/checker/evaluate", headers=a_h, json={
        "job_order": "TAMPER-M", "required_hours": 10, "selected_machine_id": b_m["id"],
        "earliest_start_date": d_start, "delivery_deadline": d_end,
    }).status_code == 404
    assert client.post("/api/v1/capacity/checker/evaluate", headers=a_h, json={
        "job_order": "TAMPER-CAT", "required_hours": 10, "category_id": b_cat["id"],
        "earliest_start_date": d_start, "delivery_deadline": d_end,
    }).status_code == 404
    assert client.post("/api/v1/capacity/checker/evaluate", headers=a_h, json={
        "job_order": "TAMPER-COMPAT", "required_hours": 10, "compatible_machine_ids": [a_m["id"], b_m["id"]],
        "earliest_start_date": d_start, "delivery_deadline": d_end,
    }).status_code == 404

    # 4. Capacity Checker accept blocks scheduling onto another company's machine or compatible_machine_ids (404)
    assert client.post("/api/v1/capacity/checker/accept", headers=a_h, json={
        "job_order": "TAMPER-ACCEPT", "required_hours": 10, "machine_id": b_m["id"], "delivery_deadline": d_end,
    }).status_code == 404
    assert client.post("/api/v1/capacity/checker/accept", headers=a_h, json={
        "job_order": "TAMPER-COMPAT-ACC", "required_hours": 10, "machine_id": a_m["id"],
        "compatible_machine_ids": [b_m["id"]], "delivery_deadline": d_end,
    }).status_code == 404

    # 5. Planning rebalance, reconcile & queue reorder block foreign IDs and never rebalance other tenants
    assert client.post("/api/v1/planning/rebalance", headers=a_h, json={"machine_id": b_m["id"]}).status_code == 404
    reb_all = client.post("/api/v1/planning/rebalance", headers=a_h, json={})
    assert reb_all.status_code == 200
    assert {m["machine_id"] for m in reb_all.json()["machines"]} == {a_m["id"]}
    assert client.post("/api/v1/planning/reconcile", headers=a_h, json={"machine_id": b_m["id"]}).status_code == 404
    assert client.post("/api/v1/planning/queue/reorder", headers=a_h, json={"machine_id": a_m["id"], "ordered_job_ids": [b_job["id"]]}).status_code == 404
