"""Idempotent system baseline, default tenant preservation, and env-driven owner bootstrap."""
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.models.auth import Company, User
from app.services.licensing_service import ensure_company_default_settings
from app.services.tools_catalog_service import ensure_default_tools_catalog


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
            license_type="PURCHASED",
            license_status="ACTIVE",
            is_lifetime=True,
            retention_days=90,
        )
        db.add(company)
        db.flush()

    # Backfill any legacy NULL company_id records safely to DEFAULT (idempotent)
    for tbl in (
        "notifications",
        "audit_logs",
        "realtime_events",
        "report_templates",
        "report_generation_jobs",
        "generated_reports",
        "import_batches",
        "application_settings",
    ):
        try:
            db.execute(
                text(f"UPDATE {tbl} SET company_id = :cid WHERE company_id IS NULL"),
                {"cid": company.id},
            )
        except Exception:
            pass

    ensure_company_default_settings(db, company.id)
    ensure_default_tools_catalog(db, company.id)

    # Bootstrap Application Owner (Super Admin) STRICTLY from environment variables (never hardcoded!)
    owner_user = (settings.OWNER_ADMIN_USERNAME or "").strip()
    owner_pass = (settings.OWNER_ADMIN_PASSWORD or "").strip()
    if owner_user and owner_pass:
        existing_owner = db.scalar(select(User).where(User.username == owner_user))
        if not existing_owner:
            db.add(
                User(
                    company_id=company.id,
                    employee_id=f"OWNER-{owner_user.upper()[:16]}",
                    username=owner_user,
                    full_name=settings.OWNER_ADMIN_FULL_NAME or "Application Owner",
                    email=settings.OWNER_ADMIN_EMAIL or None,
                    password_hash=hash_password(owner_pass),
                    is_super_admin=True,
                    role="SUPER_ADMIN",
                    activation_status="ACTIVE",
                    is_active=True,
                )
            )
        elif existing_owner.is_super_admin:
            existing_owner.role = "SUPER_ADMIN"
            existing_owner.activation_status = "ACTIVE"
            existing_owner.is_active = True

    # Optional env-var bootstrap for existing DEFAULT client workspace login
    def_user = (settings.DEFAULT_CLIENT_USERNAME or "").strip()
    def_pass = (settings.DEFAULT_CLIENT_PASSWORD or "").strip()
    if def_user and def_pass:
        existing_client = db.scalar(select(User).where(User.username == def_user))
        if not existing_client:
            db.add(
                User(
                    company_id=company.id,
                    employee_id=f"CLIENT-{def_user.upper()[:16]}",
                    username=def_user,
                    full_name=settings.COMPANY_NAME,
                    password_hash=hash_password(def_pass),
                    is_super_admin=False,
                    role="CLIENT_ADMIN",
                    activation_status="ACTIVE",
                    is_active=True,
                )
            )
        elif not existing_client.is_super_admin and not existing_client.role:
            existing_client.role = "CLIENT_ADMIN"

    db.flush()
    return company
