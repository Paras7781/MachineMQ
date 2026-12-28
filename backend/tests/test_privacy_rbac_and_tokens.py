"""Comprehensive security, privacy, RBAC, activation token, recovery, email verification & migration tests."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from sqlalchemy import create_engine, select, text

from app.core.database import get_session_factory
from app.models.auth import AccountToken, AuthSession, Company, User
from app.models.system import AuditLog
from app.services import email_service
from tests.conftest import auth_headers


class _MailCapture:
    def __init__(self, configured: bool = True):
        self.configured = configured
        self.sent: list[dict] = []
        self._orig_cfg = None
        self._orig_send = None

    def __enter__(self):
        self._orig_cfg = email_service.is_email_configured
        self._orig_send = email_service._send_smtp
        email_service.is_email_configured = lambda: self.configured

        def _fake_send(to_email, subject, body_text):
            if not self.configured:
                return {
                    "email_sent": False,
                    "delivery_status": "EMAIL_NOT_CONFIGURED",
                    "message": "Email delivery is not configured on this server.",
                }
            m = re.search(r"token=([A-Za-z0-9_\-]+)", body_text)
            self.sent.append({
                "to": to_email,
                "subject": subject,
                "text": body_text,
                "token": m.group(1) if m else None,
            })
            return {"email_sent": True, "delivery_status": "SENT", "message": "Email dispatched successfully."}

        email_service._send_smtp = _fake_send
        return self

    def __exit__(self, *_args):
        email_service.is_email_configured = self._orig_cfg
        email_service._send_smtp = self._orig_send


def _login(client, username: str, password: str):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def _owner_headers(client) -> dict:
    r = _login(client, "test_owner", "OwnerTestPass!9")
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _provision_and_activate(client, owner_h: dict, code: str, name: str, username: str, email: str, license_type="DEMO", days=15):
    with _MailCapture(configured=True) as mc:
        r = client.post(
            "/api/v1/admin/clients",
            headers=owner_h,
            json={
                "code": code,
                "name": name,
                "contact_email": email,
                "admin_username": username,
                "admin_email": email,
                "license_type": license_type,
                "duration_days": days,
            },
        )
    assert r.status_code == 201, r.text
    data = r.json()
    raw_token = mc.sent[-1]["token"]
    assert raw_token and raw_token not in json.dumps(data)
    password = f"{code}Priv!2026"
    act = client.post(
        "/api/v1/auth/activate",
        json={"token": raw_token, "new_password": password, "confirm_password": password},
    )
    assert act.status_code == 200, act.text
    return data["client"], data["admin_account"], password, raw_token


def test_unconfigured_smtp_is_honest_and_never_leaks_tokens(client):
    owner_h = _owner_headers(client)
    with _MailCapture(configured=False) as mc:
        r = client.post(
            "/api/v1/admin/clients",
            headers=owner_h,
            json={
                "code": "NOSMTP",
                "name": "No SMTP Pvt Ltd",
                "contact_email": "owner@nosmtp.example.com",
                "admin_username": "nosmtp_admin",
                "license_type": "DEMO",
                "duration_days": 7,
            },
        )
    assert r.status_code == 201, r.text
    body = r.json()
    assert len(mc.sent) == 0
    assert body["email_delivery"]["email_sent"] is False
    assert body["email_delivery"]["delivery_status"] == "EMAIL_NOT_CONFIGURED"
    assert "temporary_password" not in json.dumps(body)
    assert "activation_token" not in json.dumps(body)
    assert "activation_url" not in json.dumps(body)
    assert body["admin_account"]["activation_status"] == "PENDING_ACTIVATION"

    # Cannot log in while PENDING_ACTIVATION
    bad_login = _login(client, "nosmtp_admin", "Anything!123")
    assert bad_login.status_code in (401, 403)

    # Confirm DB stores ONLY SHA-256 hash, never plaintext token
    with get_session_factory()() as db:
        tok = db.scalar(select(AccountToken).where(AccountToken.user_id == body["admin_account"]["id"]))
        assert tok is not None
        assert len(tok.token_hash) == 64


def test_activation_token_lifecycle_resend_expiry_and_reuse(client):
    owner_h = _owner_headers(client)
    with _MailCapture(configured=True) as mc1:
        r = client.post(
            "/api/v1/admin/clients",
            headers=owner_h,
            json={
                "code": "TOKTEST",
                "name": "Token Test Co",
                "contact_email": "tok@example.com",
                "admin_username": "tok_admin",
                "license_type": "DEMO",
                "duration_days": 15,
            },
        )
    assert r.status_code == 201
    cid = r.json()["client"]["company_id"]
    uid = r.json()["admin_account"]["id"]
    first_token = mc1.sent[0]["token"]

    # Invalid token rejected
    assert client.post("/api/v1/auth/activate", json={"token": "invalid-token-123456", "new_password": "Password1!", "confirm_password": "Password1!"}).status_code == 400

    # Resend activation invalidates the first token
    with _MailCapture(configured=True) as mc2:
        rs = client.post(f"/api/v1/admin/clients/{cid}/users/{uid}/resend-activation", headers=owner_h)
    assert rs.status_code == 200
    second_token = mc2.sent[0]["token"]
    assert second_token != first_token
    assert client.post("/api/v1/auth/activate", json={"token": first_token, "new_password": "Password1!", "confirm_password": "Password1!"}).status_code == 400

    # Weak or mismatched password rejected (does NOT consume token)
    assert client.post("/api/v1/auth/activate", json={"token": second_token, "new_password": "Password1!", "confirm_password": "Password2!"}).status_code == 400
    assert client.post("/api/v1/auth/activate", json={"token": second_token, "new_password": "onlyletters", "confirm_password": "onlyletters"}).status_code == 400

    # Expired token rejected
    with get_session_factory()() as db:
        tok = db.scalar(select(AccountToken).where(AccountToken.user_id == uid, AccountToken.revoked_at.is_(None)))
        tok.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
    assert client.post("/api/v1/auth/activate", json={"token": second_token, "new_password": "Password1!", "confirm_password": "Password1!"}).status_code == 400

    # Fresh resend -> activate succeeds -> reuse fails!
    with _MailCapture(configured=True) as mc3:
        client.post(f"/api/v1/admin/clients/{cid}/users/{uid}/resend-activation", headers=owner_h)
    third_token = mc3.sent[0]["token"]
    ok = client.post("/api/v1/auth/activate", json={"token": third_token, "new_password": "MySecret!99", "confirm_password": "MySecret!99"})
    assert ok.status_code == 200 and ok.json()["activated"] is True

    # Reuse rejected
    reuse = client.post("/api/v1/auth/activate", json={"token": third_token, "new_password": "OtherSecret!99", "confirm_password": "OtherSecret!99"})
    assert reuse.status_code == 400

    # Resend after activation rejected
    assert client.post(f"/api/v1/admin/clients/{cid}/users/{uid}/resend-activation", headers=owner_h).status_code == 400

    # Client can now sign in with private password
    login_ok = _login(client, "tok_admin", "MySecret!99")
    assert login_ok.status_code == 200
    assert login_ok.json()["email_verified"] is True


def test_owner_privacy_blocks_operational_data_export_reset_and_client_audits(client):
    owner_h = _owner_headers(client)
    comp, admin_acc, admin_pw, _ = _provision_and_activate(
        client, owner_h, "PRIV", "Privacy Motors", "priv_admin", "priv@example.com"
    )
    a_h = auth_headers(client, "priv_admin", admin_pw)

    # Seed confidential operational records
    cat = client.post("/api/v1/machines/categories", headers=a_h, json={"code": "VMC", "name": "Secret VMC"}).json()
    mach = client.post("/api/v1/machines", headers=a_h, json={"machine_code": "PRV-1", "machine_name": "Confidential Mill", "category_id": cat["id"], "daily_available_hours": 16}).json()
    job = client.post("/api/v1/jobs", headers=a_h, json={"job_number": "TOP-SECRET-99", "serial_number": "1", "tool_name": "Proprietary Die", "operation_type": "VMC", "required_hours": 24, "assigned_machine_id": mach["id"]}).json()

    # Owner BLOCKED from operational APIs, export, and password resets
    for method, path in [
        ("GET", "/api/v1/machines"),
        ("GET", "/api/v1/jobs"),
        ("GET", "/api/v1/jobs/spreadsheet"),
        ("GET", f"/api/v1/jobs/{job['id']}"),
        ("GET", "/api/v1/planning/monthly?year=2026&month=12"),
        ("GET", "/api/v1/capacity/dashboard?period=monthly"),
        ("GET", "/api/v1/reports/history"),
        ("GET", "/api/v1/settings"),
        ("GET", "/api/v1/audit-logs"),
        ("GET", "/api/v1/workspace/users"),
        ("GET", "/api/v1/workspace/export"),
        ("GET", f"/api/v1/admin/clients/{comp['company_id']}/export"),
    ]:
        resp = client.request(method, path, headers=owner_h)
        assert resp.status_code == 403, f"Expected 403 for owner {method} {path}, got {resp.status_code}"

    # Owner password reset denied (even for valid or nonexistent IDs)
    assert client.post(f"/api/v1/admin/clients/{comp['company_id']}/users/{admin_acc['id']}/reset-password", headers=owner_h, json={}).status_code == 403
    assert client.post("/api/v1/admin/clients/999999/users/999999/reset-password", headers=owner_h, json={}).status_code == 403
    assert client.get("/api/v1/admin/clients/999999/export", headers=owner_h).status_code == 403

    # Owner Platform Audit Logs NEVER expose confidential client operational entries
    plat_logs = client.get("/api/v1/admin/audit-logs?page_size=200", headers=owner_h)
    assert plat_logs.status_code == 200
    blob = json.dumps(plat_logs.json())
    assert "TOP-SECRET-99" not in blob
    assert "Proprietary Die" not in blob
    assert "Confidential Mill" not in blob
    assert all(row["audit_scope"] == "PLATFORM" for row in plat_logs.json())

    # Client Audit Logs show ONLY CLIENT scope (never PLATFORM owner actions)
    cli_logs = client.get("/api/v1/audit-logs", headers=a_h)
    assert cli_logs.status_code == 200
    cli_data = cli_logs.json()
    cli_rows = cli_data if isinstance(cli_data, list) else cli_data.get("items", [])
    assert all(row.get("action", "") not in ("ADMIN_CLIENT_CREATED", "ADMIN_CLIENT_EXPORT_DENIED", "ADMIN_PASSWORD_RESET_DENIED") for row in cli_rows)

    # Owner overview returns aggregate counts only (no names/jobs/machines details)
    ov = client.get("/api/v1/admin/overview", headers=owner_h).json()
    assert "total_machines" in ov and "total_jobs" in ov
    assert "TOP-SECRET-99" not in json.dumps(ov)

    # Client Admin CAN self-export their own ZIP cleanly
    self_exp = client.get("/api/v1/workspace/export", headers=a_h)
    assert self_exp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(self_exp.content)) as zf:
        assert "TOP-SECRET-99" in zf.read("jobs.json").decode("utf-8")

    # Legacy shared workspace passcode endpoint permanently disabled (410)
    assert client.put("/api/v1/workspace/security", headers=a_h, json={"enabled": True, "passcode": "123456"}).status_code == 410


def test_rbac_operator_allowlist_and_employee_management(client):
    owner_h = _owner_headers(client)
    comp, _adm, admin_pw, _ = _provision_and_activate(
        client, owner_h, "RBAC", "RBAC Works", "rbac_admin", "rbac@example.com"
    )
    a_h = auth_headers(client, "rbac_admin", admin_pw)

    # Seed machine + job
    cat = client.post("/api/v1/machines/categories", headers=a_h, json={"code": "MILL", "name": "Milling"}).json()
    m = client.post("/api/v1/machines", headers=a_h, json={"machine_code": "OP-M1", "machine_name": "Operator Mill", "category_id": cat["id"], "daily_available_hours": 16}).json()
    job = client.post("/api/v1/jobs", headers=a_h, json={"job_number": "OP-J1", "serial_number": "1", "tool_name": "Bracket", "operation_type": "Milling", "required_hours": 8, "assigned_machine_id": m["id"]}).json()

    # Client Admin cannot escalate employee to SUPER_ADMIN
    esc = client.post(
        "/api/v1/workspace/users",
        headers=a_h,
        json={"username": "evil_super", "full_name": "Evil", "email": "evil@example.com", "role": "SUPER_ADMIN"},
    )
    assert esc.status_code == 400

    # Client Admin creates OPERATOR -> private activation link
    with _MailCapture(configured=True) as mc:
        cr = client.post(
            "/api/v1/workspace/users",
            headers=a_h,
            json={"username": "op_user1", "full_name": "Shop Operator", "email": "op1@example.com", "role": "OPERATOR"},
        )
    assert cr.status_code == 201, cr.text
    op_id = cr.json()["user"]["id"]
    op_tok = mc.sent[0]["token"]
    assert client.post("/api/v1/auth/activate", json={"token": op_tok, "new_password": "Operator!123", "confirm_password": "Operator!123"}).status_code == 200
    op_h = auth_headers(client, "op_user1", "Operator!123")

    # ALLOWED routes for OPERATOR
    assert client.get("/api/v1/dashboard/overview?year=2026&month=12", headers=op_h).status_code == 200
    assert client.get("/api/v1/machines", headers=op_h).status_code == 200
    assert client.get(f"/api/v1/machines/{m['id']}/queue", headers=op_h).status_code == 200
    assert client.get(f"/api/v1/machines/{m['id']}/history", headers=op_h).status_code == 200
    assert client.get("/api/v1/jobs", headers=op_h).status_code == 200
    assert client.get(f"/api/v1/jobs/{job['id']}", headers=op_h).status_code == 200
    assert client.get("/api/v1/notifications", headers=op_h).status_code == 200
    assert client.get("/api/v1/events/since?last_id=0", headers=op_h).status_code == 200
    assert client.get("/api/v1/auth/sessions", headers=op_h).status_code == 200

    # Execution workflow works for OPERATOR
    assert client.post(f"/api/v1/jobs/{job['id']}/start", headers=op_h, json={"machine_id": m["id"]}).status_code == 200
    assert client.post(f"/api/v1/jobs/{job['id']}/pause", headers=op_h, json={"pause_reason": "Tea break", "safe_stop_confirmed": True}).status_code == 200
    assert client.post(f"/api/v1/jobs/{job['id']}/resume", headers=op_h, json={"operator_confirmed": True}).status_code == 200

    # DENIED (403 fail-closed) routes for OPERATOR
    for method, path, body in [
        ("POST", "/api/v1/machines", {"machine_code": "HACK", "machine_name": "Hack", "category_id": cat["id"], "daily_available_hours": 10}),
        ("DELETE", f"/api/v1/machines/{m['id']}", None),
        ("POST", "/api/v1/jobs", {"job_number": "HACK-J", "tool_name": "Hack"}),
        ("PATCH", f"/api/v1/jobs/{job['id']}", {"required_hours": 999}),
        ("DELETE", f"/api/v1/jobs/{job['id']}", None),
        ("GET", "/api/v1/jobs/spreadsheet", None),
        ("POST", "/api/v1/jobs/spreadsheet/batch-save", {"rows": []}),
        ("GET", "/api/v1/planning/monthly?year=2026&month=12", None),
        ("GET", "/api/v1/capacity/dashboard?period=monthly", None),
        ("GET", "/api/v1/capacity/machines", None),
        ("GET", "/api/v1/calendar/shifts", None),
        ("GET", "/api/v1/reports/history", None),
        ("POST", "/api/v1/reports/generate", {"planning_year": 2026, "planning_month": 12}),
        ("GET", "/api/v1/settings", None),
        ("PUT", "/api/v1/settings", {"settings": {}}),
        ("GET", "/api/v1/audit-logs", None),
        ("GET", "/api/v1/workspace/users", None),
        ("GET", "/api/v1/workspace/export", None),
        ("GET", "/api/v1/sync/clients", None),
        ("GET", "/api/v1/admin/clients", None),
    ]:
        r = client.request(method, path, headers=op_h, json=body)
        assert r.status_code == 403, f"Expected 403 for OPERATOR {method} {path}, got {r.status_code}"

    # Client Admin deactivates operator -> active session immediately invalidated!
    deact = client.patch(f"/api/v1/workspace/users/{op_id}", headers=a_h, json={"is_active": False})
    assert deact.status_code == 200 and deact.json()["is_active"] is False
    assert client.get("/api/v1/machines", headers=op_h).status_code in (401, 403)
    assert _login(client, "op_user1", "Operator!123").status_code == 403

    # Last active Client Admin cannot deactivate self
    me_id = client.get("/api/v1/auth/me", headers=a_h).json()["id"]
    assert client.patch(f"/api/v1/workspace/users/{me_id}", headers=a_h, json={"is_active": False}).status_code == 400
    assert client.patch(f"/api/v1/workspace/users/{me_id}", headers=a_h, json={"role": "OPERATOR"}).status_code == 400


def test_password_change_forgot_reset_email_verify_and_sessions(client):
    owner_h = _owner_headers(client)
    _comp, _adm, pw1, _ = _provision_and_activate(
        client, owner_h, "AUTH", "Auth Flows Co", "auth_admin", "old@auth.example.com"
    )
    # Create two concurrent sessions
    h1 = auth_headers(client, "auth_admin", pw1)
    h2 = auth_headers(client, "auth_admin", pw1)
    sess_list = client.get("/api/v1/auth/sessions", headers=h1).json()
    assert len(sess_list) == 2
    assert sum(1 for s in sess_list if s["is_current"]) == 1

    # Change password revokes OTHER session (h2), keeps current (h1)
    assert client.post("/api/v1/auth/change-password", headers=h1, json={"current_password": "wrong", "new_password": "NewPass!2026", "confirm_password": "NewPass!2026"}).status_code == 400
    assert client.post("/api/v1/auth/change-password", headers=h1, json={"current_password": pw1, "new_password": "NewPass!2026", "confirm_password": "Mismatch!2026"}).status_code == 400
    cp = client.post("/api/v1/auth/change-password", headers=h1, json={"current_password": pw1, "new_password": "NewPass!2026", "confirm_password": "NewPass!2026"})
    assert cp.status_code == 200 and cp.json()["revoked_other_sessions"] == 1
    assert client.get("/api/v1/auth/me", headers=h1).status_code == 200
    assert client.get("/api/v1/auth/me", headers=h2).status_code == 401

    # Forgot password returns identical generic 200 for unknown and known email
    with _MailCapture(configured=True) as mc:
        r_unknown = client.post("/api/v1/auth/forgot-password", json={"email": "nobody@unknown.example.com"})
        r_known = client.post("/api/v1/auth/forgot-password", json={"email": "old@auth.example.com"})
    assert r_unknown.status_code == 200 and r_known.status_code == 200
    assert r_unknown.json() == r_known.json()
    assert len(mc.sent) == 1
    reset_tok = mc.sent[0]["token"]

    # Reset password revokes ALL existing sessions (including h1!)
    rst = client.post("/api/v1/auth/reset-password", json={"token": reset_tok, "new_password": "ResetPass!77", "confirm_password": "ResetPass!77"})
    assert rst.status_code == 200 and rst.json()["revoked_sessions"] >= 1
    assert client.get("/api/v1/auth/me", headers=h1).status_code == 401
    assert client.post("/api/v1/auth/reset-password", json={"token": reset_tok, "new_password": "Again!77", "confirm_password": "Again!77"}).status_code == 400

    # Sign back in with reset password -> verified email change
    h3 = auth_headers(client, "auth_admin", "ResetPass!77")
    assert client.post("/api/v1/auth/request-email-change", headers=h3, json={"current_password": "wrong", "new_email": "new@auth.example.com"}).status_code == 400
    with _MailCapture(configured=True) as mc_em:
        req_em = client.post("/api/v1/auth/request-email-change", headers=h3, json={"current_password": "ResetPass!77", "new_email": "new@auth.example.com"})
    assert req_em.status_code == 200 and req_em.json()["pending_email"] == "new@auth.example.com"
    # Old email stays active until verified!
    assert client.get("/api/v1/auth/me", headers=h3).json()["email"] == "old@auth.example.com"
    em_tok = mc_em.sent[0]["token"]
    ver = client.post("/api/v1/auth/verify-email", json={"token": em_tok})
    assert ver.status_code == 200 and ver.json()["email"] == "new@auth.example.com"
    me_after = client.get("/api/v1/auth/me", headers=h3).json()
    assert me_after["email"] == "new@auth.example.com" and me_after["pending_email"] is None and me_after["email_verified"] is True

    # Revoke single session & revoke others
    h4 = auth_headers(client, "auth_admin", "ResetPass!77")
    sessions = client.get("/api/v1/auth/sessions", headers=h3).json()
    other_id = next(s["id"] for s in sessions if not s["is_current"])
    assert client.delete(f"/api/v1/auth/sessions/{other_id}", headers=h3).status_code == 200
    assert client.get("/api/v1/auth/me", headers=h4).status_code == 401


def test_alembic_i9_migration_preserves_existing_users_and_audit_scopes():
    """Verify non-destructive upgrade h8d4e5f6a701 -> i9e5f6a7b801 -> downgrade -> upgrade."""
    backend_dir = Path(__file__).resolve().parents[1]
    py_exe = backend_dir / ".venv" / "Scripts" / "python.exe"
    with tempfile.TemporaryDirectory(prefix="machinaiq_i9_") as tmp:
        db_file = Path(tmp) / "i9.db"
        env = os.environ.copy()
        env["APP_ENV"] = "development"
        env["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
        env["SECRET_KEY"] = "mig-test-secret-key-at-least-32-chars"

        r1 = subprocess.run([str(py_exe), "-m", "alembic", "upgrade", "h8d4e5f6a701"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
        assert r1.returncode == 0, f"{r1.stdout}\n{r1.stderr}"

        eng = create_engine(f"sqlite:///{db_file.as_posix()}")
        try:
            with eng.begin() as conn:
                conn.execute(text("INSERT INTO companies (code, name, timezone, default_daily_capacity_minutes, is_active, license_type, license_status, is_lifetime, retention_days, created_at, updated_at) VALUES ('DEFAULT', 'Legacy Co', 'Asia/Kolkata', 0, 1, 'PURCHASED', 'ACTIVE', 1, 90, datetime('now'), datetime('now'))"))
                cid = conn.execute(text("SELECT id FROM companies WHERE code='DEFAULT'")).scalar()
                conn.execute(text("INSERT INTO users (company_id, employee_id, username, full_name, password_hash, is_super_admin, is_active, must_change_password, failed_login_attempts, created_at, updated_at) VALUES (:c, 'ADM-1', 'owner_leg', 'Owner', 'hash1', 1, 1, 0, 0, datetime('now'), datetime('now'))"), {"c": cid})
                conn.execute(text("INSERT INTO users (company_id, employee_id, username, full_name, password_hash, is_super_admin, is_active, must_change_password, failed_login_attempts, created_at, updated_at) VALUES (:c, 'CLI-1', 'client_leg', 'Client', 'hash2', 0, 1, 0, 0, datetime('now'), datetime('now'))"), {"c": cid})
                conn.execute(text("INSERT INTO audit_logs (company_id, actor_username, action, entity_type, correlation_id, created_at) VALUES (:c, 'owner_leg', 'ADMIN_CLIENT_CREATED', 'company', 'c1', datetime('now'))"), {"c": cid})
                conn.execute(text("INSERT INTO audit_logs (company_id, actor_username, action, entity_type, correlation_id, created_at) VALUES (:c, 'client_leg', 'JOB_CREATE', 'job', 'c2', datetime('now'))"), {"c": cid})

            # Upgrade to head (i9e5f6a7b801)
            r2 = subprocess.run([str(py_exe), "-m", "alembic", "upgrade", "head"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
            assert r2.returncode == 0, f"{r2.stdout}\n{r2.stderr}"

            with eng.connect() as conn:
                o_row = conn.execute(text("SELECT role, activation_status FROM users WHERE username='owner_leg'")).fetchone()
                c_row = conn.execute(text("SELECT role, activation_status FROM users WHERE username='client_leg'")).fetchone()
                assert o_row == ("SUPER_ADMIN", "ACTIVE")
                assert c_row == ("CLIENT_ADMIN", "ACTIVE")
                s_admin = conn.execute(text("SELECT audit_scope FROM audit_logs WHERE action='ADMIN_CLIENT_CREATED'")).scalar()
                s_job = conn.execute(text("SELECT audit_scope FROM audit_logs WHERE action='JOB_CREATE'")).scalar()
                assert s_admin == "PLATFORM"
                assert s_job == "CLIENT"
                assert conn.execute(text("SELECT COUNT(*) FROM account_tokens")).scalar() == 0

            # Downgrade back to h8d4e5f6a701 and re-upgrade (repeatability)
            r3 = subprocess.run([str(py_exe), "-m", "alembic", "downgrade", "h8d4e5f6a701"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
            assert r3.returncode == 0, f"{r3.stdout}\n{r3.stderr}"
            r4 = subprocess.run([str(py_exe), "-m", "alembic", "upgrade", "head"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
            assert r4.returncode == 0, f"{r4.stdout}\n{r4.stderr}"
        finally:
            eng.dispose()


def test_real_local_smtp_activation_and_recovery_delivery(client):
    """Verify actual smtplib email transmission over TCP to an isolated local loopback SMTP sink."""
    import email
    import socket
    import threading
    from app.core.config import get_settings

    received_messages: list[str] = []
    ready = threading.Event()
    stop_flag = threading.Event()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    srv.settimeout(0.2)
    smtp_port = srv.getsockname()[1]

    def _serve_smtp():
        ready.set()
        while not stop_flag.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.sendall(b"220 localhost MachinaIQ-Test-SMTP\r\n")
                buf = b""
                in_data = False
                data_lines: list[bytes] = []
                while True:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\r\n" in buf:
                        line, buf = buf.split(b"\r\n", 1)
                        if in_data:
                            if line == b".":
                                in_data = False
                                received_messages.append(b"\r\n".join(data_lines).decode("utf-8", errors="replace"))
                                data_lines = []
                                conn.sendall(b"250 OK\r\n")
                            else:
                                data_lines.append(line[1:] if line.startswith(b"..") else line)
                        else:
                            upper = line.upper()
                            if upper.startswith(b"EHLO") or upper.startswith(b"HELO"):
                                conn.sendall(b"250-localhost\r\n250 OK\r\n")
                            elif upper.startswith(b"MAIL FROM") or upper.startswith(b"RCPT TO"):
                                conn.sendall(b"250 OK\r\n")
                            elif upper.startswith(b"DATA"):
                                in_data = True
                                conn.sendall(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                            elif upper.startswith(b"QUIT"):
                                conn.sendall(b"221 Bye\r\n")
                                break
                            else:
                                conn.sendall(b"250 OK\r\n")

    t = threading.Thread(target=_serve_smtp, daemon=True)
    t.start()
    ready.wait(timeout=3)

    s = get_settings()
    saved = (s.SMTP_HOST, s.SMTP_PORT, s.SMTP_USE_TLS, s.SMTP_USE_SSL, s.SMTP_USERNAME, s.SMTP_PASSWORD, s.SMTP_FROM_EMAIL, s.APP_PUBLIC_URL)
    s.SMTP_HOST = "127.0.0.1"
    s.SMTP_PORT = smtp_port
    s.SMTP_USE_TLS = False
    s.SMTP_USE_SSL = False
    s.SMTP_USERNAME = ""
    s.SMTP_PASSWORD = ""
    s.SMTP_FROM_EMAIL = "noreply@machinaiq.test"
    s.APP_PUBLIC_URL = "https://machinemq.onrender.com"

    try:
        owner_h = _owner_headers(client)
        r = client.post(
            "/api/v1/admin/clients",
            headers=owner_h,
            json={
                "code": "SMTPSINK",
                "name": "SMTP Sink Works",
                "contact_email": "sink@example.test",
                "admin_username": "sink_admin",
                "license_type": "DEMO",
                "duration_days": 14,
            },
        )
        assert r.status_code == 201, r.text
        assert r.json()["email_delivery"]["email_sent"] is True
        assert r.json()["email_delivery"]["delivery_status"] == "SENT"
        assert len(received_messages) == 1
        act_msg = email.message_from_string(received_messages[0])
        act_body = act_msg.get_payload(decode=True).decode("utf-8") if act_msg.is_multipart() is False else ""
        assert "https://machinemq.onrender.com/activate?token=" in act_body
        act_tok = re.search(r"/activate\?token=([A-Za-z0-9_\-]+)", act_body).group(1)

        # Complete activation using real emailed token
        act_res = client.post("/api/v1/auth/activate", json={"token": act_tok, "new_password": "SinkUser!2026", "confirm_password": "SinkUser!2026"})
        assert act_res.status_code == 200, act_res.text

        # Trigger real password recovery email
        fp = client.post("/api/v1/auth/forgot-password", json={"email": "sink@example.test"})
        assert fp.status_code == 200 and fp.json()["email_delivery_configured"] is True
        assert len(received_messages) == 2
        rst_msg = email.message_from_string(received_messages[1])
        rst_body = rst_msg.get_payload(decode=True).decode("utf-8")
        assert "https://machinemq.onrender.com/reset-password?token=" in rst_body
        rst_tok = re.search(r"/reset-password\?token=([A-Za-z0-9_\-]+)", rst_body).group(1)

        rst_res = client.post("/api/v1/auth/reset-password", json={"token": rst_tok, "new_password": "SinkReset!99", "confirm_password": "SinkReset!99"})
        assert rst_res.status_code == 200
        assert _login(client, "sink_admin", "SinkUser!2026").status_code == 401
        assert _login(client, "sink_admin", "SinkReset!99").status_code == 200
    finally:
        stop_flag.set()
        srv.close()
        t.join(timeout=2)
        (s.SMTP_HOST, s.SMTP_PORT, s.SMTP_USE_TLS, s.SMTP_USE_SSL, s.SMTP_USERNAME, s.SMTP_PASSWORD, s.SMTP_FROM_EMAIL, s.APP_PUBLIC_URL) = saved


def test_owner_cannot_add_users_redirect_email_read_legacy_audits_or_reset_via_bootstrap(client):
    from app.services.bootstrap_service import ensure_system_baseline
    from app.core.config import get_settings

    owner_h = _owner_headers(client)
    comp, admin_acc, admin_pw, _ = _provision_and_activate(
        client, owner_h, "HARDEN", "Hardened Mfg", "harden_admin", "legit@harden.example.com"
    )
    a_h = auth_headers(client, "harden_admin", admin_pw)

    # 1. Super Admin CANNOT create an additional admin/user inside an existing client workspace (403)
    add_u = client.post(
        f"/api/v1/admin/clients/{comp['company_id']}/users",
        headers=owner_h,
        json={"username": "rogue_admin", "full_name": "Rogue", "email": "attacker@evil.example.com", "role": "CLIENT_ADMIN"},
    )
    assert add_u.status_code == 403

    # 2. Super Admin PATCH user ignores email/role/password tampering
    client.patch(
        f"/api/v1/admin/clients/{comp['company_id']}/users/{admin_acc['id']}",
        headers=owner_h,
        json={"is_active": True, "email": "attacker@evil.example.com", "role": "SUPER_ADMIN", "password": "hacked"},
    )
    me = client.get("/api/v1/auth/me", headers=a_h).json()
    assert me["email"] == "legit@harden.example.com"
    assert me["role"] == "CLIENT_ADMIN"

    # 3. Historical/malformed audit row with JOB_CREATE marked PLATFORM or NULL company_id MUST NOT leak
    with get_session_factory()() as db:
        db.add(AuditLog(
            company_id=None,
            audit_scope="PLATFORM",
            actor_username="legacy_user",
            action="JOB_CREATE",
            entity_type="tool_job",
            updated_values_json=json.dumps({"tool_name": "ULTRA_CONFIDENTIAL_DIE", "customer": "SecretCorp"}),
            reason="Legacy operational row",
            correlation_id="legacy-cid-1",
        ))
        db.add(AuditLog(
            company_id=comp["company_id"],
            audit_scope="PLATFORM",
            actor_username="test_owner",
            action="ADMIN_CLIENT_UPDATED",
            entity_type="company",
            updated_values_json=json.dumps({"name": "Hardened Mfg", "tool_name": "MUST_BE_STRIPPED"}),
            reason="Updated metadata",
            correlation_id="legacy-cid-2",
        ))
        db.commit()

    plat = client.get("/api/v1/admin/audit-logs?page_size=200", headers=owner_h)
    assert plat.status_code == 200
    blob = json.dumps(plat.json())
    assert "ULTRA_CONFIDENTIAL_DIE" not in blob
    assert "SecretCorp" not in blob
    assert "MUST_BE_STRIPPED" not in blob

    # 4. Restarting bootstrap NEVER resets existing client or owner credentials!
    s = get_settings()
    orig_def_u, orig_def_p = s.DEFAULT_CLIENT_USERNAME, s.DEFAULT_CLIENT_PASSWORD
    orig_own_u, orig_own_p = s.OWNER_ADMIN_USERNAME, s.OWNER_ADMIN_PASSWORD
    try:
        s.DEFAULT_CLIENT_USERNAME = "default_client"
        s.DEFAULT_CLIENT_PASSWORD = "OriginalDefault!9"
        s.OWNER_ADMIN_USERNAME = "test_owner"
        s.OWNER_ADMIN_PASSWORD = "OwnerTestPass!9"

        # Change default_client password privately
        d_h = auth_headers(client, "default_client", "ClientTestPass!9")
        ch = client.post("/api/v1/auth/change-password", headers=d_h, json={"current_password": "ClientTestPass!9", "new_password": "RotatedClient!99", "confirm_password": "RotatedClient!99"})
        assert ch.status_code == 200, ch.text

        # Simulate server restart calling ensure_system_baseline()
        with get_session_factory()() as db:
            ensure_system_baseline(db)
            db.commit()

        assert _login(client, "default_client", "ClientTestPass!9").status_code == 401
        assert _login(client, "default_client", "OriginalDefault!9").status_code == 401
        assert _login(client, "default_client", "RotatedClient!99").status_code == 200
    finally:
        s.DEFAULT_CLIENT_USERNAME, s.DEFAULT_CLIENT_PASSWORD = orig_def_u, orig_def_p
        s.OWNER_ADMIN_USERNAME, s.OWNER_ADMIN_PASSWORD = orig_own_u, orig_own_p


def test_brevo_https_api_provider_activation_recovery_email_verify_and_errors(client, caplog):
    """Verify Brevo v3 HTTPS API payload format, full token flows, timeouts, error statuses & zero secret logging."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import logging
    import threading
    import time
    from app.core.config import get_settings

    captured_reqs: list[dict] = []
    mode = {"status": 201, "delay": 0.0}

    class _BrevoHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            captured_reqs.append({
                "path": self.path,
                "api_key": self.headers.get("api-key"),
                "content_type": self.headers.get("Content-Type"),
                "body": json.loads(raw),
            })
            if mode["delay"] > 0:
                time.sleep(mode["delay"])
            self.send_response(mode["status"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if 200 <= mode["status"] < 300:
                self.wfile.write(b'{"messageId":"<mock@brevo.test>"}')
            else:
                self.wfile.write(b'{"code":"unauthorized","message":"sensitive-provider-echo"}')

    httpd = HTTPServer(("127.0.0.1", 0), _BrevoHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()

    s = get_settings()
    saved = (
        s.EMAIL_PROVIDER,
        s.BREVO_API_KEY,
        s.BREVO_API_URL,
        s.EMAIL_FROM_EMAIL,
        s.EMAIL_FROM_NAME,
        s.EMAIL_TIMEOUT_SECONDS,
        s.APP_PUBLIC_URL,
    )
    test_api_key = "xkeysib-TEST-SECRET-API-KEY-DO-NOT-LOG"
    s.EMAIL_PROVIDER = "brevo_api"
    s.BREVO_API_KEY = test_api_key
    s.BREVO_API_URL = f"http://127.0.0.1:{port}/v3/smtp/email"
    s.EMAIL_FROM_EMAIL = "noreply@machinaiq.test"
    s.EMAIL_FROM_NAME = "MachinaIQ Test"
    s.EMAIL_TIMEOUT_SECONDS = 3
    s.APP_PUBLIC_URL = "https://machinemq.onrender.com"

    try:
        caplog.set_level(logging.WARNING)
        owner_h = _owner_headers(client)

        # 1. Activation email sent via Brevo HTTPS JSON API
        r = client.post(
            "/api/v1/admin/clients",
            headers=owner_h,
            json={
                "code": "BREVO",
                "name": "Brevo Precision Pvt Ltd",
                "contact_email": "brevo.client@example.test",
                "admin_username": "brevo_admin",
                "license_type": "DEMO",
                "duration_days": 14,
            },
        )
        assert r.status_code == 201, r.text
        deliv = r.json()["email_delivery"]
        assert deliv["email_sent"] is True
        assert deliv["delivery_status"] == "SENT"
        assert deliv["provider"] == "brevo_api"
        assert test_api_key not in json.dumps(r.json())

        assert len(captured_reqs) == 1
        req1 = captured_reqs[0]
        assert req1["path"] == "/v3/smtp/email"
        assert req1["api_key"] == test_api_key
        assert req1["content_type"] == "application/json"
        assert req1["body"]["sender"] == {"name": "MachinaIQ Test", "email": "noreply@machinaiq.test"}
        assert req1["body"]["to"] == [{"email": "brevo.client@example.test"}]
        act_tok = re.search(r"https://machinemq\.onrender\.com/activate\?token=([A-Za-z0-9_\-]+)", req1["body"]["textContent"]).group(1)
        assert act_tok not in json.dumps(r.json())

        assert client.post("/api/v1/auth/activate", json={"token": act_tok, "new_password": "BrevoPass!2026", "confirm_password": "BrevoPass!2026"}).status_code == 200

        # 2. Password reset via Brevo API
        fp = client.post("/api/v1/auth/forgot-password", json={"email": "brevo.client@example.test"})
        assert fp.status_code == 200 and fp.json()["email_delivery_configured"] is True
        assert len(captured_reqs) == 2
        rst_tok = re.search(r"/reset-password\?token=([A-Za-z0-9_\-]+)", captured_reqs[1]["body"]["textContent"]).group(1)
        assert client.post("/api/v1/auth/reset-password", json={"token": rst_tok, "new_password": "BrevoReset!99", "confirm_password": "BrevoReset!99"}).status_code == 200

        # 3. Email verification via Brevo API
        bh = auth_headers(client, "brevo_admin", "BrevoReset!99")
        ev = client.post("/api/v1/auth/request-email-change", headers=bh, json={"current_password": "BrevoReset!99", "new_email": "new.brevo@example.test"})
        assert ev.status_code == 200 and ev.json()["email_sent"] is True
        ver_tok = re.search(r"/verify-email\?token=([A-Za-z0-9_\-]+)", captured_reqs[2]["body"]["textContent"]).group(1)
        assert client.post("/api/v1/auth/verify-email", json={"token": ver_tok}).status_code == 200
        assert client.get("/api/v1/auth/me", headers=bh).json()["email"] == "new.brevo@example.test"

        # 4. Auth failure (HTTP 401), rate limit (429), insecure non-local HTTP URL, and missing API key
        mode["status"] = 401
        res_401 = email_service._send_brevo_api("secret.rcpt@example.test", "Subj", "https://machinemq.onrender.com/activate?token=SECRET_TOK_401")
        assert res_401["email_sent"] is False and res_401["delivery_status"] == "DELIVERY_FAILED"
        assert "authentication failed" in res_401["message"].lower()

        mode["status"] = 429
        res_429 = email_service._send_brevo_api("secret.rcpt@example.test", "Subj", "body")
        assert res_429["email_sent"] is False and "rate limit" in res_429["message"].lower()

        mode["status"] = 201
        mode["delay"] = 3.6
        res_to = email_service._send_brevo_api("secret.rcpt@example.test", "Subj", "body")
        assert res_to["email_sent"] is False and res_to["delivery_status"] == "DELIVERY_FAILED"
        mode["delay"] = 0.0

        s.BREVO_API_URL = "http://api.brevo.com/v3/smtp/email"
        res_http = email_service._send_brevo_api("secret.rcpt@example.test", "Subj", "body")
        assert res_http["email_sent"] is False and "https" in res_http["message"].lower()

        s.BREVO_API_URL = f"http://127.0.0.1:{port}/v3/smtp/email"
        s.BREVO_API_KEY = ""
        res_nocfg = email_service._dispatch_email("secret.rcpt@example.test", "Subj", "body")
        assert res_nocfg["email_sent"] is False and res_nocfg["delivery_status"] == "EMAIL_NOT_CONFIGURED"

        # 5. Confirm zero secrets, tokens, or recipient emails leaked into logs!
        log_blob = caplog.text
        assert test_api_key not in log_blob
        assert act_tok not in log_blob
        assert rst_tok not in log_blob
        assert ver_tok not in log_blob
        assert "SECRET_TOK_401" not in log_blob
        assert "secret.rcpt@example.test" not in log_blob
        assert "sensitive-provider-echo" not in log_blob
    finally:
        httpd.shutdown()
        httpd.server_close()
        t.join(timeout=2)
        (
            s.EMAIL_PROVIDER,
            s.BREVO_API_KEY,
            s.BREVO_API_URL,
            s.EMAIL_FROM_EMAIL,
            s.EMAIL_FROM_NAME,
            s.EMAIL_TIMEOUT_SECONDS,
            s.APP_PUBLIC_URL,
        ) = saved
