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

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import WorkspaceActor, hash_password, require_super_admin
from app.models.auth import AuthSession, Company, User
from app.models.job import ToolJob
from app.models.machine import Machine
from app.models.sync import SyncClient
from app.models.system import AuditLog
from app.services.account_token_service import PURPOSE_ACTIVATION, issue_account_token
from app.services.audit_service import record_audit
from app.services.email_service import send_activation_email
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
    email: str = Field(..., min_length=5, max_length=200)
    role: str = Field("CLIENT_ADMIN", max_length=32)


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

    admin_email = (payload.admin_email or payload.contact_email or "").strip().lower()
    if not admin_email or "@" not in admin_email:
        raise HTTPException(
            status_code=400,
            detail="A valid registered client administrator email address is required to send the private activation link.",
        )

    db.add(company)
    db.flush()
    ensure_company_default_settings(db, company.id)

    # Create Client Admin in PENDING_ACTIVATION with unusable random password hash.
    # The platform owner NEVER sets, sees, or receives the client password or activation token!
    client_user = User(
        company_id=company.id,
        employee_id=f"{code}-ADMIN-1"[:32],
        username=uname,
        full_name=(payload.admin_full_name or payload.contact_name or payload.name).strip()[:150],
        email=admin_email,
        password_hash=hash_password(generate_secure_password(32)),
        is_super_admin=False,
        role="CLIENT_ADMIN",
        activation_status="PENDING_ACTIVATION",
        is_active=True,
    )
    db.add(client_user)
    db.flush()

    raw_tok, _tok_row = issue_account_token(
        db,
        user=client_user,
        purpose=PURPOSE_ACTIVATION,
        target_email=admin_email,
        created_by_user_id=owner.id,
    )
    delivery = send_activation_email(
        to_email=admin_email,
        full_name=client_user.full_name,
        company_name=company.name,
        username=client_user.username,
        raw_token=raw_tok,
        ttl_hours=int(get_settings().ACTIVATION_TOKEN_TTL_HOURS),
    )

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
            "activation_status": "PENDING_ACTIVATION",
            "delivery_status": delivery["delivery_status"],
        },
        audit_scope="PLATFORM",
    )
    db.commit()

    return {
        "client": _enrich_client(db, company),
        "admin_account": {
            "id": client_user.id,
            "username": client_user.username,
            "full_name": client_user.full_name,
            "email": client_user.email,
            "role": client_user.role,
            "activation_status": client_user.activation_status,
        },
        "email_delivery": delivery,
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
                "role": (getattr(u, "role", None) or "CLIENT_ADMIN").upper(),
                "activation_status": getattr(u, "activation_status", "ACTIVE") or "ACTIVE",
                "email_verified": bool(getattr(u, "email_verified_at", None)),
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
    role = (payload.role or "CLIENT_ADMIN").strip().upper()
    if role not in ("CLIENT_ADMIN", "OPERATOR"):
        raise HTTPException(status_code=400, detail="Role must be CLIENT_ADMIN or OPERATOR.")
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="A valid email address is required for private account activation.")

    cnt = int(db.scalar(select(func.count(User.id)).where(User.company_id == company.id)) or 0) + 1
    user = User(
        company_id=company.id,
        employee_id=f"{company.code}-USR-{cnt}"[:32],
        username=uname,
        full_name=payload.full_name.strip()[:150],
        email=email,
        password_hash=hash_password(generate_secure_password(32)),
        is_super_admin=False,
        role=role,
        activation_status="PENDING_ACTIVATION",
        is_active=True,
    )
    db.add(user)
    db.flush()

    raw_tok, _tok_row = issue_account_token(
        db,
        user=user,
        purpose=PURPOSE_ACTIVATION,
        target_email=email,
        created_by_user_id=owner.id,
    )
    delivery = send_activation_email(
        to_email=email,
        full_name=user.full_name,
        company_name=company.name,
        username=user.username,
        raw_token=raw_tok,
        ttl_hours=int(get_settings().ACTIVATION_TOKEN_TTL_HOURS),
    )
    record_audit(
        db,
        company_id=company.id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_CLIENT_USER_CREATED",
        entity_type="user",
        entity_id=user.id,
        updated_values={
            "username": uname,
            "company_code": company.code,
            "role": role,
            "activation_status": "PENDING_ACTIVATION",
            "delivery_status": delivery["delivery_status"],
        },
        audit_scope="PLATFORM",
    )
    db.commit()
    return {
        "user": {
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "email": user.email,
            "role": user.role,
            "activation_status": user.activation_status,
            "is_active": user.is_active,
        },
        "email_delivery": delivery,
    }


@router.post("/clients/{company_id}/users/{user_id}/resend-activation")
def resend_client_user_activation(
    company_id: int,
    user_id: int,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Client workspace not found.")
    user = db.scalar(
        select(User).where(User.id == user_id, User.company_id == company_id, User.is_super_admin.is_(False))
    )
    if not user:
        raise HTTPException(status_code=404, detail="Client user not found.")
    if (getattr(user, "activation_status", "ACTIVE") or "ACTIVE") != "PENDING_ACTIVATION":
        raise HTTPException(status_code=400, detail="This account is already activated.")
    if not user.email:
        raise HTTPException(status_code=400, detail="Account has no registered email address.")
    raw_tok, _tok_row = issue_account_token(
        db,
        user=user,
        purpose=PURPOSE_ACTIVATION,
        target_email=user.email,
        created_by_user_id=owner.id,
    )
    delivery = send_activation_email(
        to_email=user.email,
        full_name=user.full_name,
        company_name=company.name,
        username=user.username,
        raw_token=raw_tok,
        ttl_hours=int(get_settings().ACTIVATION_TOKEN_TTL_HOURS),
    )
    record_audit(
        db,
        company_id=company_id,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ACCOUNT_ACTIVATION_RESENT",
        entity_type="user",
        entity_id=user.id,
        updated_values={"delivery_status": delivery["delivery_status"]},
        audit_scope="PLATFORM",
    )
    db.commit()
    return {
        "user_id": user.id,
        "activation_status": user.activation_status,
        "email_delivery": delivery,
    }


@router.post("/clients/{company_id}/users/{user_id}/reset-password")
def reset_client_user_password(
    company_id: int,
    user_id: int,
    _payload: ResetPasswordRequest,
    owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    """Blocked for client privacy: Platform owners cannot set or reset client passwords."""
    safe_cid = company_id if db.get(Company, company_id) is not None else None
    record_audit(
        db,
        company_id=safe_cid,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_PASSWORD_RESET_DENIED",
        entity_type="user",
        entity_id=user_id,
        reason="Denied owner attempt to set/reset client password",
        audit_scope="PLATFORM",
    )
    db.commit()
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Platform owners cannot set or reset client passwords. Clients must use the self-service Forgot Password recovery link.",
    )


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
    """Blocked for client privacy: Platform owners cannot export confidential client operational data."""
    safe_cid = company_id if db.get(Company, company_id) is not None else None
    record_audit(
        db,
        company_id=safe_cid,
        actor_user_id=owner.id,
        actor_username=owner.username,
        action="ADMIN_CLIENT_EXPORT_DENIED",
        entity_type="company",
        entity_id=company_id,
        reason="Denied owner attempt to export confidential client operational data",
        audit_scope="PLATFORM",
    )
    db.commit()
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Platform owners cannot export confidential client operational data. Client Admins may export their own workspace data from Settings.",
    )


@router.get("/audit-logs")
def list_platform_audit_logs(
    company_id: Optional[int] = Query(None),
    page_size: int = Query(100, ge=1, le=200),
    _owner: WorkspaceActor = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    stmt = select(AuditLog).where(AuditLog.audit_scope == "PLATFORM")
    if company_id is not None:
        stmt = stmt.where(AuditLog.company_id == company_id)
    rows = db.scalars(stmt.order_by(AuditLog.created_at.desc()).limit(page_size)).all()
    comp_map = {c.id: c.code for c in db.scalars(select(Company)).all()}
    return [
        {
            "id": r.id,
            "company_id": r.company_id,
            "company_code": comp_map.get(r.company_id) if r.company_id else "PLATFORM",
            "audit_scope": r.audit_scope,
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
