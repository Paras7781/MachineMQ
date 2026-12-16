import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
DB_PATH = ROOT / "storage" / "machinaiq_e2e_browser.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
if DB_PATH.exists():
    DB_PATH.unlink()

os.environ["APP_ENV"] = "testing"
os.environ["DATABASE_URL"] = f"sqlite:///{DB_PATH.as_posix()}"
os.environ["STORAGE_ROOT"] = str(DB_PATH.parent)
os.environ["SECRET_KEY"] = "e2e-test-secret-key-at-least-32-characters-long"
os.environ["REPORT_DEBOUNCE_SECONDS"] = "0"

from app.core.database import Base, get_engine, get_session_factory
from app.core.security import hash_password
from app.models.auth import Role, User, UserRole
from app.models.job import MachineJobQueue, ToolJob
from app.models.machine import Machine, MachineCategory
from app.services.bootstrap_service import ensure_system_baseline


def main() -> None:
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    with get_session_factory()() as db:
        company = ensure_system_baseline(db)

        specs = [
            ("EMP-01", "admin_test", "Admin User", "ADMIN", "AdminPass123!"),
            ("EMP-02", "planner_test", "Planner User", "PLANNER", "PlannerPass123!"),
            ("EMP-03", "operator_test", "Operator User", "OPERATOR", "OperatorPass123!"),
            ("EMP-04", "supervisor_test", "Supervisor User", "SUPERVISOR", "SupervisorPass123!"),
            ("EMP-05", "viewer_test", "Viewer User", "VIEWER", "ViewerPass123!"),
        ]
        for emp_id, username, full_name, role_code, password in specs:
            user = User(
                company_id=company.id,
                employee_id=emp_id,
                username=username,
                full_name=full_name,
                password_hash=hash_password(password),
                is_active=True,
            )
            db.add(user)
            db.flush()
            role = db.query(Role).filter(Role.code == role_code).one()
            db.add(UserRole(user_id=user.id, role_id=role.id))

        categories = [
            MachineCategory(company_id=company.id, code="FINISH", name="Finish machining", sort_order=1),
            MachineCategory(company_id=company.id, code="ROUGH", name="Rough machining", sort_order=2),
            MachineCategory(company_id=company.id, code="PAD", name="Pad/block machining", sort_order=3),
        ]
        db.add_all(categories)
        db.flush()

        machines = [
            Machine(company_id=company.id, category_id=categories[0].id, machine_code="M1", machine_name="Okoma 1", daily_available_minutes=1320, sort_order=1),
            Machine(company_id=company.id, category_id=categories[0].id, machine_code="M2", machine_name="Okoma 2", daily_available_minutes=1320, sort_order=2),
            Machine(company_id=company.id, category_id=categories[1].id, machine_code="M3", machine_name="SNK", daily_available_minutes=1320, sort_order=3),
            Machine(company_id=company.id, category_id=categories[2].id, machine_code="M4", machine_name="Nicolus", daily_available_minutes=1320, sort_order=4),
            Machine(company_id=company.id, category_id=categories[2].id, machine_code="M5", machine_name="Hardford", daily_available_minutes=1320, sort_order=5),
        ]
        db.add_all(machines)
        db.flush()

        operator = db.query(User).filter(User.username == "operator_test").one()
        job = ToolJob(
            company_id=company.id,
            job_number="E2E-B-50",
            serial_number="B",
            tool_name="B - Lower tool",
            required_minutes=3000,
            completed_minutes=0,
            remaining_minutes=3000,
            setup_minutes=0,
            assigned_machine_id=machines[1].id,
            assigned_operator_id=operator.id,
            priority="HIGH",
            status="SCHEDULED",
            is_urgent=False,
        )
        db.add(job)
        db.flush()
        db.add(MachineJobQueue(machine_id=machines[1].id, job_id=job.id, queue_position=1))
        db.commit()

    print(DB_PATH)


if __name__ == "__main__":
    main()
