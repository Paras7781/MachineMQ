"""Verify fail-closed multi-tenant startup authentication and env-driven owner bootstrap."""
import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings


def test_workspace_passcode_min_length_validated():
    with pytest.raises(ValueError, match="at least 4 characters"):
        Settings(APP_ENV="development", WORKSPACE_PASSCODE="123")


def test_multi_tenant_auth_locks_operational_and_admin_routes_from_first_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "mt_boot.db"
    storage_dir = tmp_path / "storage"
    dist_dir = tmp_path / "frontend_dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text("<html><body>MachinaIQ</body></html>", encoding="utf-8")

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("SECRET_KEY", "test-cutover-256bit-secret-key-at-least-32-chars")
    monkeypatch.setenv("OWNER_ADMIN_USERNAME", "boot_owner")
    monkeypatch.setenv("OWNER_ADMIN_PASSWORD", "BootOwnerPass!9")
    monkeypatch.setenv("DEFAULT_CLIENT_USERNAME", "boot_client")
    monkeypatch.setenv("DEFAULT_CLIENT_PASSWORD", "BootClientPass!9")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("STORAGE_ROOT", str(storage_dir))
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(dist_dir))

    get_settings.cache_clear()
    import app.core.database as db_mod
    db_mod._engine = None
    db_mod._SessionLocal = None
    import app.main as main_mod
    main_mod = importlib.reload(main_mod)

    try:
        with TestClient(main_mod.app) as client:
            for path in (
                "/api/v1/machines",
                "/api/v1/jobs",
                "/api/v1/jobs/spreadsheet",
                "/api/v1/reports/download/latest?year=2026&month=12&report_format=XLSX",
                "/api/v1/settings",
                "/api/v1/events/since",
                "/api/v1/events/stream",
                "/api/v1/admin/clients",
                "/api/v1/sync/state",
            ):
                assert client.get(path).status_code == 401, path

            assert client.get("/api/health").status_code == 200
            assert client.get("/api/ready").status_code == 200
            assert client.post("/api/v1/auth/login", json={"username": "boot_client", "password": "wrong"}).status_code == 401

            c_login = client.post("/api/v1/auth/login", json={"username": "boot_client", "password": "BootClientPass!9"})
            assert c_login.status_code == 200
            assert client.get("/api/v1/machines").status_code == 200
            assert client.get("/api/v1/admin/clients").status_code == 403

            reg = client.post("/api/v1/sync/clients", json={"client_name": "ShopPC", "device_name": "PC1"})
            assert reg.status_code == 201
            raw_token = reg.json()["sync_token"]

            with TestClient(main_mod.app) as anon_sync:
                assert anon_sync.get("/api/v1/sync/state").status_code == 401
                assert anon_sync.get("/api/v1/sync/state", headers={"X-Sync-Token": raw_token}).status_code == 200
                assert anon_sync.get("/api/v1/machines", headers={"X-Sync-Token": raw_token}).status_code == 401
    finally:
        get_settings.cache_clear()
        db_mod._engine = None
        db_mod._SessionLocal = None
