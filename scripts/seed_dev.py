"""Development-only sample seed data (M1-M5 and representative tool jobs A-J).
NEVER runs in production mode. Does not mark partially completed jobs as RUNNING.
"""
import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import Base, get_engine, get_session_factory
from app.core.security import hash_password
from app.models.auth import Role, User, UserRole
from app.models.job import DailyMachineAllocation, JobMachineCompatibility, MachineJobQueue, ToolJob
from app.models.machine import Machine, MachineCapability, MachineCategory
from app.scheduling.calculations import hours_to_minutes
from app.services.bootstrap_service import ensure_system_baseline


def main() -> None:
    parser = argparse.ArgumentParser(description="Insert development-only MachinaIQ demonstration records.")
    parser.add_argument(
        "--confirm-demo-data",
        action="store_true",
        help="Explicitly confirm that sample production records will be inserted.",
    )
    args = parser.parse_args()
    if not args.confirm_demo_data:
        parser.error("Pass --confirm-demo-data to explicitly insert development sample records.")

    settings = get_settings()
    if settings.APP_ENV.lower() not in {"development", "testing"}:
        parser.error(f"Refusing to insert demonstration seed data when APP_ENV={settings.APP_ENV!r}.")

    Base.metadata.create_all(bind=get_engine())
    tz = ZoneInfo(settings.COMPANY_TIMEZONE)
    today = datetime.now(tz).date()

    with get_session_factory()() as db:
        company = ensure_system_baseline(db)

        # Development demo users (never for production!)
        demo_users = [
            ("EMP-001", "admin", "System Administrator", "ADMIN", "Admin@12345"),
            ("EMP-002", "planner", "Rajesh Kulkarni (Planner)", "PLANNER", "Planner@12345"),
            ("EMP-003", "operator", "Suresh Patil (Operator)", "OPERATOR", "Operator@12345"),
            ("EMP-004", "supervisor", "Vikram Deshmukh (Supervisor)", "SUPERVISOR", "Supervisor@12345"),
            ("EMP-005", "viewer", "Plant Management", "VIEWER", "Viewer@12345"),
        ]
        for emp_id, uname, fname, role_code, pwd in demo_users:
            if not db.scalar(select(User).where(User.username == uname)):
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
                role = db.scalar(select(Role).where(Role.code == role_code))
                db.add(UserRole(user_id=u.id, role_id=role.id))

        # Categories
        cat_specs = [
            ("FINISH", "Finish machining", "High-precision finish CNC machining centers", 1),
            ("ROUGH", "Rough machining", "Heavy-duty roughing & cavity milling centers", 2),
            ("PAD_BLOCK", "Pad/block machining", "Pad, bolster, and block machining centers", 3),
        ]
        cat_map = {}
        for code, name, desc, order in cat_specs:
            c = db.scalar(select(MachineCategory).where(MachineCategory.company_id == company.id, MachineCategory.code == code))
            if not c:
                c = MachineCategory(company_id=company.id, code=code, name=name, description=desc, sort_order=order)
                db.add(c)
                db.flush()
            cat_map[code] = c

        # Initial 5 verified machines (configurable, dynamic in DB)
        machine_specs = [
            ("M1", "Okoma 1", "FINISH", "Okuma", "MB-56VA", "3-Axis VMC, 15000 RPM", "1050 x 560 x 460 mm", "Bay A1", 1, ["Finish machining", "Contouring"]),
            ("M2", "Okoma 2", "FINISH", "Okuma", "MB-66VA", "3-Axis VMC, 15000 RPM", "1500 x 660 x 560 mm", "Bay A2", 2, ["Finish machining", "Contouring"]),
            ("M3", "SNK", "ROUGH", "Shin Nippon Koki", "RB-2VM", "Double Column Machining Center", "3000 x 1800 x 900 mm", "Bay B1", 3, ["Rough machining", "Heavy milling"]),
            ("M4", "Nicolus", "PAD_BLOCK", "Nicolas Correa", "FP-30", "Bed Type Milling Machine", "2500 x 1200 x 1000 mm", "Bay C1", 4, ["Pad/block machining", "Drilling"]),
            ("M5", "Hardford", "PAD_BLOCK", "Hartford", "LG-1370", "Vertical Machining Center", "1370 x 700 x 660 mm", "Bay C2", 5, ["Pad/block machining", "Boring"]),
        ]
        machine_map = {}
        for code, name, cat_code, mfg, mdl, specs, dims, loc, order, ops in machine_specs:
            m = db.scalar(select(Machine).where(Machine.company_id == company.id, Machine.machine_code == code))
            if not m:
                m = Machine(
                    company_id=company.id,
                    category_id=cat_map[cat_code].id,
                    machine_code=code,
                    machine_name=name,
                    manufacturer=mfg,
                    model=mdl,
                    specifications=specs,
                    machining_dimensions=dims,
                    daily_available_minutes=1320,
                    default_shift_config="Mon-Sat 22h (06:00-04:00)",
                    location=loc,
                    operational_status="IDLE",
                    is_active=True,
                    sort_order=order,
                )
                db.add(m)
                db.flush()
                for op in ops:
                    db.add(MachineCapability(machine_id=m.id, operation_type=op))
            machine_map[code] = m

        # Representative demonstration jobs A - J (demo only; none auto-marked RUNNING)
        demo_jobs = [
            ("1", "JOB-2026-001", "A - Pad", "Pad/block machining", 36.0, 12.0, "M4", "HIGH", "PAUSED"),
            ("2", "JOB-2026-002", "B - Lower tool", "Finish machining", 50.0, 0.0, "M2", "HIGH", "SCHEDULED"),
            ("3", "JOB-2026-003", "C - Upper Tool", "Finish machining", 44.0, 0.0, "M1", "NORMAL", "SCHEDULED"),
            ("4", "JOB-2026-004", "D - Cavity Roughing", "Rough machining", 64.0, 20.0, "M3", "NORMAL", "PAUSED"),
            ("5", "JOB-2026-005", "E - Binder Block", "Pad/block machining", 28.0, 0.0, "M5", "NORMAL", "SCHEDULED"),
            ("6", "JOB-2026-006", "F - Punch Holder", "Finish machining", 32.0, 0.0, "M1", "LOW", "SCHEDULED"),
            ("7", "JOB-2026-007", "G - Die Shoe", "Rough machining", 48.0, 0.0, "M3", "NORMAL", "SCHEDULED"),
            ("8", "JOB-2026-008", "H - Stripper Plate", "Pad/block machining", 24.0, 24.0, "M4", "NORMAL", "COMPLETED"),
            ("9", "JOB-2026-009", "I - Insert Set", "Finish machining", 18.0, 0.0, "M2", "NORMAL", "SCHEDULED"),
            ("10", "JOB-2026-010", "J - Trim Steel", "Pad/block machining", 22.0, 0.0, None, "LOW", "PENDING"),
        ]
        for idx, (sno, jnum, tname, op, req_h, comp_h, m_code, prio, st) in enumerate(demo_jobs, start=1):
            if db.scalar(select(ToolJob).where(ToolJob.company_id == company.id, ToolJob.job_number == jnum)):
                continue
            req_m = hours_to_minutes(req_h)
            comp_m = hours_to_minutes(comp_h)
            rem_m = max(0, req_m - comp_m)
            m_obj = machine_map.get(m_code) if m_code else None
            job = ToolJob(
                company_id=company.id,
                job_number=jnum,
                serial_number=sno,
                tool_name=tname,
                operation_type=op,
                required_minutes=req_m,
                completed_minutes=comp_m,
                remaining_minutes=rem_m,
                setup_minutes=30,
                assigned_machine_id=m_obj.id if m_obj else None,
                priority=prio,
                status=st,
                delivery_deadline=datetime.now(tz) + timedelta(days=5 + idx),
                notes="Development demonstration seed record",
            )
            db.add(job)
            db.flush()
            if m_obj:
                db.add(JobMachineCompatibility(job_id=job.id, machine_id=m_obj.id))
                if st != "COMPLETED":
                    db.add(MachineJobQueue(machine_id=m_obj.id, job_id=job.id, queue_position=idx))
                    # Seed 2 days of sample allocations on Mon-Sat
                    alloc_day = today if today.weekday() != 6 else today + timedelta(days=1)
                    db.add(
                        DailyMachineAllocation(
                            machine_id=m_obj.id,
                            job_id=job.id,
                            allocation_date=alloc_day,
                            planned_minutes=min(rem_m, 720),
                        )
                    )

        db.commit()
        print("Development seed data populated successfully.")


if __name__ == "__main__":
    main()

