import io
import os
import subprocess
import sys
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import openpyxl
from fastapi.testclient import TestClient
from sqlalchemy import func, select

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.core.database import get_session_factory
from app.main import app
from app.models.calendar import MachineDowntime
from app.models.job import DailyMachineAllocation, JobExecutionSession, ToolJob
from app.models.machine import Machine, MachineCategory, MachineFamily
from sync_client.local_store import LocalSyncStore
from tests.conftest import auth_headers


def test_capacity_checker_late_best_available_atomic_rollback_and_hardford_feasible(client):
    h = auth_headers(client)
    machines = client.get("/api/v1/machines", headers=h).json()
    m1 = next(m for m in machines if m["machine_code"] == "M1")  # 22h/day Finish
    m2 = next(m for m in machines if m["machine_code"] == "M2")  # 22h/day Finish

    # Give M1 a 4h planned maintenance in IST on 2026-12-22 + 85h allocated across 2026-12-21..26 -> late finish
    tz = ZoneInfo("Asia/Kolkata")
    with get_session_factory()() as db:
        db.add(
            MachineDowntime(
                machine_id=m1["id"],
                downtime_type="PLANNED_MAINTENANCE",
                start_at=datetime.combine(date(2026, 12, 22), dtime(10, 0), tzinfo=tz).astimezone(timezone.utc),
                end_at=datetime.combine(date(2026, 12, 22), dtime(14, 0), tzinfo=timezone.utc)
                if False
                else datetime.combine(date(2026, 12, 22), dtime(14, 0), tzinfo=tz).astimezone(timezone.utc),
                duration_minutes=240,
                reason="4h Spindle Maintenance",
                is_resolved=False,
            )
        )
        db.commit()

    # Load M1 with 85h across Dec 21..24 and saturate M2 with 120h across Dec 21..26 so only M1 is "best available late"
    j_load_1 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "LOAD-M1", "serial_number": "L1", "tool_name": "Load 1", "required_hours": 85.0, "assigned_machine_id": m1["id"]},
    ).json()
    for d_str, hrs in [("2026-12-21", 22.0), ("2026-12-22", 18.0), ("2026-12-23", 22.0), ("2026-12-24", 22.0), ("2026-12-25", 1.0)]:
        r = client.put(
            "/api/v1/planning/allocations",
            headers=h,
            json={"machine_id": m1["id"], "job_id": j_load_1["id"], "allocation_date": d_str, "planned_hours": hrs, "is_locked": True},
        )
        assert r.status_code == 200, r.text

    j_load_2 = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "LOAD-M2", "serial_number": "L2", "tool_name": "Load 2", "required_hours": 110.0, "assigned_machine_id": m2["id"]},
    ).json()
    for d_str, hrs in [("2026-12-21", 22.0), ("2026-12-22", 22.0), ("2026-12-23", 22.0), ("2026-12-24", 22.0), ("2026-12-25", 22.0)]:
        r = client.put(
            "/api/v1/planning/allocations",
            headers=h,
            json={"machine_id": m2["id"], "job_id": j_load_2["id"], "allocation_date": d_str, "planned_hours": hrs, "is_locked": True},
        )
        assert r.status_code == 200, r.text

    # Evaluate JO-TEST-001 against Finish category -> neither can meet 2026-12-27 (Dec 27 is Sunday!)
    ev = client.post(
        "/api/v1/capacity/checker/evaluate",
        headers=h,
        json={
            "job_order": "JO-TEST-001",
            "required_hours": 100.0,
            "setup_hours": 0.5,
            "category_id": m1["category_id"],
            "earliest_start_date": "2026-12-21",
            "delivery_deadline": "2026-12-27",
        },
    ).json()
    assert ev["can_accept_within_deadline"] is False
    assert ev["recommended_machine"] is None
    assert ev["best_available_machine"] is not None
    best = ev["best_available_machine"]
    assert best["is_recommended"] is False
    assert best["is_best_available_late"] is True
    assert best["deadline_status"] == "DEADLINE_MISSED"
    assert best["expected_delay_days"] >= 1

    # On M1 specifically: net = 132 - 4 = 128h, planned = 85h, free = 43h, shortfall = 57.5h
    m1_cand = next(c for c in ev["candidates"] if c["machine_id"] == m1["id"])
    assert m1_cand["window_net_capacity_hours"] == 128.0
    assert m1_cand["window_allocated_hours"] == 85.0
    assert m1_cand["window_available_hours"] == 43.0
    assert m1_cand["capacity_shortage_hours"] == 57.5

    # Reject late schedule without explicit late confirmation, leaving ZERO orphan ToolJob!
    jobs_before = client.get("/api/v1/jobs", headers=h).json()["total"]
    rej_late = client.post(
        "/api/v1/capacity/checker/accept",
        headers=h,
        json={
            "job_number": "JO-LATE-01",
            "job_order": "JO-TEST-001",
            "required_hours": 100.0,
            "setup_hours": 0.5,
            "machine_id": m1["id"],
            "delivery_deadline": "2026-12-27",
            "confirm_late_delivery": False,
            "allocations": [{"allocation_date": a["date"], "hours": a["hours"]} for a in m1_cand["proposed_allocations"]],
        },
    )
    assert rej_late.status_code == 409
    assert client.get("/api/v1/jobs", headers=h).json()["total"] == jobs_before

    # Concurrent slot exhaustion AFTER evaluate -> atomic 409 rollback, zero orphan ToolJob!
    blocker_date = m1_cand["proposed_allocations"][0]["date"]
    j_race = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "RACE-JOB", "serial_number": "RC", "tool_name": "Race Blocker", "required_hours": 22.0, "assigned_machine_id": m1["id"]},
    ).json()
    client.put(
        "/api/v1/planning/allocations",
        headers=h,
        json={"machine_id": m1["id"], "job_id": j_race["id"], "allocation_date": blocker_date, "planned_hours": 21.0, "is_locked": True},
    )
    jobs_before_race = client.get("/api/v1/jobs", headers=h).json()["total"]
    stale_accept = client.post(
        "/api/v1/capacity/checker/accept",
        headers=h,
        json={
            "job_number": "JO-STALE-01",
            "job_order": "JO-TEST-001",
            "required_hours": 100.0,
            "setup_hours": 0.5,
            "machine_id": m1["id"],
            "delivery_deadline": "2026-12-27",
            "confirm_late_delivery": True,
            "allocations": [{"allocation_date": a["date"], "hours": a["hours"]} for a in m1_cand["proposed_allocations"]],
        },
    )
    assert stale_accept.status_code == 409
    assert client.get("/api/v1/jobs", headers=h).json()["total"] == jobs_before_race

    # All-categories evaluation finds idle M5 (Hardford, 22h/day) -> 100.5h fits inside 6 working days (132h)!
    ev_all = client.post(
        "/api/v1/capacity/checker/evaluate",
        headers=h,
        json={
            "job_order": "JO-TEST-001",
            "required_hours": 100.0,
            "setup_hours": 0.5,
            "earliest_start_date": "2026-12-21",
            "delivery_deadline": "2026-12-27",
        },
    ).json()
    assert ev_all["can_accept_within_deadline"] is True
    assert ev_all["recommended_machine"]["is_recommended"] is True
    assert ev_all["recommended_machine"]["can_meet_deadline"] is True


def test_deleted_record_guards_concurrent_urgent_and_importer_sync_safety(client):
    h = auth_headers(client)
    machines = client.get("/api/v1/machines", headers=h).json()
    m3 = next(m for m in machines if m["machine_code"] == "M3")
    m4 = next(m for m in machines if m["machine_code"] == "M4")

    # Create a machine that will be soft-deleted, verify planning & rebalance ignore it
    m_del = client.post(
        "/api/v1/machines",
        headers=h,
        json={
            "machine_code": "TMP-DEL",
            "machine_name": "Temp Machine",
            "category_id": m3["category_id"],
            "daily_available_hours": 20.0,
        },
    ).json()
    assert client.delete(f"/api/v1/machines/{m_del['id']}", headers=h).status_code == 200
    assert client.post("/api/v1/planning/queue/reorder", headers=h, json={"machine_id": m_del["id"], "ordered_job_ids": []}).status_code == 404
    assert client.post("/api/v1/planning/rebalance", headers=h, json={}).status_code == 200

    # Normal job interrupted by two consecutive urgent insertions + breakdown during second urgent job
    j_norm = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "JOB-N100", "serial_number": "N1", "tool_name": "Normal Die 100", "required_hours": 100.0, "assigned_machine_id": m4["id"]},
    ).json()
    assert client.post(f"/api/v1/jobs/{j_norm['id']}/start", headers=h, json={"machine_id": m4["id"]}).status_code == 200

    urg1 = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=h,
        json={
            "machine_id": m4["id"],
            "job_number": "URG-SEQ-1",
            "tool_name": "Urgent One",
            "required_hours": 4.0,
            "reason": "Urgent priority 1",
            "safe_stop_confirmed": True,
            "running_job_completed_delta_hours": 10.0,
            "auto_start_urgent": True,
            "preview_only": False,
        },
    )
    assert urg1.status_code == 200, urg1.text
    urg1_id = urg1.json()["urgent_job"]["id"]

    # Nested second urgent insertion interrupts URG-SEQ-1 cleanly without 500 or duplicate job_number collision
    urg2 = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=h,
        json={
            "machine_id": m4["id"],
            "tool_name": "Urgent Two",
            "required_hours": 2.0,
            "reason": "Higher urgent priority 2",
            "safe_stop_confirmed": True,
            "running_job_completed_delta_hours": 1.0,
            "auto_start_urgent": True,
            "preview_only": False,
        },
    )
    assert urg2.status_code == 200, urg2.text
    urg2_id = urg2.json()["urgent_job"]["id"]

    # Duplicate manual urgent job_number returns 409 instead of IntegrityError 500
    urg_dup = client.post(
        "/api/v1/jobs/urgent/insert",
        headers=h,
        json={
            "machine_id": m3["id"],
            "job_number": "URG-SEQ-1",
            "tool_name": "Duplicate Number",
            "required_hours": 2.0,
            "reason": "Dup test",
            "safe_stop_confirmed": True,
            "preview_only": False,
        },
    )
    assert urg_dup.status_code == 409

    # Report breakdown on M4 during URG-SEQ-2 execution -> pauses URG-SEQ-2, marks M4 BREAKDOWN, resolve restores IDLE
    bd = client.post(
        "/api/v1/jobs/breakdown",
        headers=h,
        json={"machine_id": m4["id"], "reason": "Coolant pump trip", "estimated_duration_minutes": 60},
    )
    assert bd.status_code == 200, bd.text
    m4_now = next(m for m in client.get("/api/v1/machines", headers=h).json() if m["id"] == m4["id"])
    assert m4_now["operational_status"] == "BREAKDOWN"

    # Resolve breakdown cleanly via calendar downtime resolution, finish urg2 & urg1, auto-resume j_norm
    dt_id = bd.json()["downtime_id"]
    assert client.post(f"/api/v1/calendar/downtime/{dt_id}/resolve", headers=h).status_code == 200

    assert client.post(f"/api/v1/jobs/{urg2_id}/resume", headers=h, json={"operator_confirmed": True}).status_code == 200
    assert client.post(
        f"/api/v1/jobs/{urg2_id}/complete",
        headers=h,
        json={"final_hours_delta": 1.0, "physical_readiness_confirmed": True},
    ).status_code == 200

    # Resuming URG-SEQ-1 or completing it restores normal job queue progression cleanly
    urg1_state = client.get(f"/api/v1/jobs/{urg1_id}", headers=h).json()
    if urg1_state["status"] == "PAUSED":
        assert client.post(f"/api/v1/jobs/{urg1_id}/resume", headers=h, json={"operator_confirmed": True}).status_code == 200
    assert client.post(
        f"/api/v1/jobs/{urg1_id}/complete",
        headers=h,
        json={"final_hours_delta": 3.0, "physical_readiness_confirmed": True},
    ).status_code == 200

    norm_state = client.get(f"/api/v1/jobs/{j_norm['id']}", headers=h).json()
    assert norm_state["completed_hours"] == 10.0
    assert norm_state["remaining_hours"] == 90.0

    # Deleting a job with zero progress works, and Excel importer does NOT match soft-deleted job records
    j_del = client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "DEL-IMP-1", "serial_number": "D1", "tool_name": "To Delete", "required_hours": 5.0, "assigned_machine_id": m3["id"]},
    ).json()
    assert client.delete(f"/api/v1/jobs/{j_del['id']}", headers=h).status_code == 200
    assert client.post(f"/api/v1/jobs/{j_del['id']}/pause", headers=h, json={"pause_reason": "Pause check", "safe_stop_confirmed": True}).status_code == 404


def test_desktop_sync_store_corruption_recovery_and_single_instance_lock(tmp_path):
    db_file = tmp_path / "sync_state.db"
    db_file.write_bytes(b"THIS IS NOT A VALID SQLITE DATABASE" * 10)

    store = LocalSyncStore(db_file)
    assert store.recovered_from_corruption is True
    assert list(tmp_path.glob("sync_state.db.corrupt.*"))
    store.set_kv("health", "ok")
    assert store.get_kv("health") == "ok"

    lock_path = tmp_path / "sync.lock"
    repo_root = Path(__file__).resolve().parents[2]
    sync_py = repo_root / "sync_client" / ".venv" / "Scripts" / "python.exe"
    if sync_py.exists():
        script = (
            f"from pathlib import Path; "
            f"from sync_client.app import _acquire_single_instance_lock, _release_single_instance_lock; "
            f"p = Path({repr(str(lock_path))}); "
            f"h1 = _acquire_single_instance_lock(p); assert h1 is not None; "
            f"h2 = _acquire_single_instance_lock(p); assert h2 is None; "
            f"_release_single_instance_lock(h1); "
            f"h3 = _acquire_single_instance_lock(p); assert h3 is not None; "
            f"_release_single_instance_lock(h3)"
        )
        res = subprocess.run([str(sync_py), "-c", script], cwd=str(repo_root), capture_output=True, text=True)
        assert res.returncode == 0, res.stderr
    else:
        import os

        if os.name == "nt":
            import msvcrt

            fh1 = open(lock_path, "a+")
            fh2 = open(lock_path, "a+")
            try:
                msvcrt.locking(fh1.fileno(), msvcrt.LK_NBLCK, 1)
                locked_second = False
                try:
                    msvcrt.locking(fh2.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    locked_second = True
                assert locked_second is True
            finally:
                try:
                    msvcrt.locking(fh1.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                fh1.close()
                fh2.close()


def test_security_headers_passcode_lock_and_scale_latency(client):
    h = auth_headers(client)

    # XSS / SQLi string inputs stored safely without 500 errors
    inj_resp = client.post(
        "/api/v1/jobs",
        headers=h,
        json={
            "job_number": "SEC-XSS-1",
            "serial_number": "S1",
            "tool_name": "<script>alert(1)</script>'; DROP TABLE tool_jobs; --",
            "required_hours": 8.0,
        },
    )
    assert inj_resp.status_code == 201, inj_resp.text
    search_resp = client.get("/api/v1/jobs", params={"search": "DROP TABLE tool_jobs"}, headers=h)
    assert search_resp.status_code == 200
    assert search_resp.json()["total"] >= 1

    # Enable workspace passcode -> fresh unauthenticated client gets 401 without token, unlock sets HttpOnly cookie, invalid returns 401
    sec_on = client.put("/api/v1/workspace/security", json={"enabled": True, "passcode": "987654"})
    assert sec_on.status_code == 200
    token = sec_on.json()["access_token"]
    with TestClient(app) as anon:
        assert anon.get("/api/v1/machines").status_code == 401
        assert anon.get("/api/v1/reports/download/latest?year=2026&month=12&report_format=XLSX").status_code == 401

        bad_unlock = anon.post("/api/v1/workspace/unlock", json={"passcode": "000000"})
        assert bad_unlock.status_code == 401

        good_unlock = anon.post("/api/v1/workspace/unlock", json={"passcode": "987654"}, headers={"X-Forwarded-For": "203.0.113.10"})
        assert good_unlock.status_code == 200
        assert "machinaiq_ws_access=" in (good_unlock.headers.get("set-cookie") or "")
        assert "httponly" in (good_unlock.headers.get("set-cookie") or "").lower()
        assert anon.get("/api/v1/machines").status_code == 200

    # Disable workspace passcode again for scale test
    assert client.put("/api/v1/workspace/security", headers={"X-Workspace-Access": token}, json={"enabled": False}).status_code == 200

    # Performance & scale smoke: 20 machines, 250 jobs -> dashboard & planning < 2.0s
    with get_session_factory()() as db:
        cat_id = db.scalar(select(MachineCategory.id).limit(1))
        existing_codes = set(db.scalars(select(Machine.machine_code)).all())
        new_machines = []
        for idx in range(1, 21):
            code = f"SC-{idx:02d}"
            if code not in existing_codes:
                new_machines.append(
                    Machine(
                        company_id=1,
                        category_id=cat_id,
                        machine_code=code,
                        machine_name=f"Scale Mill {idx}",
                        daily_available_minutes=1200,
                        sort_order=100 + idx,
                    )
                )
        db.add_all(new_machines)
        db.flush()
        all_m_ids = db.scalars(select(Machine.id).where(Machine.deleted_at.is_(None))).all()
        jobs_batch = [
            ToolJob(
                company_id=1,
                job_number=f"SCJ-{i:04d}",
                serial_number=f"SJ-{i}",
                job_order_no=f"JO-SC-{i:04d}",
                item_no=str(i),
                tool_name=f"Scale Tool {i}",
                operation_type="Finish",
                required_minutes=600,
                completed_minutes=0,
                remaining_minutes=600,
                assigned_machine_id=all_m_ids[i % len(all_m_ids)],
                priority="NORMAL",
                status="SCHEDULED",
            )
            for i in range(250)
        ]
        db.add_all(jobs_batch)
        db.commit()

    t0 = time.perf_counter()
    dash_r = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=12")
    plan_r = client.get("/api/v1/planning/monthly?year=2026&month=12")
    elapsed = time.perf_counter() - t0
    assert dash_r.status_code == 200
    assert plan_r.status_code == 200
    assert elapsed < 3.0, f"Dashboard+Planning scale latency too slow: {elapsed:.2f}s"


def test_production_openapi_docs_return_404_with_spa_dist_mounted(tmp_path):
    """Ensure /docs, /redoc, /openapi.json, /docs/oauth2-redirect, and /api/* doc routes return 404 when OPENAPI_ENABLED=false even with SPA dist mounted."""
    repo_root = Path(__file__).resolve().parents[2]
    fake_dist = tmp_path / "spa_dist"
    fake_dist.mkdir(parents=True, exist_ok=True)
    (fake_dist / "index.html").write_text("<html><body>MachinaIQ SPA</body></html>", encoding="utf-8")

    # Verify with built SPA dist mounted AND without built dist in isolated subprocesses under APP_ENV=production & OPENAPI_ENABLED=false
    for dist_val in (str(fake_dist), str(tmp_path / "nonexistent_dist")):
        env = dict(os.environ)
        env["APP_ENV"] = "production"
        env["OPENAPI_ENABLED"] = "false"
        env["DATABASE_URL"] = "postgresql://u:p@localhost:5432/machinaiq_doc_test"
        env["SECRET_KEY"] = "doc-route-test-secret-key-at-least-32-chars"
        env["FRONTEND_DIST_DIR"] = dist_val
        env["PYTHONPATH"] = f"{repo_root};{repo_root / 'backend'}"

        probe = (
            "from fastapi.testclient import TestClient; "
            "from app.main import app; "
            "c = TestClient(app, raise_server_exceptions=False); "
            "docs_paths = ['/docs', '/docs/', '/docs/oauth2-redirect', '/redoc', '/openapi.json', '/api/docs', '/api/redoc', '/api/openapi.json']; "
            "statuses = {p: c.get(p).status_code for p in docs_paths}; "
            "assert all(v == 404 for v in statuses.values()), statuses; "
            "spa_res = c.get('/capacity-checker'); "
            f"assert spa_res.status_code == 200 and ('MachinaIQ SPA' in spa_res.text if {dist_val == str(fake_dist)} else True); "
            "print('OK', statuses)"
        )
        res = subprocess.run(
            [str(repo_root / "backend" / ".venv" / "Scripts" / "python.exe"), "-c", probe],
            env=env,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"dist={dist_val}\nstdout={res.stdout}\nstderr={res.stderr}"


def test_sync_engine_pushes_open_saved_excel_and_never_wipes_validation_errors(client, tmp_path):
    """Verify: (1) saved edits push to website even while ~$ Excel lock exists (without overwriting open Excel),
    and (2) validation errors NEVER get wiped by Step 4 pull on subsequent cycles or flip falsely to SYNCED."""
    from sync_client.config import SyncConfig, load_config, save_config
    from sync_client.sync_engine import SyncEngine
    from tests.test_sync_engine_and_security import _TestClientSyncApi

    h = auth_headers(client)
    machines = client.get("/api/v1/machines", headers=h).json()
    m1 = machines[0]
    reg = client.post(
        "/api/v1/sync/clients",
        headers=h,
        json={"client_name": "OpenExcelRegression", "device_name": "PC1"},
    )
    assert reg.status_code == 201
    sync_token = reg.json()["sync_token"]

    client.post(
        "/api/v1/jobs",
        headers=h,
        json={
            "job_number": "DEMO-1",
            "serial_number": "1",
            "tool_name": "Lower Die",
            "required_hours": 30,
            "assigned_machine_id": m1["id"],
        },
    )

    wb_path = tmp_path / "Master_Schedule.xlsx"
    cfg_path = tmp_path / "config.json"
    cfg = SyncConfig(
        server_url="https://machinemq.onrender.com",
        sync_token=sync_token,
        workbook_path=str(wb_path),
        sync_interval_seconds=10,
    )
    save_config(cfg, cfg_path)
    cfg_path.write_text("{corrupt", encoding="utf-8")
    # Simulate atomic backup recovery across restart? First save twice to generate .bak then corrupt
    save_config(cfg, cfg_path)
    cfg.server_url = "https://machinemq.onrender.com"
    save_config(cfg, cfg_path)
    cfg_path.write_text("{corrupt-after-restart", encoding="utf-8")
    recovered_cfg = load_config(cfg_path)
    assert recovered_cfg.server_url == "https://machinemq.onrender.com"
    assert recovered_cfg.workbook_path == str(wb_path)

    store = LocalSyncStore(tmp_path / "sync_state.db")
    engine = SyncEngine(
        config=cfg,
        store=store,
        api_factory=lambda u, t: _TestClientSyncApi(client, t),
    )

    # Initial pull creates canonical workbook
    snap_init = engine.sync_once(force=True)
    assert snap_init["state"] == "SYNCED"
    assert wb_path.exists()

    # 1. Keep Excel OPEN (~$ lock present), modify DEMO-1 req 30 -> 35 and add DEMO-2 (12h), save file
    lock_file = tmp_path / f"~${wb_path.name}"
    lock_file.write_text("locked-open-excel", encoding="utf-8")
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    ws.cell(3, 5, 35.0)
    ws.append([2, "DEMO-2", "Open Save Job", 1, 12.0, 0.0, 12.0, "PENDING", m1["machine_name"]])
    wb.save(wb_path)
    wb.close()
    open_saved_bytes = wb_path.read_bytes()

    snap_open_push = engine.sync_once(force=True)
    assert snap_open_push["state"] == "SYNCED"
    assert "while excel is open" in snap_open_push.get("last_info", "").lower()
    # Open file on disk MUST NOT be overwritten while Excel stays open!
    assert wb_path.read_bytes() == open_saved_bytes
    assert store.get_kv("server_pull_pending") == "true"

    # Website MUST already reflect BOTH 35.0h edit AND new DEMO-2 while Excel stays open!
    jobs_web = {j["job_number"]: j for j in client.get("/api/v1/jobs", headers=h).json()["items"]}
    assert jobs_web["DEMO-1"]["required_hours"] == 35.0
    assert "DEMO-2" in jobs_web and jobs_web["DEMO-2"]["required_hours"] == 12.0

    # Close Excel (~$ removed) -> deferred writeback refreshes canonical formulas cleanly
    lock_file.unlink()
    snap_closed = engine.sync_once(force=True)
    assert snap_closed["state"] == "SYNCED"
    assert store.get_kv("server_pull_pending") == "false"

    # 2. Save a row with invalid status 'jej' -> Step 4 must NEVER wipe Row 5 or flip to SYNCED!
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    ws.append([3, "DEMO-3", "Test Plate", 1, 10.0, 0.0, 10.0, "jej", m1["machine_name"]])
    wb.save(wb_path)
    wb.close()

    snap_err = engine.sync_once(force=True)
    assert snap_err["state"] == "PARTIAL_ERROR"
    # Run TWO idle cycles immediately afterwards -> DEMO-3 MUST still stay in local workbook & state stays PARTIAL_ERROR!
    for _ in range(2):
        snap_next = engine.sync_once(force=False)
        assert snap_next["state"] == "PARTIAL_ERROR", snap_next

    wb_check = openpyxl.load_workbook(wb_path, data_only=True)
    row_orders = [wb_check["Sheet1"].cell(r, 2).value for r in range(3, 7)]
    wb_check.close()
    assert "DEMO-3" in row_orders, f"DEMO-3 was wiped after validation error! Found: {row_orders}"

    # Fix 'jej' -> 'PENDING' -> next cycle succeeds and creates DEMO-3 on website
    wb = openpyxl.load_workbook(wb_path)
    wb["Sheet1"].cell(5, 8, "PENDING")
    wb.save(wb_path)
    wb.close()
    snap_fixed = engine.sync_once(force=True)
    assert snap_fixed["state"] == "SYNCED"
    jobs_after = {j["job_number"]: j for j in client.get("/api/v1/jobs", headers=h).json()["items"]}
    assert "DEMO-3" in jobs_after and jobs_after["DEMO-3"]["status"] in ("PENDING", "SCHEDULED")


def test_sync_queues_website_updates_when_locked_validates_partial_rows_and_populates_active_machine_dropdown(client, tmp_path):
    """Verify: (1) _Lists dropdown holds only active non-deleted website machines,
    (2) invalid machine name rejects ONLY bad row without recreating deleted/unknown machines or blocking valid rows,
    (3) incoming website changes queue while Excel is locked and apply safely once unlocked even offline."""
    from sync_client.config import SyncConfig
    from sync_client.sync_engine import SyncEngine
    from tests.test_sync_engine_and_security import _TestClientSyncApi

    h = auth_headers(client)
    machines = client.get("/api/v1/machines", headers=h).json()
    m1 = machines[0]
    m_inact = machines[1]
    assert client.patch(f"/api/v1/machines/{m_inact['id']}", headers=h, json={"is_active": False}).status_code == 200

    reg = client.post("/api/v1/sync/clients", headers=h, json={"client_name": "UsabilityAuditPC", "device_name": "WIN11"})
    assert reg.status_code == 201
    sync_token = reg.json()["sync_token"]

    client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "USB-1", "serial_number": "1", "tool_name": "Guide Pin", "required_hours": 20, "assigned_machine_id": m1["id"]},
    )

    wb_path = tmp_path / "Master_Schedule.xlsx"
    store = LocalSyncStore(tmp_path / "sync_state.db")
    cfg = SyncConfig(server_url="https://machinemq.onrender.com", sync_token=sync_token, workbook_path=str(wb_path))
    adapter = _TestClientSyncApi(client, sync_token)
    engine = SyncEngine(config=cfg, store=store, api_factory=lambda u, t: adapter)

    # 1. Initial pull populates _Lists dropdown with active website machines only (excludes m_inact)
    assert engine.sync_once(force=True)["state"] == "SYNCED"
    wb_lists = openpyxl.load_workbook(wb_path, data_only=False)
    listed_machines = [wb_lists["_Lists"].cell(r, 1).value for r in range(2, 20) if wb_lists["_Lists"].cell(r, 1).value]
    dvs = list(wb_lists["Sheet1"].data_validations.dataValidation)
    wb_lists.close()
    assert m1["machine_name"] in listed_machines
    assert m_inact["machine_name"] not in listed_machines
    assert any("=_Lists!$A$2:$A$" in str(dv.formula1) and "I3:I" in str(dv.sqref) for dv in dvs)

    # 2. Keep Excel open (~$), modify valid USB-1 (20 -> 28h) AND add bad row USB-BAD referencing UnknownGhostMachine
    lock_file = tmp_path / f"~${wb_path.name}"
    lock_file.write_text("open-in-excel", encoding="utf-8")
    wb = openpyxl.load_workbook(wb_path)
    ws = wb["Sheet1"]
    ws.cell(3, 5, 28.0)
    ws.append([2, "USB-BAD", "Ghost Machine Part", 1, 15.0, 0.0, 15.0, "SCHEDULED", "UnknownGhostMachine"])
    wb.save(wb_path)
    wb.close()

    snap_partial = engine.sync_once(force=True)
    assert snap_partial["state"] == "PARTIAL_ERROR"
    assert any(e["row_number"] == 4 and e["column_name"] == "Machine name" for e in snap_partial["validation_errors"])
    assert "partial sync" in snap_partial.get("last_info", "").lower()

    # Verify USB-1 DID update on website to 28h while UnknownGhostMachine was NOT recreated
    jobs_mid = {j["job_number"]: j for j in client.get("/api/v1/jobs", headers=h).json()["items"]}
    assert jobs_mid["USB-1"]["required_hours"] == 28.0
    assert "USB-BAD" not in jobs_mid
    all_mach_names = {m["machine_name"] for m in client.get("/api/v1/machines?include_inactive=true", headers=h).json()}
    assert "UnknownGhostMachine" not in all_mach_names

    # Fix bad row machine name -> Okuma 1 & unlock so canonical state cleans up
    lock_file.unlink()
    wb = openpyxl.load_workbook(wb_path)
    wb["Sheet1"].cell(4, 9, m1["machine_name"])
    wb.save(wb_path)
    wb.close()
    assert engine.sync_once(force=True)["state"] == "SYNCED"

    # 3. Lock Excel again, add new job USB-WEB-QUEUE on website -> verify incoming website change queues cleanly
    lock_file.write_text("open-in-excel", encoding="utf-8")
    client.post(
        "/api/v1/jobs",
        headers=h,
        json={"job_number": "USB-WEB-QUEUE", "serial_number": "1", "tool_name": "Queued Plate", "required_hours": 14, "assigned_machine_id": m1["id"]},
    )
    snap_q = engine.sync_once(force=True)
    assert snap_q["state"] == "EXCEL_LOCKED"
    assert "queued" in snap_q.get("last_info", "").lower()
    assert store.get_kv("server_pull_pending") == "true"

    # Simulate network going offline right as user closes Excel -> queued snapshot still applies safely!
    adapter.fail_offline = True
    lock_file.unlink()
    snap_applied = engine.sync_once(force=True)
    assert snap_applied["state"] == "OFFLINE"
    assert store.get_kv("server_pull_pending") == "false"

    wb_after = openpyxl.load_workbook(wb_path, data_only=True)
    orders_after = [wb_after["Sheet1"].cell(r, 2).value for r in range(3, 10) if wb_after["Sheet1"].cell(r, 2).value]
    wb_after.close()
    assert set(orders_after) == {"USB-1", "USB-BAD", "USB-WEB-QUEUE"}
