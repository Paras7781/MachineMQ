from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.permissions import ALL_PERMISSIONS, ROLE_DEFAULT_PERMISSIONS
from app.models.auth import Company, Permission, Role, RolePermission
from app.models.system import ApplicationSetting

ROLE_DESCRIPTIONS = {
    "ADMIN": ("Administrator", "Full system administration, machines, users, calendar, imports, and settings"),
    "PLANNER": ("Production Planner", "Job creation, machine assignment, monthly scheduling, queue ordering, urgent insertion"),
    "OPERATOR": ("Machine Operator", "Shop-floor execution: start, update hours, pause, resume, complete, report breakdown"),
    "SUPERVISOR": ("Supervisor", "Floor monitoring, approve urgent interruptions/corrections, manage exceptions"),
    "VIEWER": ("Management / Viewer", "Read-only dashboards, schedules, utilization analytics, and report downloads"),
}

DEFAULT_SETTINGS = [
    ("auto_regenerate_reports", "true", "BOOLEAN", "Automatically queue report regeneration on committed changes"),
    ("report_generation_policy", "ON_CHANGE", "STRING", "Policy: ON_CHANGE, END_OF_SHIFT, DAILY, MANUAL"),
    ("report_daily_run_time", "23:30", "STRING", "Daily report generation time (HH:MM in company timezone)"),
    ("auto_shift_policy", "PLANNER_APPROVAL", "STRING", "Rescheduling policy: PLANNER_APPROVAL or AUTO_SHIFT"),
    ("csv_export_profile", "FLATTENED", "STRING", "Default CSV header profile: FLATTENED or MULTI_ROW"),
    ("backup_retention_days", "30", "INTEGER", "Number of days to retain automated database backups"),
    ("optional_network_share_path", "", "STRING", "Optional UNC or local mounted company share path for report copies"),
]


def ensure_system_baseline(db: Session) -> Company:
    settings = get_settings()

    company = db.scalar(select(Company).where(Company.code == "DEFAULT"))
    if not company:
        company = Company(
            code="DEFAULT",
            name=settings.COMPANY_NAME,
            timezone=settings.COMPANY_TIMEZONE,
            default_daily_capacity_minutes=0,
            is_active=True,
        )
        db.add(company)
        db.flush()

    existing_perms = {p.code: p for p in db.scalars(select(Permission)).all()}
    for code, module, desc in ALL_PERMISSIONS:
        if code not in existing_perms:
            perm = Permission(code=code, module=module, description=desc)
            db.add(perm)
            db.flush()
            existing_perms[code] = perm

    existing_roles = {r.code: r for r in db.scalars(select(Role)).all()}
    for role_code, (role_name, role_desc) in ROLE_DESCRIPTIONS.items():
        role = existing_roles.get(role_code)
        if not role:
            role = Role(code=role_code, name=role_name, description=role_desc, is_system=True)
            db.add(role)
            db.flush()
            existing_roles[role_code] = role

        current_perm_ids = {
            rp.permission_id
            for rp in db.scalars(select(RolePermission).where(RolePermission.role_id == role.id)).all()
        }
        for perm_code in ROLE_DEFAULT_PERMISSIONS.get(role_code, []):
            perm = existing_perms[perm_code]
            if perm.id not in current_perm_ids:
                db.add(RolePermission(role_id=role.id, permission_id=perm.id))

    existing_settings = {s.key for s in db.scalars(select(ApplicationSetting)).all()}
    for key, val, vtype, desc in DEFAULT_SETTINGS:
        if key not in existing_settings:
            db.add(ApplicationSetting(key=key, value=val, value_type=vtype, description=desc))

    db.flush()
    return company

