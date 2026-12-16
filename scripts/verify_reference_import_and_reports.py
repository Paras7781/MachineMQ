"""Import reference workbook into a separate development test database, generate sample Excel & CSV reports,
and compare the generated Excel workbook against the original company workbook.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REF_DB = ROOT / "storage" / "machinaiq_reference_verify.db"
if REF_DB.exists():
    REF_DB.unlink()

os.environ["APP_ENV"] = "development"
os.environ["DATABASE_URL"] = f"sqlite:///{REF_DB}"
os.environ["STORAGE_ROOT"] = str(ROOT / "storage")

sys.path.insert(0, str(ROOT / "backend"))

import openpyxl
from sqlalchemy import select
from app.core.config import get_settings
from app.core.database import Base, get_engine, get_session_factory
from app.core.security import AuthenticatedUser, hash_password
from app.importing.excel_importer import preview_or_import_excel
from app.models.auth import Role, User, UserRole
from app.models.job import ToolJob
from app.models.machine import Machine
from app.reporting.report_runner import run_report_generation
from app.services.bootstrap_service import ensure_system_baseline

get_settings.cache_clear()


def main() -> None:
    ref_path = ROOT / "reference" / "Master schedule for machine shop 20261118.xlsx"
    assert ref_path.exists(), f"Reference workbook not found: {ref_path}"

    Base.metadata.create_all(bind=get_engine())
    with get_session_factory()() as db:
        company = ensure_system_baseline(db)
        admin_role = db.scalar(select(Role).where(Role.code == "ADMIN"))
        user = User(
            company_id=company.id,
            employee_id="EMP-VERIFY",
            username="verify_admin",
            full_name="Verification Runner",
            password_hash=hash_password("VerifyPass123!"),
            is_active=True,
        )
        db.add(user)
        db.flush()
        db.add(UserRole(user_id=user.id, role_id=admin_role.id))
        db.commit()

        actor = AuthenticatedUser(user=user, roles=["ADMIN"], permissions={"imports:execute", "reports:generate"})
        res = preview_or_import_excel(
            db,
            filename=ref_path.name,
            file_bytes=ref_path.read_bytes(),
            actor=actor,
            dry_run=False,
            create_missing_machines=True,
        )
        print("=== IMPORT SUMMARY (SEPARATE TEST DB) ===")
        print(f"Database: {REF_DB}")
        print(f"Machines created: {res['created_machines_count']}, Jobs created: {res['created_jobs_count']}, Errors: {res['error_rows']}")

        machines = db.scalars(select(Machine).order_by(Machine.sort_order)).all()
        print("Machines:", [(m.machine_code, m.machine_name, m.specifications) for m in machines])

        jobs = db.scalars(select(ToolJob).order_by(ToolJob.id)).all()
        print(f"Jobs count: {len(jobs)}")
        for j in jobs[:6]:
            print(
                f"  Sr={j.serial_number} | Tool={j.tool_name} | Req={j.required_minutes/60:.2f}h | "
                f"Comp={j.completed_minutes/60:.2f}h | Rem={j.remaining_minutes/60:.2f}h | "
                f"Status={j.status} | Mach={j.assigned_machine.machine_code if j.assigned_machine else None}"
            )

        records = run_report_generation(
            db,
            planning_year=2026,
            planning_month=11,
            trigger_reason="reference_verification",
            triggered_by_id=user.id,
        )
        print("\n=== GENERATED SAMPLE REPORTS ===")
        for fmt, rec in records.items():
            print(f"  {fmt}: {rec.file_path} ({rec.file_size_bytes} bytes)")

        # Compare generated Excel against original workbook
        wb_orig = openpyxl.load_workbook(ref_path, data_only=False)
        wb_gen = openpyxl.load_workbook(records["XLSX"].file_path, data_only=False)

        print("\n=== EXCEL COMPARISON ===")
        print("Orig sheets:", wb_orig.sheetnames)
        print("Gen  sheets:", wb_gen.sheetnames)

        ws_o = wb_orig["Monthly Planning"]
        ws_g = wb_gen["Monthly Planning"]
        print(f"Orig Monthly Planning dims: rows={ws_o.max_row}, cols={ws_o.max_column}")
        print(f"Gen  Monthly Planning dims: rows={ws_g.max_row}, cols={ws_g.max_column}")
        print(f"Orig A1={ws_o['A1'].value!r} | Gen A1={ws_g['A1'].value!r}")
        print(f"Orig B2:B7={[ws_o.cell(r,2).value for r in range(2,8)]}")
        print(f"Gen  B2:B7={[ws_g.cell(r,2).value for r in range(2,8)]}")
        print(f"Orig A11:G11={[ws_o.cell(11,c).value for c in range(1,8)]}")
        print(f"Gen  A11:G11={[ws_g.cell(11,c).value for c in range(1,8)]}")

        ws_uo = wb_orig["UTILIZATION "]
        ws_ug = wb_gen["UTILIZATION "]
        print(f"Orig UTILIZATION merged: {[str(r) for r in ws_uo.merged_cells.ranges]}")
        print(f"Gen  UTILIZATION merged: {[str(r) for r in ws_ug.merged_cells.ranges]}")
        print(f"Orig UTILIZATION C7={getattr(ws_uo['C7'].value, 'text', ws_uo['C7'].value)!r}")
        print(f"Gen  UTILIZATION C7={ws_ug['C7'].value!r}")
        print(f"Orig UTILIZATION G3={ws_uo['G3'].value!r}")
        print(f"Gen  UTILIZATION G3={ws_ug['G3'].value!r}")


if __name__ == "__main__":
    main()

