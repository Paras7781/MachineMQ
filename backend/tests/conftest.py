import os
from pathlib import Path
import tempfile
import pytest
from fastapi.testclient import TestClient

# Configure isolated test environment BEFORE importing app modules
_tmp_dir = tempfile.mkdtemp(prefix="machinaiq_test_")
os.environ["APP_ENV"] = "testing"
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmp_dir) / 'test.db'}"
os.environ["STORAGE_ROOT"] = str(Path(_tmp_dir) / "storage")
os.environ["SECRET_KEY"] = "test-secret-key-at-least-32-characters-long"
os.environ["REPORT_DEBOUNCE_SECONDS"] = "0"

from app.core.config import get_settings  # noqa: E402
from app.core.database import Base, get_engine, get_session_factory  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models.auth import Role, User, UserRole  # noqa: E402
from app.models.machine import Machine, MachineCategory  # noqa: E402
from app.services.bootstrap_service import ensure_system_baseline  # noqa: E402

get_settings.cache_clear()


@pytest.fixture(autouse=True)
def reset_db():
    engine = get_engine()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with get_session_factory()() as db:
        company = ensure_system_baseline(db)

        users_spec = [
            ("EMP-01", "admin_test", "Admin User", "ADMIN", "AdminPass123!"),
            ("EMP-02", "planner_test", "Planner User", "PLANNER", "PlannerPass123!"),
            ("EMP-03", "operator_test", "Operator User", "OPERATOR", "OperatorPass123!"),
            ("EMP-04", "supervisor_test", "Supervisor User", "SUPERVISOR", "SupervisorPass123!"),
            ("EMP-05", "viewer_test", "Viewer User", "VIEWER", "ViewerPass123!"),
        ]
        for emp_id, uname, fname, rcode, pwd in users_spec:
            u = User(
                company_id=company.id,
                employee_id=emp_id,
                username=uname,
                full_name=fname,
                password_hash=hash_password(pwd),
                is_active=True,
            )
            db.add(u)
            db.flush()
            r = db.query(Role).filter(Role.code == rcode).one()
            db.add(UserRole(user_id=u.id, role_id=r.id))

        cat_fin = MachineCategory(company_id=company.id, code="FINISH", name="Finish machining", sort_order=1)
        cat_rough = MachineCategory(company_id=company.id, code="ROUGH", name="Rough machining", sort_order=2)
        cat_pad = MachineCategory(company_id=company.id, code="PAD", name="Pad/block machining", sort_order=3)
        db.add_all([cat_fin, cat_rough, cat_pad])
        db.flush()

        machines = [
            Machine(company_id=company.id, category_id=cat_fin.id, machine_code="M1", machine_name="Okoma 1", daily_available_minutes=1320, sort_order=1),
            Machine(company_id=company.id, category_id=cat_fin.id, machine_code="M2", machine_name="Okoma 2", daily_available_minutes=1320, sort_order=2),
            Machine(company_id=company.id, category_id=cat_rough.id, machine_code="M3", machine_name="SNK", daily_available_minutes=1320, sort_order=3),
            Machine(company_id=company.id, category_id=cat_pad.id, machine_code="M4", machine_name="Nicolus", daily_available_minutes=1320, sort_order=4),
            Machine(company_id=company.id, category_id=cat_pad.id, machine_code="M5", machine_name="Hardford", daily_available_minutes=1320, sort_order=5),
        ]
        db.add_all(machines)
        db.commit()
    yield


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def auth_headers(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username_or_employee_id": username, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}

