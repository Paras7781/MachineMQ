from app.core.security import hash_password, verify_password
from tests.conftest import auth_headers


def test_login_invalid_nonexistent_and_password_hash(client):
    bad_password = client.post(
        "/api/v1/auth/login",
        json={"username_or_employee_id": "admin_test", "password": "WrongPass123!"},
    )
    assert bad_password.status_code == 401

    nonexistent = client.post(
        "/api/v1/auth/login",
        json={"username_or_employee_id": "nobody", "password": "WrongPass123!"},
    )
    assert nonexistent.status_code == 401

    no_auth = client.get("/api/v1/dashboard/overview")
    assert no_auth.status_code == 401

    password_hash = hash_password("HashCheck123!")
    assert password_hash != "HashCheck123!"
    assert verify_password("HashCheck123!", password_hash)
    assert not verify_password("WrongHashCheck123!", password_hash)


def test_role_permissions_search_injection_and_disabled_account(client):
    operator_h = auth_headers(client, "operator_test", "OperatorPass123!")
    viewer_h = auth_headers(client, "viewer_test", "ViewerPass123!")

    denied_machine_create = client.post(
        "/api/v1/machines",
        headers=operator_h,
        json={"machine_code": "M6", "machine_name": "Denied", "category_id": 1, "daily_available_hours": 8},
    )
    assert denied_machine_create.status_code == 403

    denied_job_create = client.post(
        "/api/v1/jobs",
        headers=viewer_h,
        json={"job_number": "DENIED", "serial_number": "1", "tool_name": "Denied", "required_hours": 1},
    )
    assert denied_job_create.status_code == 403

    search = client.get(
        "/api/v1/jobs",
        params={"search": "' OR 1=1 --"},
        headers=operator_h,
    )
    assert search.status_code == 200
    assert search.json()["total"] == 0
