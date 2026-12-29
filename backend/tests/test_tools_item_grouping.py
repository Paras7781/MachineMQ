"""Comprehensive tests for Tools, Item Descriptions, and Manual Job Item Grouping."""
from __future__ import annotations

from datetime import date, timedelta
import os
from pathlib import Path
import re
import subprocess
import tempfile

from sqlalchemy import create_engine, text

from app.services import email_service
from tests.conftest import auth_headers

EXPECTED_EIGHT_DESCRIPTIONS = [
    "Lower casting",
    "Upper casting",
    "Blank holder",
    "Lower buck",
    "Upper buck",
    "Lower die with D2",
    "Upper die with D2",
    "Blank holder with D2",
]


def _owner_headers(client) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": "test_owner", "password": "OwnerTestPass!9"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _create_and_activate_client(client, owner_h: dict, code: str, name: str, username: str, email: str):
    captured = {}
    orig_cfg, orig_send = email_service.is_email_configured, email_service._send_smtp
    email_service.is_email_configured = lambda: True

    def _cap(to_email, subject, body_text):
        captured["token"] = re.search(r"token=([A-Za-z0-9_\-]+)", body_text).group(1)
        return {"email_sent": True, "delivery_status": "SENT", "message": "ok"}

    email_service._send_smtp = _cap
    try:
        r = client.post(
            "/api/v1/admin/clients",
            headers=owner_h,
            json={
                "code": code,
                "name": name,
                "contact_email": email,
                "admin_username": username,
                "license_type": "DEMO",
                "duration_days": 15,
            },
        )
    finally:
        email_service.is_email_configured = orig_cfg
        email_service._send_smtp = orig_send

    assert r.status_code == 201, r.text
    pw = f"{code}Pass!2026"
    assert client.post("/api/v1/auth/activate", json={"token": captured["token"], "new_password": pw, "confirm_password": pw}).status_code == 200
    return r.json()["client"], auth_headers(client, username, pw)


def test_default_seed_draw_eight_descriptions_zero_groups_and_isolation(client):
    def_h = auth_headers(client, "default_client", "ClientTestPass!9")
    tree = client.get("/api/v1/tools-catalog/tree", headers=def_h)
    assert tree.status_code == 200, tree.text
    tools = tree.json()["tools"]
    assert [t["name"] for t in tools] == ["Draw"]
    assert [d["name"] for d in tools[0]["descriptions"]] == EXPECTED_EIGHT_DESCRIPTIONS
    assert len(tools[0]["descriptions"]) == 8

    # ZERO pre-created groups!
    assert client.get("/api/v1/tools-catalog/groups", headers=def_h).json()["groups"] == []

    # Non-DEFAULT tenant starts empty (zero leakage)
    owner_h = _owner_headers(client)
    _beta, beta_h = _create_and_activate_client(client, owner_h, "BETAT", "Beta Tooling", "betat_adm", "betat@example.test")
    assert client.get("/api/v1/tools-catalog/tree", headers=beta_h).json()["tools"] == []
    assert client.get("/api/v1/tools-catalog/groups", headers=beta_h).json()["groups"] == []


def test_tools_descriptions_duplicates_filtering_and_rbac(client):
    def_h = auth_headers(client, "default_client", "ClientTestPass!9")
    owner_h = _owner_headers(client)

    # RBAC: Super Admin DENIED (403)
    assert client.get("/api/v1/tools-catalog/tree", headers=owner_h).status_code == 403
    assert client.post("/api/v1/tools-catalog/tools", headers=owner_h, json={"name": "Nope"}).status_code == 403
    assert client.get("/api/v1/tools-catalog/groups", headers=owner_h).status_code == 403

    # Operator DENIED (403)
    captured = {}
    orig_cfg, orig_send = email_service.is_email_configured, email_service._send_smtp
    email_service.is_email_configured = lambda: True

    def _cap(to_email, subject, body_text):
        captured["token"] = re.search(r"token=([A-Za-z0-9_\-]+)", body_text).group(1)
        return {"email_sent": True, "delivery_status": "SENT", "message": "ok"}

    email_service._send_smtp = _cap
    try:
        op_r = client.post("/api/v1/workspace/users", headers=def_h, json={"username": "op_grp", "full_name": "Op", "email": "opgrp@example.test", "role": "OPERATOR"})
    finally:
        email_service.is_email_configured = orig_cfg
        email_service._send_smtp = orig_send
    assert op_r.status_code == 201
    assert client.post("/api/v1/auth/activate", json={"token": captured["token"], "new_password": "OpGrp!2026", "confirm_password": "OpGrp!2026"}).status_code == 200
    op_h = auth_headers(client, "op_grp", "OpGrp!2026")
    assert client.get("/api/v1/tools-catalog/tree", headers=op_h).status_code == 403
    assert client.post("/api/v1/tools-catalog/groups", headers=op_h, json={"job_order_no": "JO-1", "name": "A1", "job_ids": []}).status_code == 403

    # Duplicate checks (case + whitespace)
    assert client.post("/api/v1/tools-catalog/tools", headers=def_h, json={"name": "  dRaW  "}).status_code == 409
    assert client.post("/api/v1/tools-catalog/tools", headers=def_h, json={"name": "   "}).status_code == 400
    draw_id = client.get("/api/v1/tools-catalog/tree", headers=def_h).json()["tools"][0]["id"]
    assert client.post("/api/v1/tools-catalog/descriptions", headers=def_h, json={"tool_id": draw_id, "name": "LOWER   CASTING"}).status_code == 409

    # Add new tool "Trim" + descriptions under Trim
    trim = client.post("/api/v1/tools-catalog/tools", headers=def_h, json={"name": "  Trim  "})
    assert trim.status_code == 201 and trim.json()["name"] == "Trim"
    trim_id = trim.json()["id"]
    assert client.post("/api/v1/tools-catalog/descriptions", headers=def_h, json={"tool_id": trim_id, "name": "Trim blade"}).status_code == 201
    # Same description name allowed under a DIFFERENT tool!
    assert client.post("/api/v1/tools-catalog/descriptions", headers=def_h, json={"tool_id": trim_id, "name": "Lower casting"}).status_code == 201

    # Trim descriptions MUST NOT appear under Draw
    tree = client.get("/api/v1/tools-catalog/tree", headers=def_h).json()["tools"]
    draw_descs = [d["name"] for d in next(t for t in tree if t["name"] == "Draw")["descriptions"]]
    assert "Trim blade" not in draw_descs and len(draw_descs) == 8

    # Cross-tenant isolation
    _iso, iso_h = _create_and_activate_client(client, owner_h, "ISOT", "Iso Tools", "isot_adm", "isot@example.test")
    assert client.post("/api/v1/tools-catalog/descriptions", headers=iso_h, json={"tool_id": draw_id, "name": "Steal"}).status_code == 404


def test_manual_grouping_lifecycle_preserves_jobs_hours_and_isolates_tenants(client):
    def_h = auth_headers(client, "default_client", "ClientTestPass!9")
    m1 = client.get("/api/v1/machines", headers=def_h).json()[0]
    d_start = date.today().isoformat()
    d_end = (date.today() + timedelta(days=10)).isoformat()
    tree = client.get("/api/v1/tools-catalog/tree", headers=def_h).json()["tools"]
    draw_id = tree[0]["id"]
    desc_lower = tree[0]["descriptions"][0]["id"]
    desc_upper = tree[0]["descriptions"][1]["id"]
    desc_blank = tree[0]["descriptions"][2]["id"]

    # Confirm 3 jobs under JO-104 (two with Draw descriptions, one without classification!)
    j1 = client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-104", "required_hours": 10, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "catalog_tool_id": draw_id, "catalog_item_description_id": desc_lower,
        "confirm_late_delivery": True,
    }).json()["job_id"]
    j2 = client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-104", "required_hours": 14, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "catalog_tool_id": draw_id, "catalog_item_description_id": desc_upper,
        "confirm_late_delivery": True,
    }).json()["job_id"]
    # Optionality: confirm job with NO tool/description
    j_plain = client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-104", "required_hours": 6, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "confirm_late_delivery": True,
    }).json()["job_id"]

    # Mismatched description without tool rejected (400)
    assert client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-104", "required_hours": 4, "machine_id": m1["id"],
        "delivery_deadline": d_end, "catalog_item_description_id": desc_lower,
        "confirm_late_delivery": True,
    }).status_code == 400

    # Eligible items returns all 3 jobs for JO-104
    elig = client.get("/api/v1/tools-catalog/eligible-items?job_order=JO-104", headers=def_h).json()["items"]
    assert {x["job_id"] for x in elig} == {j1, j2, j_plain}

    # Duplicate job ID in same group rejected (400)
    assert client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "JO-104", "name": "A1", "job_ids": [j1, j1],
    }).status_code == 400

    # Create manual group A1 with [j1, j2]
    g_a1 = client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "JO-104", "name": "A1", "job_ids": [j1, j2],
    })
    assert g_a1.status_code == 201, g_a1.text
    gid = g_a1.json()["id"]
    assert g_a1.json()["members_count"] == 2
    assert g_a1.json()["job_ids"] == [j1, j2]

    # Duplicate group name within SAME job order rejected (409)
    assert client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "jo-104", "name": "  a1  ", "job_ids": [],
    }).status_code == 409

    # Same group name IS allowed under a DIFFERENT job order
    assert client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "JO-999", "name": "A1", "job_ids": [],
    }).status_code == 201

    # Confirm a NEW job attached directly into existing group A1
    j3 = client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-104", "required_hours": 8, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "catalog_tool_id": draw_id, "catalog_item_description_id": desc_blank,
        "group_id": gid, "confirm_late_delivery": True,
    }).json()["job_id"]
    fetched_g = client.get("/api/v1/tools-catalog/groups?job_order=JO-104", headers=def_h).json()["groups"][0]
    assert set(fetched_g["job_ids"]) == {j1, j2, j3}

    # Edit group: rename A1 -> A1-Updated and change members to [j1, j3]
    upd = client.patch(f"/api/v1/tools-catalog/groups/{gid}", headers=def_h, json={
        "name": "A1-Updated", "job_ids": [j1, j3],
    })
    assert upd.status_code == 200 and upd.json()["name"] == "A1-Updated"
    assert set(upd.json()["job_ids"]) == {j1, j3}

    # Verify hours NEVER combined/modified by grouping!
    assert client.get(f"/api/v1/jobs/{j1}", headers=def_h).json()["required_hours"] == 10.0
    assert client.get(f"/api/v1/jobs/{j2}", headers=def_h).json()["required_hours"] == 14.0
    assert client.get(f"/api/v1/jobs/{j3}", headers=def_h).json()["required_hours"] == 8.0
    assert client.get(f"/api/v1/jobs/{j_plain}", headers=def_h).json()["catalog_tool_id"] is None

    # Remove group -> underlying jobs PRESERVED 100%!
    rm = client.delete(f"/api/v1/tools-catalog/groups/{gid}", headers=def_h)
    assert rm.status_code == 200 and rm.json()["jobs_preserved"] is True
    for jid, expected_h in ((j1, 10.0), (j2, 14.0), (j3, 8.0)):
        jr = client.get(f"/api/v1/jobs/{jid}", headers=def_h)
        assert jr.status_code == 200 and jr.json()["required_hours"] == expected_h

    # Evaluating capacity creates ZERO jobs
    tot_before = client.get("/api/v1/jobs", headers=def_h).json()["total"]
    ev = client.post("/api/v1/capacity/checker/evaluate", headers=def_h, json={
        "job_order": "JO-CHECK-ONLY", "required_hours": 5, "setup_hours": 0,
        "selected_machine_id": m1["id"], "earliest_start_date": d_start, "delivery_deadline": d_end,
    })
    assert ev.status_code == 200
    assert client.get("/api/v1/jobs", headers=def_h).json()["total"] == tot_before


def test_pre_job_group_by_catalog_item_descriptions_and_isolation(client):
    """Groups can be defined using catalog item descriptions BEFORE any jobs exist."""
    def_h = auth_headers(client, "default_client", "ClientTestPass!9")
    owner_h = _owner_headers(client)
    _beta, beta_h = _create_and_activate_client(client, owner_h, "BETAD", "Beta Desc", "betad_adm", "betad@example.test")

    tree = client.get("/api/v1/tools-catalog/tree", headers=def_h).json()["tools"]
    draw_id = tree[0]["id"]
    draw_descs = tree[0]["descriptions"]
    assert [d["name"] for d in draw_descs] == EXPECTED_EIGHT_DESCRIPTIONS
    desc_ids = [d["id"] for d in draw_descs]

    # Add a second tool "Trim" with its own description for mismatch validation
    trim_id = client.post("/api/v1/tools-catalog/tools", headers=def_h, json={"name": "Trim"}).json()["id"]
    trim_desc_id = client.post("/api/v1/tools-catalog/descriptions", headers=def_h, json={"tool_id": trim_id, "name": "Trim punch"}).json()["id"]

    # Add a new description under Draw -> must be immediately usable in grouping
    new_draw_desc = client.post("/api/v1/tools-catalog/descriptions", headers=def_h, json={"tool_id": draw_id, "name": "Draw pad"})
    assert new_draw_desc.status_code == 201
    new_draw_desc_id = new_draw_desc.json()["id"]

    # Count jobs & allocations BEFORE creating any group
    jobs_before = client.get("/api/v1/jobs", headers=def_h).json()["total"]
    m1 = client.get("/api/v1/machines", headers=def_h).json()[0]

    # Validation checks
    assert client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "JO-PRE-1", "name": "BadDup", "catalog_tool_id": draw_id,
        "catalog_item_description_ids": [desc_ids[0], desc_ids[0]],
    }).status_code == 400
    assert client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "JO-PRE-1", "name": "NoTool",
        "catalog_item_description_ids": [desc_ids[0]],
    }).status_code == 400
    assert client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "JO-PRE-1", "name": "WrongTool", "catalog_tool_id": draw_id,
        "catalog_item_description_ids": [desc_ids[0], trim_desc_id],
    }).status_code == 400
    # Cross-tenant isolation
    assert client.post("/api/v1/tools-catalog/groups", headers=beta_h, json={
        "job_order_no": "JO-PRE-1", "name": "Steal", "catalog_tool_id": draw_id,
        "catalog_item_description_ids": [desc_ids[0]],
    }).status_code == 404

    # Create group A1 with 3 Draw descriptions + newly added "Draw pad" BEFORE any jobs exist for JO-PRE-1
    created = client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "JO-PRE-1",
        "name": "A1",
        "catalog_tool_id": draw_id,
        "catalog_item_description_ids": [desc_ids[0], desc_ids[1], desc_ids[5], new_draw_desc_id],
    })
    assert created.status_code == 201, created.text
    g = created.json()
    gid = g["id"]
    assert g["name"] == "A1"
    assert g["catalog_tool_id"] == draw_id
    assert g["catalog_tool_name"] == "Draw"
    assert g["descriptions_count"] == 4
    assert [d["name"] for d in g["item_descriptions"]] == ["Lower casting", "Upper casting", "Lower die with D2", "Draw pad"]
    assert g["members_count"] == 0

    # Group creation MUST NOT create jobs, assign machines, reserve capacity, or allocate hours
    assert client.get("/api/v1/jobs", headers=def_h).json()["total"] == jobs_before
    d_start = date.today().isoformat()
    d_end = (date.today() + timedelta(days=10)).isoformat()
    cap_before = client.post("/api/v1/capacity/checker/evaluate", headers=def_h, json={
        "job_order": "JO-CAP-CHECK", "required_hours": 10, "setup_hours": 0,
        "selected_machine_id": m1["id"], "earliest_start_date": d_start, "delivery_deadline": d_end,
    }).json()["candidates"][0]
    g_cap = client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "JO-CAP-CHECK",
        "name": "CAP-G",
        "catalog_tool_id": draw_id,
        "catalog_item_description_ids": [desc_ids[0], desc_ids[1]],
    })
    assert g_cap.status_code == 201
    cap_after = client.post("/api/v1/capacity/checker/evaluate", headers=def_h, json={
        "job_order": "JO-CAP-CHECK", "required_hours": 10, "setup_hours": 0,
        "selected_machine_id": m1["id"], "earliest_start_date": d_start, "delivery_deadline": d_end,
    }).json()["candidates"][0]
    assert cap_after["window_allocated_hours"] == cap_before["window_allocated_hours"]
    assert cap_after["window_available_hours"] == cap_before["window_available_hours"]
    assert client.get("/api/v1/jobs", headers=def_h).json()["total"] == jobs_before

    # Scheduling into catalog-based group MUST validate Tool and Item Description against group definition
    # 1) Missing Tool -> 400
    assert client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-PRE-1", "required_hours": 10, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "group_id": gid, "confirm_late_delivery": True,
    }).status_code == 400
    # 2) Wrong Tool -> 400
    assert client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-PRE-1", "required_hours": 10, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "catalog_tool_id": trim_id, "catalog_item_description_id": trim_desc_id,
        "group_id": gid, "confirm_late_delivery": True,
    }).status_code == 400
    # 3) Right Tool, missing Item Description -> 400
    assert client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-PRE-1", "required_hours": 10, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "catalog_tool_id": draw_id,
        "group_id": gid, "confirm_late_delivery": True,
    }).status_code == 400
    # 4) Right Tool, Item Description NOT in group A1 (Blank holder desc_ids[2] is excluded from A1) -> 400
    assert client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-PRE-1", "required_hours": 10, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "catalog_tool_id": draw_id, "catalog_item_description_id": desc_ids[2],
        "group_id": gid, "confirm_late_delivery": True,
    }).status_code == 400

    # Backward compatibility: legacy job-membership-only group (no tool & no descriptions) still accepts job without Tool/Desc
    g_legacy = client.post("/api/v1/tools-catalog/groups", headers=def_h, json={
        "job_order_no": "JO-LEGACY-COMPAT", "name": "LEGACY-1", "job_ids": [],
    })
    assert g_legacy.status_code == 201
    assert client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-LEGACY-COMPAT", "required_hours": 6, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "group_id": g_legacy.json()["id"], "confirm_late_delivery": True,
    }).status_code == 201

    # Schedule an actual job later and manually attach it to pre-created group A1 (matching Tool + Description!)
    acc = client.post("/api/v1/capacity/checker/accept", headers=def_h, json={
        "job_order": "JO-PRE-1", "required_hours": 15, "setup_hours": 0, "machine_id": m1["id"],
        "delivery_deadline": d_end, "catalog_tool_id": draw_id, "catalog_item_description_id": desc_ids[0],
        "group_id": gid, "confirm_late_delivery": True,
    })
    assert acc.status_code == 201, acc.text
    jid = acc.json()["job_id"]
    assert acc.json()["group_id"] == gid

    # Updating catalog_item_description_ids MUST preserve existing job-level membership!
    upd = client.patch(f"/api/v1/tools-catalog/groups/{gid}", headers=def_h, json={
        "name": "A1-Draw",
        "catalog_item_description_ids": [desc_ids[0], desc_ids[2]],
    })
    assert upd.status_code == 200, upd.text
    uj = upd.json()
    assert uj["name"] == "A1-Draw"
    assert [d["name"] for d in uj["item_descriptions"]] == ["Lower casting", "Blank holder"]
    assert uj["job_ids"] == [jid]
    assert uj["members_count"] == 1

    # Remove group -> underlying job AND catalog descriptions remain intact!
    rm = client.delete(f"/api/v1/tools-catalog/groups/{gid}", headers=def_h)
    assert rm.status_code == 200 and rm.json()["jobs_preserved"] is True
    assert client.get(f"/api/v1/jobs/{jid}", headers=def_h).status_code == 200
    after_tree = client.get("/api/v1/tools-catalog/tree", headers=def_h).json()["tools"]
    draw_after = [d["name"] for d in next(t for t in after_tree if t["id"] == draw_id)["descriptions"]]
    assert "Draw pad" in draw_after and len(draw_after) == 9


def test_alembic_j02_migration_and_historical_jobs():
    backend_dir = Path(__file__).resolve().parents[1]
    py_exe = backend_dir / ".venv" / "Scripts" / "python.exe"
    with tempfile.TemporaryDirectory(prefix="machinaiq_j02_") as tmp:
        db_file = Path(tmp) / "j02.db"
        env = os.environ.copy()
        env["APP_ENV"] = "development"
        env["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
        env["SECRET_KEY"] = "j02-mig-secret-key-at-least-32-chars"

        r1 = subprocess.run([str(py_exe), "-m", "alembic", "upgrade", "i9e5f6a7b801"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
        assert r1.returncode == 0, f"{r1.stdout}\n{r1.stderr}"

        eng = create_engine(f"sqlite:///{db_file.as_posix()}")
        try:
            with eng.begin() as conn:
                conn.execute(text("INSERT INTO companies (code, name, timezone, default_daily_capacity_minutes, is_active, license_type, license_status, is_lifetime, retention_days, created_at, updated_at) VALUES ('DEFAULT', 'Def', 'Asia/Kolkata', 0, 1, 'PURCHASED', 'ACTIVE', 1, 90, datetime('now'), datetime('now'))"))
                conn.execute(text("INSERT INTO companies (code, name, timezone, default_daily_capacity_minutes, is_active, license_type, license_status, is_lifetime, retention_days, created_at, updated_at) VALUES ('OTHER', 'Other', 'Asia/Kolkata', 0, 1, 'DEMO', 'ACTIVE', 0, 90, datetime('now'), datetime('now'))"))
                def_cid = conn.execute(text("SELECT id FROM companies WHERE code='DEFAULT'")).scalar()
                conn.execute(text("INSERT INTO tool_jobs (company_id, job_number, serial_number, tool_name, operation_type, required_minutes, completed_minutes, remaining_minutes, setup_minutes, is_overrun, overrun_minutes, priority, status, awaiting_resume, is_urgent, sync_revision, created_at, updated_at) VALUES (:c, 'HIST-J', '1', 'Legacy Die', 'VMC', 1800, 900, 900, 0, 0, 0, 'NORMAL', 'PAUSED', 0, 0, 1, datetime('now'), datetime('now'))"), {"c": def_cid})

            # Upgrade to j0f6a7b8c902 first and insert a historical job-based group
            r2 = subprocess.run([str(py_exe), "-m", "alembic", "upgrade", "j0f6a7b8c902"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
            assert r2.returncode == 0, f"{r2.stdout}\n{r2.stderr}"

            with eng.begin() as conn:
                def_cid = conn.execute(text("SELECT id FROM companies WHERE code='DEFAULT'")).scalar()
                hist_jid = conn.execute(text("SELECT id FROM tool_jobs WHERE job_number='HIST-J'")).scalar()
                conn.execute(text("INSERT INTO job_item_groups (company_id, job_order_no, normalized_job_order_no, name, normalized_name, created_at, updated_at) VALUES (:c, 'JO-HIST', 'jo-hist', 'LEGACY-G', 'legacy-g', datetime('now'), datetime('now'))"), {"c": def_cid})
                hist_gid = conn.execute(text("SELECT id FROM job_item_groups WHERE name='LEGACY-G'")).scalar()
                conn.execute(text("INSERT INTO job_item_group_members (company_id, group_id, job_id, created_at) VALUES (:c, :g, :j, datetime('now'))"), {"c": def_cid, "g": hist_gid, "j": hist_jid})

            # Upgrade to head (k1a7b8c9d003) -> preserves historical group & job membership!
            r3 = subprocess.run([str(py_exe), "-m", "alembic", "upgrade", "head"], cwd=str(backend_dir), env=env, capture_output=True, text=True)
            assert r3.returncode == 0, f"{r3.stdout}\n{r3.stderr}"

            with eng.connect() as conn:
                other_cid = conn.execute(text("SELECT id FROM companies WHERE code='OTHER'")).scalar()
                descs = [r[0] for r in conn.execute(text("SELECT name FROM catalog_item_descriptions WHERE company_id=:c ORDER BY id"), {"c": def_cid}).fetchall()]
                assert descs == EXPECTED_EIGHT_DESCRIPTIONS
                assert conn.execute(text("SELECT COUNT(*) FROM catalog_tools WHERE company_id=:c"), {"c": other_cid}).scalar() == 0
                assert conn.execute(text("SELECT catalog_tool_id FROM job_item_groups WHERE name='LEGACY-G'")).scalar() is None
                assert conn.execute(text("SELECT COUNT(*) FROM job_item_group_members")).scalar() == 1
                assert conn.execute(text("SELECT COUNT(*) FROM job_item_group_descriptions")).scalar() == 0
                hist = conn.execute(text("SELECT completed_minutes, catalog_tool_id, catalog_item_description_id FROM tool_jobs WHERE job_number='HIST-J'")).fetchone()
                assert hist == (900, None, None)

            for args in (["upgrade", "head"], ["downgrade", "j0f6a7b8c902"], ["upgrade", "head"]):
                rx = subprocess.run([str(py_exe), "-m", "alembic", *args], cwd=str(backend_dir), env=env, capture_output=True, text=True)
                assert rx.returncode == 0, f"{args}: {rx.stdout}\n{rx.stderr}"
        finally:
            eng.dispose()
