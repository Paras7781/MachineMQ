"""Verify zero-setup-window startup protection when WORKSPACE_PASSCODE is configured."""
import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings


def test_workspace_passcode_min_length_validated():
    with pytest.raises(ValueError, match="at least 4 characters"):
        Settings(APP_ENV="development", WORKSPACE_PASSCODE="123")


def test_workspace_passcode_bootstraps_locked_from_first_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "ws_boot.db"
    storage_dir = tmp_path / "storage"
    dist_dir = tmp_path / "frontend_dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text("<html><body>MachinaIQ</body></html>", encoding="utf-8")

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("OPENAPI_ENABLED", "false")
    monkeypatch.setenv("SECRET_KEY", "test-cutover-256bit-secret-key-at-least-32-chars")
    monkeypatch.setenv("WORKSPACE_PASSCODE", "ShopFloor!Cutover2026")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("STORAGE_ROOT", str(storage_dir))
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(dist_dir))

    # Allow sqlite ONLY inside Settings validator bypass check? Wait: Settings rejects sqlite in production,
    # so test startup bootstrap under development+OPENAPI_ENABLED=false, then verify production config rules separately.
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    import app.core.database as db_mod
    db_mod._engine = None
    db_mod._SessionLocal = None
    import app.main as main_mod
    main_mod = importlib.reload(main_mod)

    try:
        with TestClient(main_mod.app) as client:
            # 1. Very first request MUST already see passcode_enabled=True, unlocked=False
            sec = client.get("/api/v1/workspace/security")
            assert sec.status_code == 200
            assert sec.json() == {"passcode_enabled": True, "unlocked": False}

            # 2. All operational, report, settings, SSE & sync endpoints MUST reject unauthenticated access
            protected_gets = [
                "/api/v1/machines",
                "/api/v1/jobs",
                "/api/v1/reports/download/latest?year=2026&month=12&report_format=XLSX",
                "/api/v1/reports/templates/client-schedule?format=xlsx",
                "/api/v1/settings",
                "/api/v1/events/since",
                "/api/v1/events/stream",
                "/api/v1/sync/clients",
                "/api/v1/sync/conflicts",
                "/api/v1/sync/logs",
                "/api/v1/sync/state",
            ]
            for path in protected_gets:
                r = client.get(path)
                assert r.status_code == 401, f"Expected 401 for unauthenticated GET {path}, got {r.status_code}"

            assert client.post("/api/v1/sync/push", json={"idempotency_key": "unauth-test-1", "rows": []}).status_code == 401
            assert client.post("/api/v1/sync/confirm-delete", json={"job_ids": [1]}).status_code == 401
            assert client.put("/api/v1/workspace/security", json={"enabled": False}).status_code == 401

            # 3. Health/ready remain reachable for Render probe, wrong passcode rejected
            assert client.get("/api/health").status_code == 200
            assert client.get("/api/ready").status_code == 200
            assert client.post("/api/v1/workspace/unlock", json={"passcode": "wrong-pass"}).status_code == 401

            # 4. Unlock sets HttpOnly cookie and grants full operational + sync token access
            ok_unlock = client.post("/api/v1/workspace/unlock", json={"passcode": "ShopFloor!Cutover2026"})
            assert ok_unlock.status_code == 200
            assert ok_unlock.json()["unlocked"] is True

            assert client.get("/api/v1/machines").status_code == 200
            settings_resp = client.get("/api/v1/settings")
            assert settings_resp.status_code == 200
            keys = [row["key"] for row in settings_resp.json()]
            assert "workspace_passcode_hash" not in keys

            # 5. Scoped X-Sync-Token works on /sync/state even without browser workspace cookie
            reg = client.post("/api/v1/sync/clients", json={"client_name": "ShopPC", "device_name": "PC1"})
            assert reg.status_code == 201
            raw_token = reg.json()["sync_token"]

            with TestClient(main_mod.app) as anon_sync_client:
                assert anon_sync_client.get("/api/v1/sync/state").status_code == 401
                assert anon_sync_client.get("/api/v1/sync/state", headers={"X-Sync-Token": raw_token}).status_code == 200
                assert anon_sync_client.get("/api/v1/machines", headers={"X-Sync-Token": raw_token}).status_code == 401

        # 6. Simulate existing DB (pre-cutover Neon state where workspace_passcode_enabled was false)
        #    and verify boot upgrades it to locked immediately without duplicate rows or error.
        with db_mod.get_session_factory()() as db:
            from app.models.system import ApplicationSetting
            from sqlalchemy import select
            row_en = db.scalar(select(ApplicationSetting).where(ApplicationSetting.key == "workspace_passcode_enabled"))
            row_hs = db.scalar(select(ApplicationSetting).where(ApplicationSetting.key == "workspace_passcode_hash"))
            row_en.value = "false"
            row_hs.value = ""
            db.commit()

        with TestClient(main_mod.app) as rebooted_client:
            assert rebooted_client.get("/api/v1/workspace/security").json() == {"passcode_enabled": True, "unlocked": False}
            assert rebooted_client.get("/api/v1/machines").status_code == 401
            assert rebooted_client.post("/api/v1/workspace/unlock", json={"passcode": "ShopFloor!Cutover2026"}).status_code == 200
    finally:
        monkeypatch.delenv("WORKSPACE_PASSCODE", raising=False)
        get_settings.cache_clear()
        db_mod._engine = None
        db_mod._SessionLocal = None
        importlib.reload(main_mod)
