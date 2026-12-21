"""Commercial multi-tenant licensing, demo lifecycle, and workspace provisioning."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import secrets
import string
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.auth import AuthSession, Company
from app.models.system import ApplicationSetting

ACCESS_ACTIVE_DEMO = "ACTIVE_DEMO"
ACCESS_ACTIVE_PURCHASED = "ACTIVE_PURCHASED"
ACCESS_EXPIRED = "EXPIRED"
ACCESS_SUSPENDED = "SUSPENDED"

DEFAULT_COMPANY_SETTINGS = [
    ("auto_regenerate_reports", "true", "BOOLEAN", "Automatically queue report regeneration on committed changes"),
    ("report_generation_policy", "ON_CHANGE", "STRING", "Policy: ON_CHANGE, END_OF_SHIFT, DAILY, MANUAL"),
    ("report_daily_run_time", "23:30", "STRING", "Daily report generation time (HH:MM in company timezone)"),
    ("auto_shift_policy", "PLANNER_APPROVAL", "STRING", "Rescheduling policy: PLANNER_APPROVAL or AUTO_SHIFT"),
    ("csv_export_profile", "FLATTENED", "STRING", "Default CSV header profile: FLATTENED or MULTI_ROW"),
    ("backup_retention_days", "30", "INTEGER", "Number of days to retain automated database backups"),
    ("optional_network_share_path", "", "STRING", "Optional UNC or local mounted company share path for report copies"),
]


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_license_state(company: Company, now: Optional[datetime] = None) -> str:
    """Authoritative server-side evaluation of a client company's license state."""
    ref = _as_utc(now) or datetime.now(timezone.utc)
    if not company.is_active or (company.license_status or "ACTIVE").upper() == "SUSPENDED":
        return ACCESS_SUSPENDED
    expires = _as_utc(company.expires_at)
    if not company.is_lifetime and expires is not None and expires <= ref:
        return ACCESS_EXPIRED
    if (company.license_type or "PURCHASED").upper() == "DEMO":
        return ACCESS_ACTIVE_DEMO
    return ACCESS_ACTIVE_PURCHASED


def compute_days_remaining(company: Company, now: Optional[datetime] = None) -> Optional[int]:
    if company.is_lifetime or company.expires_at is None:
        return None
    ref = _as_utc(now) or datetime.now(timezone.utc)
    expires = _as_utc(company.expires_at)
    assert expires is not None
    diff_seconds = (expires - ref).total_seconds()
    if diff_seconds <= 0:
        return 0
    return int(math.ceil(diff_seconds / 86400.0))


def is_company_access_allowed(company: Company, now: Optional[datetime] = None) -> bool:
    return compute_license_state(company, now) in (ACCESS_ACTIVE_DEMO, ACCESS_ACTIVE_PURCHASED)


def build_blocked_payload(company: Company, now: Optional[datetime] = None) -> dict:
    state = compute_license_state(company, now)
    settings = get_settings()
    if state == ACCESS_SUSPENDED:
        detail = (
            f"Access for {company.name} is currently suspended."
            + (f" Reason: {company.suspension_reason}." if company.suspension_reason else "")
            + f" {settings.OWNER_CONTACT_INFO}"
        )
    else:
        exp_str = _as_utc(company.expires_at).strftime("%Y-%m-%d %H:%M UTC") if company.expires_at else "expired"
        detail = (
            f"The {'demo' if company.license_type == 'DEMO' else 'license'} for {company.name} expired on {exp_str}. "
            f"Your data is safely preserved for {company.retention_days} days. {settings.OWNER_CONTACT_INFO}"
        )
    return {
        "detail": detail,
        "access_state": state,
        "license_type": company.license_type,
        "company_name": company.name,
        "company_code": company.code,
        "expires_at": _as_utc(company.expires_at).isoformat() if company.expires_at else None,
        "suspension_reason": company.suspension_reason,
        "retention_days": company.retention_days,
        "owner_contact": settings.OWNER_CONTACT_INFO,
        "contact_owner": True,
    }


def revoke_company_sessions(db: Session, company_id: int) -> int:
    """Immediately revoke all active login sessions for a company."""
    now = datetime.now(timezone.utc)
    res = db.execute(
        update(AuthSession)
        .where(
            AuthSession.company_id == company_id,
            AuthSession.is_super_admin.is_(False),
            AuthSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    return int(res.rowcount or 0)


def ensure_company_default_settings(db: Session, company_id: int) -> None:
    existing = {
        s.key: s
        for s in db.scalars(
            select(ApplicationSetting).where(ApplicationSetting.company_id == company_id)
        ).all()
    }
    for key, val, vtype, desc in DEFAULT_COMPANY_SETTINGS:
        if key not in existing:
            db.add(
                ApplicationSetting(
                    company_id=company_id,
                    key=key,
                    value=val,
                    value_type=vtype,
                    description=desc,
                )
            )
    db.flush()


def generate_secure_password(length: int = 14) -> str:
    alphabet = string.ascii_letters + string.digits + "@#$%&*!"
    # Guarantee complexity across all character classes
    base = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice("@#$%&*!"),
    ]
    base.extend(secrets.choice(alphabet) for _ in range(max(8, length - 4)))
    secrets.SystemRandom().shuffle(base)
    return "".join(base)


def serialize_company_license(company: Company, now: Optional[datetime] = None) -> dict:
    state = compute_license_state(company, now)
    days_left = compute_days_remaining(company, now)
    return {
        "company_id": company.id,
        "company_code": company.code,
        "company_name": company.name,
        "timezone": company.timezone,
        "license_type": company.license_type,
        "license_status": company.license_status,
        "access_state": state,
        "is_lifetime": bool(company.is_lifetime),
        "trial_started_at": _as_utc(company.trial_started_at).isoformat() if company.trial_started_at else None,
        "license_starts_at": _as_utc(company.license_starts_at).isoformat() if company.license_starts_at else None,
        "expires_at": _as_utc(company.expires_at).isoformat() if company.expires_at else None,
        "days_remaining": days_left,
        "suspended_at": _as_utc(company.suspended_at).isoformat() if company.suspended_at else None,
        "suspension_reason": company.suspension_reason,
        "contact_name": company.contact_name,
        "contact_email": company.contact_email,
        "contact_phone": company.contact_phone,
        "retention_days": company.retention_days,
        "max_machines": company.max_machines,
        "notes": company.notes,
        "last_activity_at": _as_utc(company.last_activity_at).isoformat() if company.last_activity_at else None,
        "created_at": _as_utc(company.created_at).isoformat() if company.created_at else None,
    }


def apply_demo_duration(company: Company, duration_days: int, *, from_now: bool = False) -> None:
    now = datetime.now(timezone.utc)
    if company.trial_started_at is None:
        company.trial_started_at = now
    if company.license_starts_at is None:
        company.license_starts_at = now
    current_exp = _as_utc(company.expires_at)
    anchor = now if (from_now or current_exp is None or current_exp < now) else current_exp
    company.license_type = "DEMO"
    company.is_lifetime = False
    company.expires_at = anchor + timedelta(days=int(duration_days))
