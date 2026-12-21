"""Owner-only Super Admin Panel API for multi-client workspace, credential & license management."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
import re
from typing import Optional
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import WorkspaceActor, hash_password, require_super_admin
from app.models.auth import AuthSession, Company, User
from app.models.job import DailyMachineAllocation, ToolJob
from app.models.machine import Machine, MachineCategory, MachineFamily
from app.models.sync import SyncClient
from app.models.system import ApplicationSetting, AuditLog, Notification
from app.models.calendar import Holiday, Shift
from app.reporting.client_schedule_codec import generate_client_schedule_csv, generate_client_schedule_excel
from app.services.audit_service import record_audit
from app.services.licensing_service import (
    ACCESS_ACTIVE_DEMO,
    ACCESS_ACTIVE_PURCHASED,
    ACCESS_EXPIRED,
    ACCESS_SUSPENDED,
    apply_demo_duration,
    compute_license_state,
    ensure_company_default_settings,
    generate_secure_password,
    revoke_company_sessions,
    serialize_company_license,
)

router = APIRouter(prefix="/admin", tags=["Super Admin"])


class CreateClientRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=32)
    name: str = Field(..., min_length=2, max_length=200)
    timezone: str = Field("Asia/Kolkata", max_length=64)
    contact_name: Optional[str] = Field(None, max_length=150)
    contact_email: Optional[str] = Field(None, max_length=200)
    contact_phone: Optional[str] = Field(None, max_length=64)
    license_type: str = Field("DEMO")  # DEMO | PURCHASED
    duration_days: Optional[int] = Field(15, ge=1, le=3650)
    expires_at: Optional[datetime] = None
    is_lifetime: bool = False
    retention_days: int = Field(90, ge=7, le=3650)
    max_machines: Optional[int] = Field(None, ge=1, le=10000)
    notes: Optional[str] = None
    admin_username: str = Field(..., min_length=3, max_length=64)
    admin_full_name: Optional[str] = Field(None, max_length=150)
    admin_email: Optional[str] = Field(None, max_length=200)
    admin_password: Optional[str] = Field(None, min_length=8, max_length=256)


class UpdateClientRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=200)
    timezone: Optional[str] = Field(None, max_length=64)
    contact_name: Optional[str] = Field(None, max_length=150)
    contact_email: Optional[str] = Field(None, max_length=200)
    contact_phone: Optional[str] = Field(None, max_length=64)
    retention_days: Optional[int] = Field(None, ge=7, le=3650)
    max_machines: Optional[int] = Field(None, ge=1, le=10000)
    notes: Optional[str] = None


class ExtendDemoRequest(BaseModel):
    days: Optional[int] = Field(None, ge=1, le=3650)
    expires_at: Optional[datetime] = None


class ConvertPurchasedRequest(BaseModel):
    is_lifetime: bool = False
    duration_days: Optional[int] = Field(None, ge=1, le=36500)
    expires_at: Optional[datetime] = None
    note: Optional[str] = None


class SuspendRequest(BaseModel):
    reason: str = Field("Suspended by application owner", min_length=2, max_length=500)


class ReactivateRequest(BaseModel):
    extend_days: Optional[int] = Field(None, ge=1, le=3650)
    is_lifetime: Optional[bool] = None
    expires_at: Optional[datetime] = None


class CreateClientUserRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    full_name: str = Field(..., min_length=2, max_length=150)
    email: Optional[str] = Field(None, max_length=200)
    password: Optional[str] = Field(None, min_length=8, max_length=256)


class ResetPasswordRequest(BaseModel):
    new_password: Optional[str] = Field(None, min_length=8, max_length=256)


class ToggleUserRequest(BaseModel):
    is_active: bool


class RetentionRequest(BaseModel):
    retention_days: int = Field(..., ge=7, le=3650)


def _normalize_code(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", raw.strip()).upper()
    if len(cleaned) < 2:
        raise HTTPException(status_code=400, detail="Company code must contain at least 2 alphanumeric characters.")
    return cleaned[:32]


def _enrich_client(db: Session, company: Company) -> dict:
    data = serialize_company_license(company)
    data["machines_count"] = int(
        db.scalar(select(func.count(Machine.id)).where(Machine.company_id == company.id, Machine.deleted_at.is_(None))) or 0
    )
    data["jobs_count"] = int(
        db.scalar(select(func.count(ToolJob.id)).where(ToolJob.company_id == company.id, ToolJob.deleted_at.is_(None))) or 0
    )
    data["users_count"] = int(
        db.scalar(select(func.count(User.id)).where(User.company_id == company.id, User.is_super_admin.is_(False))) or 0
    )
    now = datetime.now(timezone.utc)
    data["active_sessions_count"] = int(
        db.scalar(
            select(func.count(AuthSession.id)).where(
                AuthSession.company_id == company.id,
                AuthSession.is_super_admin.is_(False),
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            )
        )
        or 0
    )
    data["sync_tokens_count"] = int(
        db.scalar(
            select(func.count(SyncClient.id)).where(SyncClient.company_id == company.id, SyncClient.is_active.is_(True))
        )
        or 0
    )
    return data


@router.get("/overview")
def admin_overview(
    _owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    companies = db.scalars(select(Company)).all()
    counts = {
        "total_clients": len(companies),
        "active_demo": 0,
        "active_purchased": 0,
        "expired": 0,
        "suspended": 0,
    }
    now = datetime.now(timezone.utc)
    for c in companies:
        st = compute_license_state(c, now)
        if st == ACCESS_ACTIVE_DEMO:
            counts["active_demo"] += 1
        elif st == ACCESS_ACTIVE_PURCHASED:
            counts["active_purchased"] += 1
        elif st == ACCESS_EXPIRED:
            counts["expired"] += 1
        elif st == ACCESS_SUSPENDED:
            counts["suspended"] += 1
    counts["total_machines"] = int(db.scalar(select(func.count(Machine.id)).where(Machine.deleted_at.is_(None))) or 0)
    counts["total_jobs"] = int(db.scalar(select(func.count(ToolJob.id)).where(ToolJob.deleted_at.is_(None))) or 0)
    return counts


@router.get("/clients")
def list_clients(
    search: str = Query(""),
    state: str = Query(""),
    _owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    companies = db.scalars(select(Company).order_by(Company.created_at.desc())).all()
    q = search.strip().lower()
    st_filter = state.strip().upper()
    out = []
    for c in companies:
        row = _enrich_client(db, c)
        if st_filter and row["access_state"] != st_filter:
            continue
        if q:
            hay = f"{c.code} {c.name} {c.contact_name or ''} {c.contact_email or ''}".lower()
            if q not in hay:
                continue
        out.append(row)
    return out


@router.post("/clients", status_code=status.HTTP_201_CREATED)
def create_client(
    payload: CreateClientRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    code = _normalize_code(payload.code)
    if db.scalar(select(Company.id).where(Company.code == code)):
        raise HTTPException(status_code=409, detail=f"Company code '{code}' already exists.")
    uname = payload.admin_username.strip()
    if db.scalar(select(User.id).where(User.username == uname)):
        raise HTTPException(status_code=409, detail=f"Username '{uname}' is already taken.")

    lic_type = payload.license_type.strip().upper()
    if lic_type not in ("DEMO", "PURCHASED"):
        raise HTTPException(status_code=400, detail="license_type must be DEMO or PURCHASED.")

    now = datetime.now(timezone.utc)
    company = Company(
        code=code,
        name=payload.name.strip(),
        timezone=payload.timezone.strip() or "Asia/Kolkata",
        default_daily_capacity_minutes=0,
        is_active=True,
        license_type=lic_type,
        license_status="ACTIVE",
        is_lifetime=bool(payload.is_lifetime) if lic_type == "PURCHASED" else False,
        license_starts_at=now,
        trial_started_at=now if lic_type == "DEMO" else None,
        contact_name=(payload.contact_name or "").strip() or None,
        contact_email=(payload.contact_email or "").strip() or None,
        contact_phone=(payload.contact_phone or "").strip() or None,
        retention_days=int(payload.retention_days),
        max_machines=payload.max_machines,
        notes=(payload.notes or "").strip() or None,
    )
    if lic_type == "DEMO":
        if payload.expires_at is not None:
            exp = payload.expires_at if payload.expires_at.tzinfo else payload.expires_at.replace(tzinfo=timezone.utc)
            company.expires_at = exp
        else:
            apply_demo_duration(company, payload.duration_days or 15, from_now=True)
    elif not company.is_lifetime:
        if payload.expires_at is not None:
            exp = payload.expires_at if payload.expires_at.tzinfo else payload.expires_at.replace(tzinfo=timezone.utc)
            company.expires_at = exp
        elif payload.duration_days:
            company.expires_at = now + timedelta(days=int(payload.duration_days))
        else:
            company.is_lifetime = True

    db.add(company)
    db.flush()
    ensure_company_default_settings(db, company.id)

    raw_password = payload.admin_password or generate_secure_password(14)
    client_user = User(
        company_id=company.id,
        employee_id=f"{code}-ADMIN-1"[:32],
        username=uname,
        full_name=(payload.admin_full_name or payload.contact_name or payload.name).strip()[:150],
        email=(payload.admin_email or payload.contact_email or "").strip() or None,
        password_hash=hash_password(raw_password),
        is_super_admin=False,
        is_active=True,
    )
    db.add(client_user)
    db.flush()

    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_CLIENT_CREATED",
        entity_type="company",
        entity_id=company.id,
        updated_values={
            "code": code,
            "name": company.name,
            "license_type": lic_type,
            "is_lifetime": company.is_lifetime,
            "expires_at": company.expires_at.isoformat() if company.expires_at else None,
            "initial_username": uname,
        },
    )
    db.commit()

    return {
        "client": _enrich_client(db, company),
        "credentials": {
            "username": client_user.username,
            "temporary_password": raw_password,
            "full_name": client_user.full_name,
        },
    }


@router.get("/clients/{company_id}")
def get_client_detail(
    company_id: int,
    _owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")
    users = db.scalars(
        select(User)
        .where(User.company_id == company.id, User.is_super_admin.is_(False))
        .order_by(User.created_at)
    ).all()
    return {
        "client": _enrich_client(db, company),
        "users": [
            {
                "id": u.id,
                "username": u.username,
                "full_name": u.full_name,
                "email": u.email,
                "employee_id": u.employee_id,
                "is_active": u.is_active,
                "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
                "created_at": u.created_at.isoformat() if u.created_at else None,
            }
            for u in users
        ],
    }


@router.patch("/clients/{company_id}")
def update_client(
    company_id: int,
    payload: UpdateClientRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")
    updates = payload.model_dump(exclude_unset=True)
    for k, v in updates.items():
        setattr(company, k, v.strip() if isinstance(v, str) else v)
    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_CLIENT_UPDATED",
        entity_type="company",
        entity_id=company.id,
        updated_values=updates,
    )
    db.commit()
    return _enrich_client(db, company)


@router.post("/clients/{company_id}/extend-demo")
def extend_demo(
    company_id: int,
    payload: ExtendDemoRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")
    prev_exp = company.expires_at.isoformat() if company.expires_at else None
    if payload.expires_at is not None:
        exp = payload.expires_at if payload.expires_at.tzinfo else payload.expires_at.replace(tzinfo=timezone.utc)
        company.license_type = "DEMO"
        company.is_lifetime = False
        company.expires_at = exp
    elif payload.days:
        apply_demo_duration(company, payload.days, from_now=False)
    else:
        raise HTTPException(status_code=400, detail="Provide either days or expires_at.")
    if company.license_status == "SUSPENDED":
        company.license_status = "ACTIVE"
        company.suspended_at = None
        company.suspension_reason = None
    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_DEMO_EXTENDED",
        entity_type="company",
        entity_id=company.id,
        previous_values={"expires_at": prev_exp},
        updated_values={"expires_at": company.expires_at.isoformat() if company.expires_at else None, "days": payload.days},
    )
    db.commit()
    return _enrich_client(db, company)


@router.post("/clients/{company_id}/convert-purchased")
def convert_to_purchased(
    company_id: int,
    payload: ConvertPurchasedRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")
    prev = {"license_type": company.license_type, "is_lifetime": company.is_lifetime, "expires_at": company.expires_at.isoformat() if company.expires_at else None}
    now = datetime.now(timezone.utc)
    company.license_type = "PURCHASED"
    company.license_status = "ACTIVE"
    company.is_active = True
    company.suspended_at = None
    company.suspension_reason = None
    if company.license_starts_at is None:
        company.license_starts_at = now
    if payload.is_lifetime:
        company.is_lifetime = True
        company.expires_at = None
    elif payload.expires_at is not None:
        exp = payload.expires_at if payload.expires_at.tzinfo else payload.expires_at.replace(tzinfo=timezone.utc)
        company.is_lifetime = False
        company.expires_at = exp
    elif payload.duration_days:
        company.is_lifetime = False
        company.expires_at = now + timedelta(days=int(payload.duration_days))
    else:
        company.is_lifetime = True
        company.expires_at = None

    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_CONVERTED_TO_PURCHASED",
        entity_type="company",
        entity_id=company.id,
        previous_values=prev,
        updated_values={
            "license_type": company.license_type,
            "is_lifetime": company.is_lifetime,
            "expires_at": company.expires_at.isoformat() if company.expires_at else None,
        },
        reason=payload.note or "Converted demo client to purchased license (all existing data preserved)",
    )
    db.commit()
    return _enrich_client(db, company)


@router.post("/clients/{company_id}/suspend")
def suspend_client(
    company_id: int,
    payload: SuspendRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")
    company.license_status = "SUSPENDED"
    company.suspended_at = datetime.now(timezone.utc)
    company.suspension_reason = payload.reason.strip()
    revoked = revoke_company_sessions(db, company.id)
    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_CLIENT_SUSPENDED",
        entity_type="company",
        entity_id=company.id,
        updated_values={"license_status": "SUSPENDED", "revoked_sessions": revoked},
        reason=company.suspension_reason,
    )
    db.commit()
    out = _enrich_client(db, company)
    out["revoked_sessions"] = revoked
    return out


@router.post("/clients/{company_id}/reactivate")
def reactivate_client(
    company_id: int,
    payload: ReactivateRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")
    now = datetime.now(timezone.utc)
    company.license_status = "ACTIVE"
    company.is_active = True
    company.suspended_at = None
    company.suspension_reason = None
    if payload.is_lifetime:
        company.is_lifetime = True
        company.expires_at = None
    elif payload.expires_at is not None:
        exp = payload.expires_at if payload.expires_at.tzinfo else payload.expires_at.replace(tzinfo=timezone.utc)
        company.is_lifetime = False
        company.expires_at = exp
    elif payload.extend_days:
        cur_exp = company.expires_at
        if cur_exp is not None and cur_exp.tzinfo is None:
            cur_exp = cur_exp.replace(tzinfo=timezone.utc)
        anchor = now if (cur_exp is None or cur_exp < now) else cur_exp
        company.is_lifetime = False
        company.expires_at = anchor + timedelta(days=int(payload.extend_days))

    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_CLIENT_REACTIVATED",
        entity_type="company",
        entity_id=company.id,
        updated_values={
            "license_status": "ACTIVE",
            "is_lifetime": company.is_lifetime,
            "expires_at": company.expires_at.isoformat() if company.expires_at else None,
        },
    )
    db.commit()
    return _enrich_client(db, company)


@router.post("/clients/{company_id}/set-retention")
def set_retention(
    company_id: int,
    payload: RetentionRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")
    prev = company.retention_days
    company.retention_days = int(payload.retention_days)
    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_RETENTION_UPDATED",
        entity_type="company",
        entity_id=company.id,
        previous_values={"retention_days": prev},
        updated_values={"retention_days": company.retention_days},
    )
    db.commit()
    return _enrich_client(db, company)


@router.post("/clients/{company_id}/users", status_code=status.HTTP_201_CREATED)
def add_client_user(
    company_id: int,
    payload: CreateClientUserRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")
    uname = payload.username.strip()
    if db.scalar(select(User.id).where(User.username == uname)):
        raise HTTPException(status_code=409, detail=f"Username '{uname}' already exists.")
    cnt = int(db.scalar(select(func.count(User.id)).where(User.company_id == company.id)) or 0) + 1
    raw_password = payload.password or generate_secure_password(14)
    user = User(
        company_id=company.id,
        employee_id=f"{company.code}-USR-{cnt}"[:32],
        username=uname,
        full_name=payload.full_name.strip()[:150],
        email=(payload.email or "").strip() or None,
        password_hash=hash_password(raw_password),
        is_super_admin=False,
        is_active=True,
    )
    db.add(user)
    db.flush()
    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_CLIENT_USER_CREATED",
        entity_type="user",
        entity_id=user.id,
        updated_values={"username": uname, "company_code": company.code},
    )
    db.commit()
    return {
        "user": {"id": user.id, "username": user.username, "full_name": user.full_name, "email": user.email, "is_active": user.is_active},
        "temporary_password": raw_password,
    }


@router.post("/clients/{company_id}/users/{user_id}/reset-password")
def reset_client_user_password(
    company_id: int,
    user_id: int,
    payload: ResetPasswordRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    user = db.scalar(
        select(User).where(User.id == user_id, User.company_id == company_id, User.is_super_admin.is_(False))
    )
    if not user:
        raise HTTPException(status_code=404, detail="Client user not found.")
    raw_password = payload.new_password or generate_secure_password(14)
    user.password_hash = hash_password(raw_password)
    user.failed_login_attempts = 0
    now = datetime.now(timezone.utc)
    for s in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))).all():
        s.revoked_at = now
    record_audit(
        db,
        company_id=company_id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_USER_PASSWORD_RESET",
        entity_type="user",
        entity_id=user.id,
        reason="Owner reset client user password and revoked existing sessions",
    )
    db.commit()
    return {"username": user.username, "temporary_password": raw_password}


@router.patch("/clients/{company_id}/users/{user_id}")
def toggle_client_user(
    company_id: int,
    user_id: int,
    payload: ToggleUserRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    user = db.scalar(
        select(User).where(User.id == user_id, User.company_id == company_id, User.is_super_admin.is_(False))
    )
    if not user:
        raise HTTPException(status_code=404, detail="Client user not found.")
    user.is_active = bool(payload.is_active)
    if not user.is_active:
        now = datetime.now(timezone.utc)
        for s in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))).all():
            s.revoked_at = now
    record_audit(
        db,
        company_id=company_id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_USER_STATUS_CHANGED",
        entity_type="user",
        entity_id=user.id,
        updated_values={"is_active": user.is_active},
    )
    db.commit()
    return {"id": user.id, "username": user.username, "is_active": user.is_active}


@router.get("/clients/{company_id}/export")
def export_client_data(
    company_id: int,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    """Export an isolated ZIP backup containing ONLY the specified company's workspace data."""
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")

    cats = db.scalars(select(MachineCategory).where(MachineCategory.company_id == company.id)).all()
    fams = db.scalars(select(MachineFamily).where(MachineFamily.company_id == company.id)).all()
    machines = db.scalars(select(Machine).where(Machine.company_id == company.id)).all()
    machine_ids = [m.id for m in machines]
    jobs = db.scalars(select(ToolJob).where(ToolJob.company_id == company.id)).all()
    allocs = (
        db.scalars(select(DailyMachineAllocation).where(DailyMachineAllocation.machine_id.in_(machine_ids))).all()
        if machine_ids
        else []
    )
    shifts = db.scalars(select(Shift).where(Shift.company_id == company.id)).all()
    holidays = db.scalars(select(Holiday).where(Holiday.company_id == company.id)).all()
    settings = db.scalars(select(ApplicationSetting).where(ApplicationSetting.company_id == company.id)).all()
    notifs = db.scalars(select(Notification).where(Notification.company_id == company.id).limit(500)).all()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("workspace_metadata.json", json.dumps(serialize_company_license(company), indent=2, default=str))
        zf.writestr(
            "categories.json",
            json.dumps([{"id": c.id, "code": c.code, "name": c.name, "deleted_at": c.deleted_at} for c in cats], indent=2, default=str),
        )
        zf.writestr(
            "families.json",
            json.dumps([{"id": f.id, "name": f.name, "code_prefix": f.code_prefix, "next_sequence": f.next_sequence} for f in fams], indent=2, default=str),
        )
        zf.writestr(
            "machines.json",
            json.dumps(
                [
                    {
                        "id": m.id,
                        "machine_code": m.machine_code,
                        "machine_name": m.machine_name,
                        "daily_available_hours": round(m.daily_available_minutes / 60.0, 2),
                        "is_active": m.is_active,
                        "operational_status": m.operational_status,
                        "deleted_at": m.deleted_at,
                    }
                    for m in machines
                ],
                indent=2,
                default=str,
            ),
        )
        zf.writestr(
            "jobs.json",
            json.dumps(
                [
                    {
                        "id": j.id,
                        "job_number": j.job_number,
                        "job_order_no": j.job_order_no,
                        "item_no": j.item_no,
                        "tool_name": j.tool_name,
                        "required_hours": round(j.required_minutes / 60.0, 2),
                        "completed_hours": round(j.completed_minutes / 60.0, 2),
                        "remaining_hours": round(j.remaining_minutes / 60.0, 2),
                        "status": j.status,
                        "priority": j.priority,
                        "deleted_at": j.deleted_at,
                    }
                    for j in jobs
                ],
                indent=2,
                default=str,
            ),
        )
        zf.writestr(
            "allocations.json",
            json.dumps(
                [
                    {
                        "machine_id": a.machine_id,
                        "job_id": a.job_id,
                        "allocation_date": a.allocation_date.isoformat(),
                        "planned_hours": round(a.planned_minutes / 60.0, 2),
                        "is_locked": a.is_locked,
                    }
                    for a in allocs
                ],
                indent=2,
                default=str,
            ),
        )
        zf.writestr(
            "shifts.json",
            json.dumps([{"code": s.code, "name": s.name, "start": str(s.start_time), "end": str(s.end_time)} for s in shifts], indent=2, default=str),
        )
        zf.writestr(
            "holidays.json",
            json.dumps([{"date": h.holiday_date.isoformat(), "name": h.name, "type": h.holiday_type} for h in holidays], indent=2, default=str),
        )
        zf.writestr(
            "settings.json",
            json.dumps({s.key: s.value for s in settings if "hash" not in s.key.lower() and "passcode" not in s.key.lower()}, indent=2),
        )
        zf.writestr(
            "notifications.json",
            json.dumps([{"title": n.title, "message": n.message, "created_at": n.created_at} for n in notifs], indent=2, default=str),
        )
        try:
            zf.writestr(
                f"{company.code}_Master_Schedule.xlsx",
                generate_client_schedule_excel(db, company_id=company.id, include_completed=True, include_cancelled=True),
            )
            zf.writestr(
                f"{company.code}_Master_Schedule.csv",
                generate_client_schedule_csv(db, company_id=company.id, include_completed=True, include_cancelled=True),
            )
        except Exception:
            pass

    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_CLIENT_EXPORT",
        entity_type="company",
        entity_id=company.id,
        reason=f"Owner exported workspace data archive for {company.code}",
    )
    db.commit()
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="MachinaIQ_{company.code}_Export.zip"'},
    )


@router.get("/audit-logs")
def list_platform_audit_logs(
    company_id: Optional[int] = Query(None),
    page_size: int = Query(100, ge=1, le=200),
    _owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    stmt = select(AuditLog)
    if company_id is not None:
        stmt = stmt.where(AuditLog.company_id == company_id)
    rows = db.scalars(stmt.order_by(AuditLog.created_at.desc()).limit(page_size)).all()
    comp_map = {c.id: c.code for c in db.scalars(select(Company)).all()}
    return [
        {
            "id": r.id,
            "company_id": r.company_id,
            "company_code": comp_map.get(r.company_id) if r.company_id else "PLATFORM",
            "actor_username": r.actor_username,
            "action": r.action,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "reason": r.reason,
            "updated_values": json.loads(r.updated_values_json) if r.updated_values_json else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
