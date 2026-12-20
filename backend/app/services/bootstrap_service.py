from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.auth import Company
from app.models.system import ApplicationSetting

DEFAULT_SETTINGS = [
    ("auto_regenerate_reports", "true", "BOOLEAN", "Automatically queue report regeneration on committed changes"),
    ("report_generation_policy", "ON_CHANGE", "STRING", "Policy: ON_CHANGE, END_OF_SHIFT, DAILY, MANUAL"),
    ("report_daily_run_time", "23:30", "STRING", "Daily report generation time (HH:MM in company timezone)"),
    ("auto_shift_policy", "PLANNER_APPROVAL", "STRING", "Rescheduling policy: PLANNER_APPROVAL or AUTO_SHIFT"),
    ("csv_export_profile", "FLATTENED", "STRING", "Default CSV header profile: FLATTENED or MULTI_ROW"),
    ("backup_retention_days", "30", "INTEGER", "Number of days to retain automated database backups"),
    ("optional_network_share_path", "", "STRING", "Optional UNC or local mounted company share path for report copies"),
    ("workspace_passcode_enabled", "false", "BOOLEAN", "Optional shared workspace passcode protection for public web deployments"),
    ("workspace_passcode_hash", "", "STRING", "SHA-256 hash of shared workspace access passcode (never exposed in clear)"),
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

    existing_settings = {s.key for s in db.scalars(select(ApplicationSetting)).all()}
    for key, val, vtype, desc in DEFAULT_SETTINGS:
        if key not in existing_settings:
            db.add(ApplicationSetting(key=key, value=val, value_type=vtype, description=desc))

    db.flush()
    return company
