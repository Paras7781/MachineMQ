import pytest
from app.core.config import Settings
from tests.conftest import auth_headers


def test_auth_required_and_authenticated_workspace_routes_accessible(client):
    # Legacy /users route stays removed; unauthenticated operational endpoints must reject with 401
    assert client.get("/api/v1/users").status_code == 401
    for path in (
        "/api/v1/dashboard/overview",
        "/api/v1/capacity/dashboard",
        "/api/v1/machines",
        "/api/v1/jobs",
        "/api/v1/planning/monthly?year=2026&month=11",
        "/api/v1/reports/status?year=2026&month=11",
        "/api/v1/audit-logs",
        "/api/v1/settings",
    ):
        assert client.get(path).status_code == 401, path

    h = auth_headers(client)
    for path in (
        "/api/v1/dashboard/overview",
        "/api/v1/capacity/dashboard",
        "/api/v1/machines",
        "/api/v1/jobs",
        "/api/v1/planning/monthly?year=2026&month=11",
        "/api/v1/reports/status?year=2026&month=11",
        "/api/v1/audit-logs",
        "/api/v1/settings",
    ):
        assert client.get(path, headers=h).status_code == 200, path


def test_input_validation_sql_injection_upload_and_production_settings(client):
    h = auth_headers(client)
    # Invalid negative & >24h daily capacity rejected
    assert client.post(
        "/api/v1/machines",
        headers=h,
        json={"machine_code": "BAD-NEG", "machine_name": "Bad", "category_id": 1, "daily_available_hours": -2},
    ).status_code == 422
    assert client.post(
        "/api/v1/machines",
        headers=h,
        json={"machine_code": "BAD-25", "machine_name": "Bad", "category_id": 1, "daily_available_hours": 25},
    ).status_code == 422

    # SQL injection payload handled safely via parameterized SQLAlchemy queries
    search = client.get("/api/v1/jobs", headers=h, params={"search": "' OR 1=1 --"})
    assert search.status_code == 200
    assert search.json()["total"] == 0

    # Untrusted file upload validation rejects non-.xlsx and corrupt binary files
    bad_ext = client.post(
        "/api/v1/imports/preview",
        headers=h,
        files={"file": ("evil.txt", b"not an excel workbook", "text/plain")},
    )
    assert bad_ext.status_code == 400
    bad_zip = client.post(
        "/api/v1/imports/preview",
        headers=h,
        files={"file": ("corrupt.xlsx", b"corrupt-bytes", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert bad_zip.status_code == 400

    # Production config rejects SQLite fallback or exposed OpenAPI
    with pytest.raises(ValueError):
        Settings(APP_ENV="production", DATABASE_URL="sqlite:///./local.db", OPENAPI_ENABLED=False)
    with pytest.raises(ValueError):
        Settings(APP_ENV="production", DATABASE_URL="postgresql://u:p@host/db", OPENAPI_ENABLED=True)
    prod = Settings(APP_ENV="production", DATABASE_URL="postgres://u:p@host/db", OPENAPI_ENABLED=False)
    assert prod.DATABASE_URL.startswith("postgresql+psycopg://")
